# ABOUTME: 资料工作区与来源生命周期的 Account 所有权感知 DAL。
# ABOUTME: workspace.state 是可变状态 SSOT；material_events 只追加，写路径全部要求所有权与 CAS。
# ABOUTME(en): Account-ownership-aware DAL for the material workspace and source lifecycle.
# ABOUTME(en): workspace.state is the mutable-state SSOT; material_events is append-only; writes need ownership.
from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal
from uuid import UUID

import sqlite3

from sustainability_desk.persistence.sqlite_db import (
    SQLiteDatabase,
    fetch_value,
    fetch_one,
    fetch_all,
    execute,
)

from sustainability_desk.material.intake.models import (
    MaterialIngressDecision,
    MaterialProcessingError,
    MaterialSnapshot,
    MaterialSource,
    MaterialWorkspace,
    NormalizedMaterial,
    ProcessingStep,
    MaterialSourceReviewDecision,
    ReportMaterialBinding,
    UserFileDeclaration,
    UserFileDeclarationRevision,
    ValidatedMaterialFile,
    WorkspaceState,
)


class MaterialPersistenceError(Exception):
    """资料持久化业务错误基类。"""


class MaterialOwnershipError(MaterialPersistenceError):
    """Account 不拥有目标 Report 或 workspace。"""


class MaterialStateConflictError(MaterialPersistenceError):
    """workspace state_seq 已变化。"""


class MaterialDuplicateSourceError(MaterialPersistenceError):
    """同一工作区已有相同内容的未删除来源。"""


class ReportFileCapacityError(MaterialPersistenceError):
    """报告已达到当前文件准入上限。"""


class ReportFileSourceConflictError(MaterialPersistenceError):
    """同一内容已属于旧资料路径，不能被静默并入报告文件入口。"""


class ReportFileDeclarationConflictError(MaterialPersistenceError):
    """重复内容携带了不同声明，必须由用户显式编辑既有 Binding。"""


class ReportMaterialBindingStateError(MaterialPersistenceError):
    """报告资料 Binding 的当前状态不允许所请求操作。"""


REPORT_FILE_CAPACITY_COUNT_SQL = """
    select count(*)
    from report_material_bindings binding
    join material_sources source on source.id = binding.source_id
    where binding.workspace_id = ?1 and binding.status = 'active'
      and source.status not in ('failed', 'deleted')
"""


def active_report_file_count(
    connection: sqlite3.Connection,
    workspace_id: UUID,
) -> int:
    """统一计算占用当前报告文件容量的 active 且准入成功文件。"""

    return int(
        fetch_value(connection, REPORT_FILE_CAPACITY_COUNT_SQL, workspace_id)
    )


async def record_ingress_decisions(
    database: SQLiteDatabase,
    *,
    account_id: UUID,
    workspace_id: UUID,
    decisions: tuple[MaterialIngressDecision, ...],
) -> None:
    """把准入决定追加到 workspace 审计流；不在事件中复制文件正文。"""

    def operation(connection: sqlite3.Connection) -> None:

        if not decisions:
            return
        owned = fetch_value(connection,
            """
            select 1 from material_workspaces
            where id = ?1 and account_id = ?2 and status = 'active'

            """,
            workspace_id,
            account_id,
        )
        if owned is None:
            raise MaterialOwnershipError(str(workspace_id))
        for decision in decisions:
            execute(connection,
                """
                insert into material_events
                  (workspace_id, source_id, actor, event_type, payload)
                values (?1, ?2, 'system', 'source_ingress_decided', ?3)
                """,
                workspace_id,
                decision.source_id,
                decision.model_dump(mode="json"),
            )

    return await database.write(operation)


async def record_source_review_decision(
    database: SQLiteDatabase,
    *,
    account_id: UUID,
    workspace_id: UUID,
    decision: MaterialSourceReviewDecision,
) -> None:
    """追加一项绑定当前解析指纹的人类裁决。"""

    def operation(connection: sqlite3.Connection) -> None:

        row = fetch_one(connection,
            """
            select *
            from material_sources
            where id = ?1 and workspace_id = ?2 and account_id = ?3
              and status = 'needs_attention'

            """,
            decision.source_id,
            workspace_id,
            account_id,
        )
        if row is None:
            raise MaterialOwnershipError(str(decision.source_id))
        source = _source(row)
        if (
            source.normalized_material_fingerprint
            != decision.normalized_material_fingerprint
        ):
            raise MaterialStateConflictError("资料解析结果已变化")
        execute(connection,
            """
            insert into material_events
              (workspace_id, source_id, actor, event_type, payload)
            values (?1, ?2, ?3, 'source_review_decided', ?4)
            """,
            workspace_id,
            decision.source_id,
            decision.actor,
            decision.model_dump(mode="json", exclude={"actor"}),
        )

    return await database.write(operation)


def _latest_source_review_decisions(
    connection: sqlite3.Connection,
    workspace_id: UUID,
) -> dict[UUID, MaterialSourceReviewDecision]:
    """Resolve each source's last human decision from its ordered audit events."""
    rows = fetch_all(
        connection,
        """
        SELECT event.payload, event.actor FROM material_events event
        JOIN (
            SELECT max(id) AS id FROM material_events
            WHERE workspace_id = ? AND event_type = 'source_review_decided' AND source_id IS NOT NULL
            GROUP BY source_id
        ) latest ON latest.id = event.id
        """,
        workspace_id,
    )
    decisions = (
        MaterialSourceReviewDecision.model_validate(row["payload"] | {"actor": row["actor"]})
        for row in rows
    )
    return {decision.source_id: decision for decision in decisions}


async def get_latest_source_review_decisions(
    database: SQLiteDatabase, *, workspace_id: UUID
) -> dict[UUID, MaterialSourceReviewDecision]:
    """Read decisions for one workspace, with source-revision checks left to the caller."""
    return await database.read(lambda connection: _latest_source_review_decisions(connection, workspace_id))


def _workspace(row: sqlite3.Row) -> MaterialWorkspace:
    return MaterialWorkspace(
        id=row["id"],
        account_id=row["account_id"],
        report_id=row["report_id"],
        adapter_id=row["adapter_id"],
        contract_version=row["contract_version"],
        status=row["status"],
        state=WorkspaceState.model_validate(row["state"]),
        state_seq=row["state_seq"],
        material_set_confirmed_at=row["material_set_confirmed_at"],
        material_set_confirmed_fingerprint=row["material_set_confirmed_fingerprint"],
    )


def _source(row: sqlite3.Row) -> MaterialSource:
    normalized = row["normalized_material"]
    error = row["error"]
    fragments = (
        NormalizedMaterial.model_validate(normalized).fragments
        if normalized is not None
        else []
    )
    return MaterialSource(
        id=row["id"],
        workspace_id=row["workspace_id"],
        account_id=row["account_id"],
        source_label=row["source_label"],
        filename=row["original_filename"],
        object_path=row["object_path"],
        kind=row["kind"],
        media_type=row["media_type"],
        size_bytes=row["size_bytes"],
        sha256=row["sha256"],
        status=row["status"],
        scope_kind=row["scope_kind"],
        report_section_ids=list(row["report_section_ids"]),
        normalized_material=(
            NormalizedMaterial.model_validate(normalized)
            if normalized is not None
            else None
        ),
        has_normalized_material=(
            bool(row["has_normalized_material"])
            if "has_normalized_material" in row.keys()
            else normalized is not None
        ),
        normalized_fragment_count=(
            int(row["normalized_fragment_count"])
            if "normalized_fragment_count" in row.keys()
            else len(fragments)
        ),
        normalized_fragment_kinds=(
            list(row["normalized_fragment_kinds"] or [])
            if "normalized_fragment_kinds" in row.keys()
            else sorted({fragment.kind for fragment in fragments})
        ),
        processing_steps=[
            ProcessingStep.model_validate(step) for step in row["processing_steps"]
        ],
        error=(
            MaterialProcessingError.model_validate(error) if error is not None else None
        ),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _report_material_binding(row: sqlite3.Row) -> ReportMaterialBinding:
    return ReportMaterialBinding(
        binding_id=row["binding_id"],
        workspace_id=row["workspace_id"],
        source_id=row["source_id"],
        status=row["binding_status"],
        created_at=row["binding_created_at"],
        updated_at=row["binding_updated_at"],
        removed_at=row["removed_at"],
        superseded_at=row["superseded_at"],
    )


def _declaration_revision(row: sqlite3.Row) -> UserFileDeclarationRevision:
    return UserFileDeclarationRevision(
        revision_id=row["declaration_revision_id"],
        binding_id=row["binding_id"],
        revision=row["revision"],
        description=row["description"],
        role=row["role"],
        topic_tags=list(row["topic_tags"]),
        asset_title=row["asset_title"],
        declared_at=row["declared_at"],
    )


async def get_or_create_workspace(
    database: SQLiteDatabase,
    *,
    account_id: UUID,
    report_id: UUID,
    adapter_id: str,
    contract_version: str,
) -> MaterialWorkspace:
    """在 Report 所有权锁内返回同目标活动 workspace，或建立一份新的 typed state。"""

    def operation(connection: sqlite3.Connection) -> MaterialWorkspace:
        owned = fetch_value(connection,
            "select id from reports where id = ?1 and account_id = ?2 and status = 'active' ",
            report_id,
            account_id,
        )
        if owned is None:
            raise MaterialOwnershipError(str(report_id))
        known = fetch_one(connection,
            """
            select * from material_workspaces
            where report_id = ?1 and status = 'active'
            """,
            report_id,
        )
        if known is not None:
            return _workspace(known)
        state = WorkspaceState()
        row = fetch_one(connection,
            """
            insert into material_workspaces
              (account_id, report_id, adapter_id, contract_version, state)
            values (?1, ?2, ?3, ?4, ?5)
            returning *
            """,
            account_id,
            report_id,
            adapter_id,
            contract_version,
            state.model_dump(mode="json"),
        )
        execute(connection,
            """
            insert into material_events (workspace_id, actor, event_type, payload)
            values (?1, 'system', 'workspace_created', ?2)
            """,
            row["id"],
            {"adapterId": adapter_id, "contractVersion": contract_version},
        )
        return _workspace(row)

    return await database.write(operation)


async def record_material_set_confirmation(
    database: SQLiteDatabase,
    *,
    account_id: UUID,
    workspace_id: UUID,
    fingerprint: str,
    confirmed_at: datetime,
) -> None:
    """落下资料集确认时间与指纹；失效判定由调用方在读取时对当前 active binding 集重算比对。"""

    def operation(connection: sqlite3.Connection) -> None:

        updated = execute(connection,
            """
            update material_workspaces
            set material_set_confirmed_at = ?3,
                material_set_confirmed_fingerprint = ?4
            where id = ?1 and account_id = ?2
            """,
            workspace_id,
            account_id,
            confirmed_at,
            fingerprint,
        )
        if updated.rowcount == 0:
            raise MaterialOwnershipError(str(workspace_id))

    return await database.write(operation)


def get_snapshot(
    connection: sqlite3.Connection,
    *,
    account_id: UUID,
    workspace_id: UUID,
) -> MaterialSnapshot:
    """Fetch the workspace state and source summaries without file bodies or object paths."""
    workspace_row = fetch_one(connection,
        """
        select workspace.*,
               coalesce(
                 (select max(event.id) from material_events event
                  where event.workspace_id = workspace.id),
                 1
               ) as projection_seq
        from material_workspaces workspace
        where workspace.id = ?1 and workspace.account_id = ?2
        """,
        workspace_id,
        account_id,
    )
    if workspace_row is None:
        raise MaterialOwnershipError(str(workspace_id))
    source_rows = fetch_all(connection,
        """
        select id, workspace_id, account_id, source_label, original_filename,
               '' as object_path, kind, media_type, size_bytes, sha256,
               scope_kind, report_section_ids, status,
               null as normalized_material,
               normalized_material is not null as has_normalized_material,
               coalesce(json_array_length(normalized_material -> 'fragments'), 0)
                 as normalized_fragment_count,
               (
                 select json_group_array(kind) from (
                    select distinct fragment.value ->> 'kind' as kind
                    from json_each(normalized_material, '$.fragments') fragment
                    order by kind
                 )
               ) as "normalized_fragment_kinds [JSON_TEXT]",
               processing_steps, error, created_at, updated_at
        from material_sources
        where workspace_id = ?1 and account_id = ?2
        order by created_at, id
        """,
        workspace_id,
        account_id,
    )
    ingress_rows = fetch_all(connection,
        """
        select payload
        from (
          select id, payload
          from material_events
          where workspace_id = ?1 and event_type = 'source_ingress_decided'
          order by id desc
          limit 200
        ) recent
        order by id
        """,
        workspace_id,
    )
    review_decisions = _latest_source_review_decisions(connection, workspace_id)
    return MaterialSnapshot(
        workspace=_workspace(workspace_row),
        sources=[_source(row) for row in source_rows],
        ingress_decisions=[
            MaterialIngressDecision.model_validate(row["payload"])
            for row in ingress_rows
        ],
        review_decisions=review_decisions,
        projection_seq=(
            int(workspace_row["projection_seq"])
            if "projection_seq" in workspace_row.keys()
            else int(workspace_row["state_seq"])
        ),
    )


async def reserve_report_file_upload(
    database: SQLiteDatabase,
    *,
    account_id: UUID,
    workspace_id: UUID,
    source_label: str,
    object_path: str,
    file: ValidatedMaterialFile,
    declaration: UserFileDeclaration,
    max_files_per_report: int,
) -> tuple[MaterialSource, ReportMaterialBinding, bool]:
    """原子登记物理 Source、报告 Binding 与首个声明 Revision。"""

    def operation(connection: sqlite3.Connection) -> tuple[MaterialSource, ReportMaterialBinding, bool]:

        now = datetime.now(timezone.utc)
        preflight = ProcessingStep(
            step="validated",
            processor="deterministic",
            status="warning" if file.quality_flags else "succeeded",
            parser="file-signature",
            input_fingerprint=file.sha256,
            output_fingerprint=file.sha256,
            quality_flags=file.quality_flags,
            message="文件已通过准入检查；尚未开始 File Agent 处理。",
            started_at=now,
            completed_at=now,
        )
        try:
            workspace = fetch_one(connection,
                """
                select id from material_workspaces
                where id = ?1 and account_id = ?2 and status = 'active'

                """,
                workspace_id,
                account_id,
            )
            if workspace is None:
                raise MaterialOwnershipError(str(workspace_id))
            existing = fetch_one(connection,
                """
                select source.*
                from material_sources source
                where source.workspace_id = ?1 and source.account_id = ?2
                  and source.sha256 = ?3 and source.status <> 'deleted'

                """,
                workspace_id,
                account_id,
                file.sha256,
            )
            if existing is not None:
                binding_row = fetch_one(connection,
                    """
                    select binding.id as binding_id, binding.workspace_id,
                           binding.source_id, binding.status as binding_status,
                           binding.created_at as binding_created_at,
                           binding.updated_at as binding_updated_at,
                           binding.removed_at, binding.superseded_at,
                           revision.id as declaration_revision_id,
                           revision.revision, revision.description, revision.role,
                           revision.topic_tags, revision.asset_title,
                           revision.created_at as declared_at
                    from report_material_bindings binding
                    join current_file_declarations revision on revision.binding_id = binding.id
                    where binding.workspace_id = ?1 and binding.source_id = ?2
                      and binding.status <> 'superseded'
                    order by case binding.status when 'active' then 0 else 1 end,
                             binding.created_at desc
                    limit 1

                    """,
                    workspace_id,
                    existing["id"],
                )
                if binding_row is None:
                    raise ReportFileSourceConflictError(
                        "同一物理文件尚未绑定当前报告文件入口"
                    )
                binding = _report_material_binding(binding_row)
                if binding.status == "removed":
                    raise ReportMaterialBindingStateError(
                        "相同文件已被移出，请显式恢复原 Binding"
                    )
                current = _declaration_revision(binding_row)
                if not current.matches(declaration):
                    raise ReportFileDeclarationConflictError(
                        "相同文件已有不同声明；请编辑既有文件说明"
                    )
                return _source(existing), binding, True
            count = active_report_file_count(connection, workspace_id)
            if count >= max_files_per_report:
                raise ReportFileCapacityError(
                    f"当前报告最多接纳 {max_files_per_report} 份文件"
                )
            row = fetch_one(connection,
                """
                insert into material_sources
                  (workspace_id, account_id, source_label, original_filename, object_path,
                   kind, media_type, size_bytes, sha256, scope_kind, report_section_ids,
                   processing_steps)
                values (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, 'uncertain', '[]', ?10)
                returning *
                """,
                workspace_id,
                account_id,
                source_label,
                file.filename,
                object_path,
                file.kind,
                file.media_type,
                file.size_bytes,
                file.sha256,
                [preflight.model_dump(mode="json")],
            )
            binding_row = fetch_one(connection,
                """
                insert into report_material_bindings (workspace_id, source_id)
                values (?1, ?2)
                returning id as binding_id, workspace_id, source_id,
                          status as binding_status,
                          created_at as binding_created_at,
                          updated_at as binding_updated_at,
                          removed_at, superseded_at
                """,
                workspace_id,
                row["id"],
            )
            revision_id = fetch_value(connection,
                """
                insert into user_file_declaration_revisions
                  (binding_id, workspace_id, revision, description, role,
                   topic_tags, asset_title)
                values (?1, ?2, 1, ?3, ?4, ?5, ?6)
                returning id
                """,
                binding_row["binding_id"],
                workspace_id,
                declaration.description,
                declaration.role,
                declaration.topic_tags,
                declaration.asset_title,
            )
            execute(connection,
                """
                insert into material_events (workspace_id, source_id, actor, event_type, payload)
                values (?1, ?2, 'user', 'report_file_registered', ?3)
                """,
                workspace_id,
                row["id"],
                {
                    "bindingId": str(binding_row["binding_id"]),
                    "declarationRevisionId": str(revision_id),
                    "sha256": file.sha256,
                    "role": declaration.role,
                    "topicTags": declaration.topic_tags,
                    "assetTitle": declaration.asset_title,
                },
            )
        except sqlite3.IntegrityError as error:
            if error.sqlite_errorcode != sqlite3.SQLITE_CONSTRAINT_UNIQUE:
                raise
            raise MaterialDuplicateSourceError(file.sha256) from error
        return _source(row), _report_material_binding(binding_row), False

    return await database.write(operation)


def read_report_file_declarations(
    connection: sqlite3.Connection,
    *,
    account_id: UUID,
    workspace_id: UUID,
) -> list[
    tuple[MaterialSource, ReportMaterialBinding, UserFileDeclarationRevision]
]:
    """Read each binding and its current declaration in the caller’s SQLite transaction."""
    rows = fetch_all(connection,
        """
        select source.*, binding.id as binding_id, binding.source_id,
               binding.status as binding_status,
               binding.created_at as binding_created_at,
               binding.updated_at as binding_updated_at,
               binding.removed_at, binding.superseded_at,
               revision.id as declaration_revision_id,
               revision.revision, revision.description, revision.role,
               revision.topic_tags, revision.asset_title,
               revision.created_at as declared_at
        from report_material_bindings binding
        join material_sources source on source.id = binding.source_id
        join current_file_declarations revision on revision.binding_id = binding.id
        where binding.workspace_id = ?1 and source.account_id = ?2
        order by binding.created_at asc
        """,
        workspace_id,
        account_id,
    )
    return [
        (
            _source(row),
            _report_material_binding(row),
            _declaration_revision(row),
        )
        for row in rows
    ]


async def list_report_file_declarations(
    database: SQLiteDatabase,
    *,
    account_id: UUID,
    workspace_id: UUID,
) -> list[
    tuple[MaterialSource, ReportMaterialBinding, UserFileDeclarationRevision]
]:
    """Read current declarations, including removed bindings for the intake UI."""
    return await database.read(lambda connection: read_report_file_declarations(
        connection, account_id=account_id, workspace_id=workspace_id,
    ))


async def update_report_file_source_label(
    database: SQLiteDatabase,
    *,
    account_id: UUID,
    workspace_id: UUID,
    binding_id: UUID,
    source_label: str,
) -> None:
    """幂等覆盖文件展示名;original_filename 与声明历史不受影响,不产生 Revision。"""

    def operation(connection: sqlite3.Connection) -> None:

        result = execute(connection,
            """
            update material_sources AS source
            set source_label = ?4, updated_at = utc_now()
            from report_material_bindings binding
            where binding.id = ?3
              and binding.workspace_id = ?2
              and source.id = binding.source_id
              and source.workspace_id = ?2
              and source.account_id = ?1
            """,
            account_id,
            workspace_id,
            binding_id,
            source_label,
        )
        if result.rowcount != 1:
            raise MaterialOwnershipError(str(binding_id))

    return await database.read(operation)


async def update_report_file_declaration(
    database: SQLiteDatabase,
    *,
    account_id: UUID,
    workspace_id: UUID,
    binding_id: UUID,
    declaration: UserFileDeclaration,
    expected_revision: int,
) -> UserFileDeclarationRevision:
    """在 Binding 锁内追加不可变声明 Revision，不原地覆盖历史。"""

    def operation(connection: sqlite3.Connection) -> UserFileDeclarationRevision:

        binding = fetch_one(connection,
            """
            select binding.id, binding.status, binding.source_id
            from report_material_bindings binding
            join material_sources source on source.id = binding.source_id
            where binding.id = ?1 and binding.workspace_id = ?2
              and source.account_id = ?3

            """,
            binding_id,
            workspace_id,
            account_id,
        )
        if binding is None:
            raise MaterialOwnershipError(str(binding_id))
        if binding["status"] != "active":
            raise ReportMaterialBindingStateError("只有 active Binding 可以编辑声明")
        current_revision = fetch_value(connection,
            """
            select revision
            from user_file_declaration_revisions
            where binding_id = ?1
            order by revision desc
            limit 1
            """,
            binding_id,
        )
        if current_revision != expected_revision:
            raise MaterialStateConflictError("文件说明已被其他操作更新")
        row = fetch_one(connection,
            """
            insert into user_file_declaration_revisions
              (binding_id, workspace_id, revision, description, role,
               topic_tags, asset_title)
            values (?1, ?2, ?3, ?4, ?5, ?6, ?7)
            returning id as declaration_revision_id, binding_id, revision,
                      description, role, topic_tags, asset_title,
                      created_at as declared_at
            """,
            binding_id,
            workspace_id,
            expected_revision + 1,
            declaration.description,
            declaration.role,
            declaration.topic_tags,
            declaration.asset_title,
        )
        execute(connection,
            """
            insert into material_events (workspace_id, source_id, actor, event_type, payload)
            values (?1, ?2, 'user', 'report_file_declaration_updated', ?3)
            """,
            workspace_id,
            binding["source_id"],
            {
                "bindingId": str(binding_id),
                "declarationRevisionId": str(row["declaration_revision_id"]),
                "role": row["role"],
                "topicTags": list(row["topic_tags"]),
                "assetTitle": row["asset_title"],
                "revision": row["revision"],
            },
        )
        return _declaration_revision(row)

    return await database.write(operation)


async def remove_report_material_binding(
    database: SQLiteDatabase,
    *,
    account_id: UUID,
    workspace_id: UUID,
    binding_id: UUID,
) -> None:
    """幂等软移出 Binding；不改变 Source 状态，不删除主对象或备份。"""

    def operation(connection: sqlite3.Connection) -> None:

        row = fetch_one(connection,
            """
            select binding.status, binding.source_id
            from report_material_bindings binding
            join material_sources source on source.id = binding.source_id
            where binding.id = ?1 and binding.workspace_id = ?2
              and source.account_id = ?3

            """,
            binding_id,
            workspace_id,
            account_id,
        )
        if row is None:
            raise MaterialOwnershipError(str(binding_id))
        if row["status"] == "superseded":
            raise ReportMaterialBindingStateError("superseded Binding 不能移出")
        if row["status"] == "removed":
            return
        execute(connection,
            """
            update report_material_bindings
            set status = 'removed', removed_at = utc_now(), updated_at = utc_now()
            where id = ?1
            """,
            binding_id,
        )
        execute(connection,
            """
            insert into material_events (workspace_id, source_id, actor, event_type, payload)
            values (?1, ?2, 'user', 'report_material_binding_removed', ?3)
            """,
            workspace_id,
            row["source_id"],
            {"bindingId": str(binding_id)},
        )

    return await database.write(operation)


async def restore_report_material_binding(
    database: SQLiteDatabase,
    *,
    account_id: UUID,
    workspace_id: UUID,
    binding_id: UUID,
    max_files_per_report: int,
) -> None:
    """在容量锁内恢复 Binding；failed Source 不占文件容量。"""

    def operation(connection: sqlite3.Connection) -> None:

        workspace = fetch_value(connection,
            """
            select 1 from material_workspaces
            where id = ?1 and account_id = ?2 and status = 'active'

            """,
            workspace_id,
            account_id,
        )
        if workspace is None:
            raise MaterialOwnershipError(str(workspace_id))
        row = fetch_one(connection,
            """
            select binding.status, binding.source_id, source.status as source_status
            from report_material_bindings binding
            join material_sources source on source.id = binding.source_id
            where binding.id = ?1 and binding.workspace_id = ?2
              and source.account_id = ?3

            """,
            binding_id,
            workspace_id,
            account_id,
        )
        if row is None:
            raise MaterialOwnershipError(str(binding_id))
        if row["status"] == "active":
            return
        if row["status"] == "superseded":
            raise ReportMaterialBindingStateError("superseded Binding 不能恢复")
        if row["source_status"] not in {"failed", "deleted"}:
            count = active_report_file_count(connection, workspace_id)
            if count >= max_files_per_report:
                raise ReportFileCapacityError(
                    f"当前报告最多接纳 {max_files_per_report} 份文件"
                )
        conflicting = fetch_value(connection,
            """
            select 1
            from report_material_bindings
            where source_id = ?1 and status = 'active' and id <> ?2
            """,
            row["source_id"],
            binding_id,
        )
        if conflicting is not None:
            raise ReportMaterialBindingStateError("同一 Source 已有 active Binding")
        execute(connection,
            """
            update report_material_bindings
            set status = 'active', removed_at = null, updated_at = utc_now()
            where id = ?1
            """,
            binding_id,
        )
        execute(connection,
            """
            insert into material_events (workspace_id, source_id, actor, event_type, payload)
            values (?1, ?2, 'user', 'report_material_binding_restored', ?3)
            """,
            workspace_id,
            row["source_id"],
            {"bindingId": str(binding_id)},
        )

    return await database.write(operation)


async def finalize_source_upload(
    database: SQLiteDatabase,
    *,
    account_id: UUID,
    workspace_id: UUID,
    source_id: UUID,
    ingress_decision: MaterialIngressDecision,
) -> bool:
    """对象写入成功后原子发布来源；解析调度由资料集确认路径统一触发。"""

    def operation(connection: sqlite3.Connection) -> bool:
        row = fetch_one(connection,
            """
            update material_sources
            set status = 'ready', updated_at = utc_now()
            where id = ?1 and workspace_id = ?2 and account_id = ?3
              and status = 'uploading'
            returning *
            """,
            source_id,
            workspace_id,
            account_id,
        )
        if row is None:
            already_published = fetch_value(
                connection, "SELECT 1 FROM material_sources WHERE id = ? AND workspace_id = ? AND account_id = ? AND status = 'ready'",
                source_id, workspace_id, account_id,
            )
            if already_published is not None:
                return False
            raise MaterialOwnershipError(str(source_id))
        route = next(
            (
                step.get("route")
                for step in row["processing_steps"]
                if step.get("step") == "routed"
            ),
            None,
        )
        execute(connection,
            """
            insert into material_events
              (workspace_id, source_id, actor, event_type, payload)
            values (?1, ?2, 'system', 'extraction_deferred', ?3)
            """,
            workspace_id,
            source_id,
            {"route": route},
        )
        execute(connection,
            """
            insert into material_events
              (workspace_id, source_id, actor, event_type, payload)
            values (?1, ?2, 'system', 'source_ingress_decided', ?3)
            """,
            workspace_id,
            source_id,
            ingress_decision.model_dump(mode="json"),
        )
        return True

    return await database.write(operation)


async def fail_source_upload(
    database: SQLiteDatabase,
    *,
    account_id: UUID,
    workspace_id: UUID,
    source_id: UUID,
    error: MaterialProcessingError,
    ingress_decision: MaterialIngressDecision | None = None,
) -> None:
    """把 durable upload intent 收敛为可见失败态，保留重试与审计依据。"""

    def operation(connection: sqlite3.Connection) -> None:
        row = fetch_one(connection,
            """
            update material_sources
            set status = 'failed', error = ?4, updated_at = utc_now()
            where id = ?1 and workspace_id = ?2 and account_id = ?3
              and status = 'uploading'
            returning id
            """,
            source_id,
            workspace_id,
            account_id,
            error.model_dump(mode="json"),
        )
        if row is None:
            raise MaterialOwnershipError(str(source_id))
        execute(connection,
            """
            insert into material_events
              (workspace_id, source_id, actor, event_type, payload)
            values (?1, ?2, 'system', 'source_upload_failed', ?3)
            """,
            workspace_id,
            source_id,
            {
                "failureStage": error.failure_stage,
                "reason": error.reason,
                "retryable": error.retryable,
            },
        )
        if ingress_decision is not None:
            execute(connection,
                """
                insert into material_events
                  (workspace_id, source_id, actor, event_type, payload)
                values (?1, ?2, 'system', 'source_ingress_decided', ?3)
                """,
                workspace_id,
                source_id,
                ingress_decision.model_dump(mode="json"),
            )

    return await database.write(operation)


async def get_workspace_by_report(
    database: SQLiteDatabase, *, account_id: UUID, report_id: UUID
) -> MaterialWorkspace | None:
    """按 Report 返回当前活动 workspace；无权访问与不存在均不泄露行。"""

    def operation(connection: sqlite3.Connection) -> MaterialWorkspace | None:
        row = fetch_one(connection,
            """
            select * from material_workspaces
            where report_id = ?1 and account_id = ?2 and status = 'active'
            """,
            report_id,
            account_id,
        )
        return _workspace(row) if row is not None else None

    return await database.read(operation)


async def get_source(
    database: SQLiteDatabase, *, account_id: UUID, workspace_id: UUID, source_id: UUID
) -> MaterialSource:
    """读取 Account 所有权范围内的单一来源。"""

    def operation(connection: sqlite3.Connection) -> MaterialSource:
        row = fetch_one(connection,
            """
            select * from material_sources
            where id = ?1 and workspace_id = ?2 and account_id = ?3
            """,
            source_id,
            workspace_id,
            account_id,
        )
        if row is None:
            raise MaterialOwnershipError(str(source_id))
        return _source(row)

    return await database.read(operation)


async def append_event(
    database: SQLiteDatabase,
    *,
    workspace_id: UUID,
    actor: Literal["user", "system", "agent"],
    event_type: str,
    payload: dict | None = None,
    source_id: UUID | None = None,
) -> int:
    """追加审计事件；本模块不提供 update/delete 事件接口。"""

    def operation(connection: sqlite3.Connection) -> int:
        return fetch_value(connection,
            """
            insert into material_events (workspace_id, source_id, actor, event_type, payload)
            values (?1, ?2, ?3, ?4, ?5)
            returning id
            """,
            workspace_id,
            source_id,
            actor,
            event_type,
            payload or {},
        )

    return await database.write(operation)
