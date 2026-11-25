# ABOUTME: 排版素材图片识别链的确定性预处理、Harness 冻结、DAL 幂等与编排接线测试。
# ABOUTME(en): Exercises the local SQLite queue with synthetic input and a controlled model response.
from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
from uuid import uuid4

import pytest
from PIL import Image
from pydantic_ai import Agent, BinaryContent
from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pypdf import PdfWriter

from sustainability_desk.llm.ai_observability import create_observation_run, observe_generation
from sustainability_desk.material.intake.file_agent_contract import FileMaterialScope, FileSourceRevision
from sustainability_desk.material.intake.image_agent_ai import (
    ImageUnderstandingAgentAdapter,
    build_image_understanding_agent,
    build_run_receipt,
    model_image_pixel_size,
    prepare_model_image,
)
from sustainability_desk.material.intake.image_agent_contract import (
    CertificateFact,
    ImageAgentContext,
    ImageAgentProductTask,
    ImageDossierDraft,
)
from sustainability_desk.material.intake.image_agent_ai import freeze_image_dossier
from sqlite_test_support import create_report, read_row, reserve_file, write_sql
from sustainability_desk.material.intake.models import UserFileDeclaration, ValidatedMaterialFile
from sustainability_desk.material.workspace import (
    LAYOUT_ASSET_PDF_MAX_PAGES,
    MaterialWorkspaceService,
    MaterialRequestError,
)
from sustainability_desk.persistence import material_agent_pipeline as pipeline_dal
from sustainability_desk.persistence import material_intake
from sustainability_desk.persistence import layout_evidence_assets as layout_asset_dal
from stage_test_support import TEST_UNIT_STAGE, unit_span
from knowledge_package_fixtures import SSE_PACKAGE
from sustainability_desk.llm.prompt_profiles import load_prompt_profile


# ---------------------------------------------------------------------------
# 确定性送模预处理
# ---------------------------------------------------------------------------

IMAGE_TEXTS = load_prompt_profile(SSE_PACKAGE).agent_instructions.image_agent


def _png_bytes(size: tuple[int, int], color=(10, 20, 30)) -> bytes:
    buffer = BytesIO()
    Image.new("RGB", size, color=color).save(buffer, format="PNG")
    return buffer.getvalue()


def _webp_bytes(size: tuple[int, int]) -> bytes:
    buffer = BytesIO()
    Image.new("RGB", size, color=(1, 2, 3)).save(buffer, format="WEBP")
    return buffer.getvalue()


def _single_page_pdf_bytes() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=100)
    buffer = BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def _multi_page_pdf_bytes(pages: int) -> bytes:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=200, height=100)
    buffer = BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def test_prepare_model_image_passes_through_small_png_unchanged() -> None:
    data = _png_bytes((64, 64))
    result = prepare_model_image(data, media_type="image/png")
    assert isinstance(result, BinaryContent)
    assert result.media_type == "image/png"
    assert result.data == data


def test_prepare_model_image_downscales_oversized_png() -> None:
    data = _png_bytes((3000, 100))
    result = prepare_model_image(data, media_type="image/png")
    assert result.media_type == "image/png"
    with Image.open(BytesIO(result.data)) as resized:
        assert max(resized.width, resized.height) <= 2048


def test_prepare_model_image_converts_webp_to_jpeg() -> None:
    data = _webp_bytes((64, 64))
    result = prepare_model_image(data, media_type="image/webp")
    assert result.media_type == "image/jpeg"
    with Image.open(BytesIO(result.data)) as decoded:
        assert decoded.format == "JPEG"


def test_prepare_model_image_renders_single_page_pdf_to_png() -> None:
    data = _single_page_pdf_bytes()
    result = prepare_model_image(data, media_type="application/pdf")
    assert result.media_type == "image/png"
    with Image.open(BytesIO(result.data)) as decoded:
        assert decoded.format == "PNG"


def test_model_image_pixel_size_reads_pdf_first_page_size() -> None:
    data = _single_page_pdf_bytes()
    width, height = model_image_pixel_size(data, media_type="application/pdf")
    assert width > 0 and height > 0


def test_model_image_pixel_size_reads_raw_image_size() -> None:
    data = _png_bytes((123, 45))
    width, height = model_image_pixel_size(data, media_type="image/png")
    assert (width, height) == (123, 45)


# ---------------------------------------------------------------------------
# Harness 冻结：scope alias -> scope_id、内容指纹
# ---------------------------------------------------------------------------


def _context(*, scopes: tuple[FileMaterialScope, ...] | None = None) -> ImageAgentContext:
    return ImageAgentContext(
        source_revision=FileSourceRevision(
            source_id=uuid4(), source_sha256="a" * 64, declaration_revision=1
        ),
        filename="certificate.png",
        material_kind="png",
        size_bytes=1024,
        declaration=UserFileDeclaration(
            description="", role="layout_asset", topic_tags=["comprehensive"],
            asset_title="ISO 14001 认证证书",
        ),
        product_task=ImageAgentProductTask(
            report_id=uuid4(),
            material_scopes=scopes or (
                FileMaterialScope(
                    alias="scope_1", scope_id="report-area:company_intro",
                    title="关于公司", kind="report_area",
                ),
            ),
        ),
    )


def test_freeze_image_dossier_maps_alias_to_scope_id_and_derives_fingerprint() -> None:
    context = _context()
    draft = ImageDossierDraft(
        summary="公司获得的 ISO 14001 环境管理体系认证证书。",
        category="certificate_or_award",
        caption="ISO 14001 环境管理体系认证证书",
        alt_text="一张印有 ISO 14001 认证字样的证书图片。",
        scope_alias="scope_1",
        placement_reason="证书与公司资质介绍直接相关。",
        certificate_fact=CertificateFact(
            certificate_name="ISO 14001 环境管理体系认证证书",
        ),
    )
    dossier = freeze_image_dossier(
        draft, context=context, scope_alias_to_id={"scope_1": "report-area:company_intro"},
    )
    assert dossier.scope_id == "report-area:company_intro"
    assert dossier.dossier_fingerprint


def test_freeze_image_dossier_rejects_unmapped_alias() -> None:
    context = _context()
    draft = ImageDossierDraft(
        summary="摘要", category="other", caption="题注", alt_text="替代文本",
        scope_alias="scope_unknown", placement_reason="理由",
    )
    with pytest.raises(ValueError, match="无法映射到报告范围"):
        freeze_image_dossier(draft, context=context, scope_alias_to_id={})


# ---------------------------------------------------------------------------
# Agent 适配器：真实工具调用协议经 FunctionModel 校验
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_adapter_run_retries_when_scope_alias_is_not_allowed(monkeypatch) -> None:
    """output_validator 必须在 scope_alias 越权时触发 ModelRetry 并最终收敛到合法值。"""

    context = _context()
    attempts: list[str] = []

    def respond(_messages, info: AgentInfo) -> ModelResponse:
        output_tool = info.output_tools[0]
        if not attempts:
            attempts.append("invalid")
            payload = {
                "summary": "摘要", "category": "other", "caption": "题注",
                "alt_text": "替代文本", "scope_alias": "scope_not_allowed",
                "placement_reason": "理由",
            }
        else:
            attempts.append("valid")
            payload = {
                "summary": "摘要", "category": "other", "caption": "题注",
                "alt_text": "替代文本", "scope_alias": "scope_1",
                "placement_reason": "理由",
            }
        return ModelResponse(parts=[ToolCallPart(output_tool.name, payload, tool_call_id=str(len(attempts)))])

    def fake_build_agent(_model_id, *, output_type, instructions, deps_type, **_):
        return Agent(FunctionModel(respond), output_type=output_type, deps_type=deps_type, instructions=instructions)

    monkeypatch.setattr("sustainability_desk.material.intake.image_agent_ai.build_agent", fake_build_agent)
    agent = build_image_understanding_agent("qwen3.7-plus", texts=IMAGE_TEXTS)
    adapter = ImageUnderstandingAgentAdapter(agent=agent, texts=IMAGE_TEXTS)
    image = BinaryContent(data=_png_bytes((16, 16)), media_type="image/png")
    observation = create_observation_run(TEST_UNIT_STAGE, contract_version="cv-test", model_id="qwen3.7-plus", workload_kind="product_generation",
        report_id=str(context.product_task.report_id), block_id="file:test",
    )
    with unit_span(observation), observe_generation(observation):
        draft = await adapter.run(context, image, observation=observation)
    assert attempts == ["invalid", "valid"]
    assert draft.scope_alias == "scope_1"


# ---------------------------------------------------------------------------
# Local image queue and asset promotion
# ---------------------------------------------------------------------------


@pytest.fixture
async def image_input(database, workbench):
    account_id = workbench[1].account_id
    report = await create_report(database, account_id)
    initial = _context()
    data = _png_bytes((8, 8))
    file = ValidatedMaterialFile(
        filename=initial.filename, kind="png", media_type="image/png",
        size_bytes=len(data), sha256=sha256(data).hexdigest(),
    )
    workspace, source, binding = await reserve_file(
        database, account_id, report, file, initial.declaration,
    )
    await write_sql(database, "UPDATE material_sources SET status = 'ready' WHERE id = ?", source.id)
    assert await pipeline_dal.never_enqueued_image_agent_binding_ids(
        database, account_id=account_id, report_id=report.id,
    ) == ()
    declaration = await material_intake.update_report_file_declaration(
        database, account_id=account_id, workspace_id=workspace.id,
        binding_id=binding.binding_id, expected_revision=1,
        declaration=initial.declaration.model_copy(update={"description": "用于展示公司环境管理体系认证。"}),
    )
    context = ImageAgentContext(
        source_revision=FileSourceRevision(
            source_id=source.id, source_sha256=source.sha256, declaration_revision=declaration.revision,
        ),
        filename=source.filename,
        material_kind="png",
        size_bytes=source.size_bytes,
        declaration=declaration,
        product_task=initial.product_task.model_copy(update={"report_id": report.id}),
    )
    return {
        "account_id": account_id, "report_id": report.id, "workspace_id": workspace.id,
        "binding_id": binding.binding_id, "declaration_revision_id": declaration.revision_id,
        "context": context, "input_fingerprint": "b" * 64,
        "idempotency_key": "image-agent:test", "harness_version": "image-agent@1",
    }


async def test_image_queue_resolves_only_current_bindings_and_retries_with_bounded_attempts(database, image_input):
    scope = {key: image_input[key] for key in ("account_id", "report_id")}
    assert await pipeline_dal.never_enqueued_image_agent_binding_ids(database, **scope) == (image_input["binding_id"],)

    run = await pipeline_dal.enqueue_image_agent_run(database, run_id=uuid4(), max_attempts=2, **image_input)
    replay = await pipeline_dal.enqueue_image_agent_run(database, run_id=uuid4(), max_attempts=2, **image_input)
    assert replay == run and run.status == "queued"
    assert await pipeline_dal.never_enqueued_image_agent_binding_ids(database, **scope) == ()
    assert await pipeline_dal.unfinished_image_agent_run_count(database, **scope) == 1
    assert (await pipeline_dal.material_pipeline_status(database, **scope)).image_queued_or_running == 1

    for attempt, expected_status in ((1, "queued"), (2, "failed")):
        lease = await pipeline_dal.claim_image_agent_run(database, worker_id="synthetic", report_id=run.report_id)
        assert lease is not None
        assert lease.run_id == run.run_id and lease.attempt == attempt
        receipt = build_run_receipt(
            run_id=run.run_id, attempt=attempt, context=run.context, observation_run_id=None,
            started_at=datetime.now(timezone.utc), failure_code="UnexpectedModelBehavior",
        )
        await pipeline_dal.finish_image_agent_run(
            database, run_id=run.run_id, lease_token=lease.lease_token, status="failed",
            output_payload=None, receipt=receipt, retryable_failure=True,
        )
        stored = await read_row(database, "SELECT status, failure_code, receipt FROM image_agent_runs WHERE id = ?", run.run_id)
        assert stored["status"] == expected_status
        assert stored["failure_code"] == "UnexpectedModelBehavior"
        assert stored["receipt"]["attempt"] == attempt

    assert await pipeline_dal.unfinished_image_agent_run_count(database, **scope) == 0
    assert (await pipeline_dal.material_pipeline_status(database, **scope)).image_queued_or_running == 0


async def test_successful_image_requires_a_result_and_cannot_be_retried(database, image_input):
    run = await pipeline_dal.enqueue_image_agent_run(database, run_id=uuid4(), **image_input)
    lease = await pipeline_dal.claim_image_agent_run(database, worker_id="synthetic", report_id=run.report_id)
    assert lease is not None
    receipt = build_run_receipt(
        run_id=run.run_id, attempt=lease.attempt, context=run.context, observation_run_id="synthetic",
        started_at=datetime.now(timezone.utc), dossier_fingerprint="c" * 64,
    )
    for output, retry in ((None, False), ({"synthetic": True}, True)):
        with pytest.raises(ValueError, match="requires its result and cannot be retried"):
            await pipeline_dal.finish_image_agent_run(
                database, run_id=run.run_id, lease_token=lease.lease_token, status="succeeded",
                output_payload=output, receipt=receipt, retryable_failure=retry,
            )
    stored = await read_row(database, "SELECT status, output_payload FROM image_agent_runs WHERE id = ?", run.run_id)
    assert tuple(stored) == ("running", None)


async def test_promoted_layout_asset_retains_user_caption_and_projects_new_category(database, image_input):
    report_id = image_input["report_id"]

    async def promote(caption: str, category: str, fingerprint: str):
        return await database.write(lambda connection: layout_asset_dal.promote_layout_asset_in_transaction(
            connection, report_id=report_id, account_id=image_input["account_id"],
            material_source_id=image_input["context"].source_revision.source_id,
            caption=caption, alt_text="证书图片", width_px=800, height_px=600, category=category,
            placement_scope_id="report-area:company_intro", fingerprint=fingerprint,
        ))

    asset_id = await promote("ISO 14001 认证证书", "certificate_or_award", "d" * 64)
    await layout_asset_dal.update_layout_asset_caption(
        database, report_id=report_id, asset_id=asset_id, caption="用户改写的题注",
    )
    assert await promote("模型重新识别的题注", "photo", "e" * 64) == asset_id

    for read_assets in (layout_asset_dal.current_layout_asset_records, layout_asset_dal.list_layout_assets_for_report):
        (asset,) = await read_assets(database, report_id)
        assert asset.asset_id == asset_id
        assert asset.version == 2
        assert asset.caption_source == "user" and asset.caption == "用户改写的题注"
        assert asset.category == "photo"


# ---------------------------------------------------------------------------
# 单页 PDF 准入
# ---------------------------------------------------------------------------


def _layout_asset_policy():
    return MaterialWorkspaceService.report_file_ingress_policy(SSE_PACKAGE)


def test_single_page_pdf_layout_asset_is_admitted() -> None:
    from sustainability_desk.material.intake.files import validate_material_file

    validated = validate_material_file(
        filename="poster.pdf", content_type="application/pdf", data=_single_page_pdf_bytes(),
    )
    declaration = UserFileDeclaration(
        description="", role="layout_asset", topic_tags=["comprehensive"], asset_title="海报",
    )
    MaterialWorkspaceService.validate_report_file_declaration_for_policy(
        declaration, validated, _layout_asset_policy(),
    )


def test_multi_page_pdf_layout_asset_is_rejected_with_page_count_in_message() -> None:
    from sustainability_desk.material.intake.files import validate_material_file

    validated = validate_material_file(
        filename="deck.pdf", content_type="application/pdf", data=_multi_page_pdf_bytes(2),
    )
    declaration = UserFileDeclaration(
        description="", role="layout_asset", topic_tags=["comprehensive"], asset_title="画册",
    )
    with pytest.raises(MaterialRequestError, match="仅接受单页 PDF（当前 2 页）"):
        MaterialWorkspaceService.validate_report_file_declaration_for_policy(
            declaration, validated, _layout_asset_policy(),
        )


def test_layout_asset_pdf_max_pages_constant_is_one() -> None:
    assert LAYOUT_ASSET_PDF_MAX_PAGES == 1
