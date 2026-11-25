# ABOUTME(en): Saves and reopens one report in a selected POSIX project directory.
# ABOUTME(en): The private snapshot stores V4 state, selected sources and the chapter resume point.
from __future__ import annotations

import fcntl
import hashlib
import os
import stat
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Literal, Sequence
from uuid import UUID, uuid4, uuid5

from pydantic import BaseModel, ConfigDict, Field, field_validator

from sustainability_desk.contract.knowledge_packages import (
    KnowledgePackage,
    load_knowledge_package,
)
from sustainability_desk.contract.models import Report
from sustainability_desk.contract.report_revision import build_report_revision
from sustainability_desk.contract.stored_report_state import (
    StoredGeneratedBlock,
    StoredReportStateV4,
)
from sustainability_desk.contract.structured_inputs import canonical_json_sha256
from sustainability_desk.plugin_workspace._files import (
    WORKSPACE_DATA_DIR,
    directory_fd,
    publish_file,
    read_source_file,
    regular_file,
    source_parts,
)
from sustainability_desk.plugin_workspace._section_edits import (
    ParagraphEdit,
    prepare_section_edits,
)
from sustainability_desk.plugin_workspace.review import BoardReview

_REPORT_FILE = "report.json"
_LOCK_FILE = "report.lock"
_WORD_RECEIPT = "word-delivery.json"


class WorkspaceRevisionConflict(ValueError):
    """The author must reload before applying an edit to the current report."""


class WorkspaceSourceChanged(ValueError):
    """A selected file no longer matches the saved reference."""

    def __init__(self, relative_path: str) -> None:
        """Keep the selected path available to the local adapter for recovery."""
        super().__init__("A selected original changed")
        self.relative_path = relative_path


class SourceReference(BaseModel):
    """Identify a selected original by its relative path and content digest."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    relative_path: str
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    selection_id: UUID | None = None

    @field_validator("relative_path")
    @classmethod
    def validate_path(cls, value: str) -> str:
        """Require a canonical path inside the selected project directory."""
        source_parts(value)
        return value

    def evidence_source_id(self, report_id: UUID) -> UUID:
        """Identify one attachment, even when the same path is selected again later."""
        return self.selection_id or uuid5(report_id, self.relative_path)


class SectionCommit(BaseModel):
    """A set of accepted block edits scoped to one chapter and a saved revision."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    base_revision: UUID
    section_key: str = Field(min_length=1)
    author: Literal["editor", "agent"]
    edits: tuple[ParagraphEdit, ...] = Field(min_length=1)


class _Snapshot(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    format_version: Literal[2]
    report_id: UUID
    revision: UUID
    knowledge_package_id: str = Field(pattern=r"^[a-z0-9_]+$")
    sources: tuple[SourceReference, ...]
    state: StoredReportStateV4
    last_section_key: str | None = None
    # A null digest records an edit made before this workspace accepted any Agent baseline.
    agent_baselines: dict[str, str | None] = Field(default_factory=dict)
    board_review: BoardReview = Field(default_factory=BoardReview)

    @field_validator("sources")
    @classmethod
    def _unique_paths(
        cls, sources: tuple[SourceReference, ...]
    ) -> tuple[SourceReference, ...]:
        if len({source.relative_path for source in sources}) != len(sources):
            raise ValueError("Workspace source paths must be unique")
        return sources


@dataclass(frozen=True)
class WorkspaceReport:
    """The saved revision, its structured projection and its resume point."""

    report_id: UUID
    revision: UUID
    report: Report
    state: StoredReportStateV4
    sources: tuple[SourceReference, ...]
    last_section_key: str | None
    edited_block_ids: frozenset[str]
    board_review: BoardReview


class WordReceipt(BaseModel):
    """Identify the last acknowledged formal Word publication."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    report_id: UUID
    revision: UUID
    evidence_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    file_name: str = Field(pattern=r"^sustainability-report-[0-9a-f]{32}\.docx$")
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


def _evidence_fingerprint(snapshot: _Snapshot) -> str:
    return canonical_json_sha256({
        "sources": [source.model_dump(mode="json") for source in snapshot.sources],
        "confirmed": sorted(snapshot.board_review.confirmed_fingerprints),
    })


def _block_fingerprint(block: StoredGeneratedBlock) -> str:
    return hashlib.sha256(
        block.model_dump_json(by_alias=True).encode("utf-8")
    ).hexdigest()


def _project(snapshot: _Snapshot) -> WorkspaceReport:
    state = snapshot.state
    package = load_knowledge_package(snapshot.knowledge_package_id)
    report = build_report_revision(
        state, package=package, tolerate_incomplete_assessment=True
    )
    stored_blocks = state.generatedBlocks
    return WorkspaceReport(
        report_id=snapshot.report_id,
        revision=snapshot.revision,
        report=report,
        state=state,
        sources=snapshot.sources,
        last_section_key=snapshot.last_section_key,
        edited_block_ids=frozenset(
            block_id
            for block_id, digest in snapshot.agent_baselines.items()
            if block_id in stored_blocks
            and _block_fingerprint(stored_blocks[block_id]) != digest
        ),
        board_review=snapshot.board_review,
    )


@contextmanager
def _write_lock(directory: int) -> Iterator[None]:
    fd = os.open(
        _LOCK_FILE,
        os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_RDWR,
        0o600,
        dir_fd=directory,
    )
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("Invalid workspace report lock")
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _read_snapshot(directory: int) -> _Snapshot:
    with regular_file(_REPORT_FILE, parent=directory) as stream:
        return _Snapshot.model_validate_json(stream.read())


def _recheck_source(
    root: int, source: SourceReference, *, include_bytes: bool = False
) -> bytes | None:
    try:
        digest, data = read_source_file(
            root, source.relative_path, include_bytes=include_bytes
        )
    except (OSError, ValueError) as exc:
        raise WorkspaceSourceChanged(source.relative_path) from exc
    if digest != source.sha256:
        raise WorkspaceSourceChanged(source.relative_path)
    return data


def _publish(root: int, directory: int, snapshot: _Snapshot) -> None:
    def verify_sources() -> None:
        for source in snapshot.sources:
            _recheck_source(root, source)

    payload = snapshot.model_dump_json(by_alias=True).encode("utf-8")
    publish_file(directory, _REPORT_FILE, payload, before_replace=verify_sources)


class ReportWorkspace:
    """Private file-backed report storage for a chosen local project root."""

    def __init__(self, root: Path) -> None:
        """Anchor all file access to the selected project root."""
        self._root = root.resolve(strict=True)

    def initialize_report(
        self,
        state: StoredReportStateV4,
        *,
        package: KnowledgePackage,
        selected_paths: Sequence[str] = (),
        report_id: UUID | None = None,
    ) -> WorkspaceReport:
        """Initialize a report from trusted V4 state and explicitly selected originals."""
        if package.manifest.sealed:
            raise ValueError("This knowledge package is closed to new reports")
        state = StoredReportStateV4.model_validate(state.model_dump(by_alias=True))
        with directory_fd(self._root) as root:
            sources = tuple(
                SourceReference(
                    relative_path=path, sha256=read_source_file(root, path)[0]
                )
                for path in selected_paths
            )
            snapshot = _Snapshot(
                format_version=2,
                report_id=report_id or uuid4(),
                revision=uuid4(),
                knowledge_package_id=package.id,
                sources=sources,
                state=state,
            )
            result = _project(snapshot)
            try:
                os.mkdir(WORKSPACE_DATA_DIR, 0o700, dir_fd=root)
            except FileExistsError:
                pass
            with (
                directory_fd(WORKSPACE_DATA_DIR, parent=root) as directory,
                _write_lock(directory),
            ):
                try:
                    os.stat(_REPORT_FILE, dir_fd=directory, follow_symlinks=False)
                except FileNotFoundError:
                    _publish(root, directory, snapshot)
                else:
                    raise FileExistsError("The workspace already contains a report")
        return result

    def open(self) -> WorkspaceReport:
        """Reopen the last saved revision, even when a selected original has changed."""
        with (
            directory_fd(self._root) as root,
            directory_fd(WORKSPACE_DATA_DIR, parent=root) as directory,
        ):
            snapshot = _read_snapshot(directory)
        return _project(snapshot)

    def read_source(self, revision: UUID, relative_path: str) -> bytes:
        """Return verified bytes of a selected original for one saved revision."""
        with (
            directory_fd(self._root) as root,
            directory_fd(WORKSPACE_DATA_DIR, parent=root) as directory,
        ):
            snapshot = _read_snapshot(directory)
            if revision != snapshot.revision:
                raise WorkspaceRevisionConflict("The saved report has changed")
            source = next(
                (ref for ref in snapshot.sources if ref.relative_path == relative_path),
                None,
            )
            if source is None:
                raise ValueError("The original was not selected")
            data = _recheck_source(root, source, include_bytes=True)
            assert data is not None
            return data

    def changed_selected_sources(self, revision: UUID) -> frozenset[str]:
        """Report unavailable or changed originals without discarding the saved view."""
        with (
            directory_fd(self._root) as root,
            directory_fd(WORKSPACE_DATA_DIR, parent=root) as directory,
        ):
            snapshot = _read_snapshot(directory)
            if revision != snapshot.revision:
                raise WorkspaceRevisionConflict("The saved report has changed")
            changed: set[str] = set()
            for source in snapshot.sources:
                try:
                    _recheck_source(root, source)
                except WorkspaceSourceChanged:
                    changed.add(source.relative_path)
            return frozenset(changed)

    def publish_word(self, revision: UUID, content: bytes) -> str:
        """Bind a new Word artifact to the same saved report revision and originals."""
        with (
            directory_fd(self._root) as root,
            directory_fd(WORKSPACE_DATA_DIR, parent=root) as directory,
            _write_lock(directory),
        ):
            snapshot = _read_snapshot(directory)
            if revision != snapshot.revision:
                raise WorkspaceRevisionConflict("The saved report has changed")

            def verify_sources() -> None:
                for source in snapshot.sources:
                    _recheck_source(root, source)

            name = f"sustainability-report-{uuid4().hex}.docx"
            receipt = WordReceipt(
                report_id=snapshot.report_id,
                revision=revision,
                evidence_fingerprint=_evidence_fingerprint(snapshot),
                file_name=name,
                sha256=hashlib.sha256(content).hexdigest(),
            )
            publish_file(root, name, content, before_replace=verify_sources, replace=False)
            publish_file(
                directory, _WORD_RECEIPT, receipt.model_dump_json().encode("utf-8"),
                before_replace=verify_sources,
            )
        return name

    def has_current_word(self, revision: UUID) -> bool:
        """Check whether the receipt and its file belong to the current verified inputs."""
        with (
            directory_fd(self._root) as root,
            directory_fd(WORKSPACE_DATA_DIR, parent=root) as directory,
            _write_lock(directory),
        ):
            snapshot = _read_snapshot(directory)
            if snapshot.revision != revision:
                raise WorkspaceRevisionConflict("The saved report has changed")
            try:
                with regular_file(_WORD_RECEIPT, parent=directory) as stream:
                    receipt = WordReceipt.model_validate_json(stream.read())
                if (
                    receipt.report_id != snapshot.report_id
                    or receipt.revision != revision
                    or receipt.evidence_fingerprint != _evidence_fingerprint(snapshot)
                ):
                    return False
                for source in snapshot.sources:
                    _recheck_source(root, source)
                digest, _ = read_source_file(root, receipt.file_name)
                return digest == receipt.sha256
            except (OSError, ValueError):
                return False

    def commit_report_state(
        self,
        revision: UUID,
        state: StoredReportStateV4,
        *,
        section_key: str | None = None,
        review: BoardReview | None = None,
        generated_block_ids: frozenset[str] = frozenset(),
    ) -> WorkspaceReport:
        """Publish state assembled by the trusted input or generation boundary."""
        with (
            directory_fd(self._root) as root,
            directory_fd(WORKSPACE_DATA_DIR, parent=root) as directory,
            _write_lock(directory),
        ):
            snapshot = _read_snapshot(directory)
            if snapshot.revision != revision:
                raise WorkspaceRevisionConflict("The saved report has changed")
            if state == snapshot.state and (review is None or review == snapshot.board_review):
                return _project(snapshot)
            baselines = dict(snapshot.agent_baselines)
            for block_id in generated_block_ids:
                baselines[block_id] = _block_fingerprint(state.generatedBlocks[block_id])
            current = snapshot.model_copy(update={
                "revision": uuid4(),
                "state": StoredReportStateV4.model_validate(state.model_dump(by_alias=True)),
                "last_section_key": section_key or snapshot.last_section_key,
                "board_review": review if review is not None else snapshot.board_review,
                "agent_baselines": baselines,
            })
            projected = _project(current)
            _publish(root, directory, current)
        return projected

    def save_board_review(
        self, base_revision: UUID, review: BoardReview
    ) -> WorkspaceReport:
        """Publish the chapter review with the same revision and source checks as edits."""
        review = BoardReview.model_validate(review.model_dump())
        with (
            directory_fd(self._root) as root,
            directory_fd(WORKSPACE_DATA_DIR, parent=root) as directory,
            _write_lock(directory),
        ):
            snapshot = _read_snapshot(directory)
            if base_revision != snapshot.revision:
                raise WorkspaceRevisionConflict("The saved report has changed")
            next_snapshot = snapshot.model_copy(
                update={"revision": uuid4(), "board_review": review}
            )
            result = _project(next_snapshot)
            _publish(root, directory, next_snapshot)
        return result

    def refresh_selected_sources(self, base_revision: UUID) -> WorkspaceReport:
        """Accept updated revisions of the existing, explicitly selected originals."""
        return self._update_selected_sources(base_revision)

    def reselect_sources(
        self, base_revision: UUID, selected_paths: Sequence[str]
    ) -> WorkspaceReport:
        """Replace the user-approved originals and detach citations to deselected paths."""
        paths = tuple(selected_paths)
        if len(set(paths)) != len(paths):
            raise ValueError("Workspace source paths must be unique")
        return self._update_selected_sources(base_revision, paths)

    def _update_selected_sources(
        self, base_revision: UUID, paths: tuple[str, ...] | None = None
    ) -> WorkspaceReport:
        with (
            directory_fd(self._root) as root,
            directory_fd(WORKSPACE_DATA_DIR, parent=root) as directory,
            _write_lock(directory),
        ):
            snapshot = _read_snapshot(directory)
            if base_revision != snapshot.revision:
                raise WorkspaceRevisionConflict("The saved report has changed")
            previous_sources = {source.relative_path: source for source in snapshot.sources}
            if paths is None:
                paths = tuple(previous_sources)
            refreshed: list[SourceReference] = []
            for path in paths:
                source_parts(path)
                try:
                    digest, _ = read_source_file(root, path)
                except (OSError, ValueError) as exc:
                    raise WorkspaceSourceChanged(path) from exc
                previous = previous_sources.get(path)
                refreshed.append(SourceReference(
                    relative_path=path, sha256=digest,
                    selection_id=previous.selection_id if previous is not None else uuid4(),
                ))
            sources = tuple(refreshed)
            if sources == snapshot.sources:
                return _project(snapshot)
            review = snapshot.board_review.retain_selected_sources(frozenset(paths))
            next_snapshot = snapshot.model_copy(
                update={"revision": uuid4(), "sources": sources, "board_review": review}
            )
            result = _project(next_snapshot)
            _publish(root, directory, next_snapshot)
        return result

    def commit_section(
        self, commit: SectionCommit, *, board_review: BoardReview | None = None
    ) -> WorkspaceReport:
        """Check the base and sources, then publish all accepted edits as one revision."""
        commit = SectionCommit.model_validate(commit.model_dump())
        if board_review is not None:
            board_review = BoardReview.model_validate(board_review.model_dump())
        with (
            directory_fd(self._root) as root,
            directory_fd(WORKSPACE_DATA_DIR, parent=root) as directory,
            _write_lock(directory),
        ):
            snapshot = _read_snapshot(directory)
            if commit.base_revision != snapshot.revision:
                raise WorkspaceRevisionConflict("The saved report has changed")
            current = _project(snapshot)
            changed = prepare_section_edits(
                current.report, commit.section_key, commit.edits
            )
            state = snapshot.state.model_copy(
                update={
                    "generatedBlocks": {**snapshot.state.generatedBlocks, **changed}
                }
            )
            baselines = snapshot.agent_baselines.copy()
            for block_id, block in changed.items():
                if commit.author == "agent":
                    baselines[block_id] = _block_fingerprint(block)
                else:
                    baselines.setdefault(block_id, None)
            next_snapshot = snapshot.model_copy(
                update={
                    "revision": uuid4(),
                    "last_section_key": commit.section_key,
                    "agent_baselines": baselines,
                    "state": state,
                    "board_review": (
                        snapshot.board_review if board_review is None else board_review
                    ),
                }
            )
            result = _project(next_snapshot)
            _publish(root, directory, next_snapshot)
        return result
