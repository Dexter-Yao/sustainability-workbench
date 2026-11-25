# ABOUTME(en): Applies prose edits to writable blocks in a visible chapter of the saved Report.
from __future__ import annotations

from typing import Iterator, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from sustainability_desk.contract.models import Block, Inline, Report, Section
from sustainability_desk.contract.stored_report_state import StoredGeneratedBlock
from sustainability_desk.contract.visibility import visible


class SectionEditRejected(ValueError):
    """The proposed edit falls outside the current report's writable content."""


class ParagraphEdit(BaseModel):
    """Replace one paragraph with text runs carrying existing Inline marks."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["paragraph"] = "paragraph"
    block_id: str = Field(min_length=1)
    content: tuple[Inline, ...]

    @field_validator("content")
    @classmethod
    def validate_text_runs(cls, content: tuple[Inline, ...]) -> tuple[Inline, ...]:
        """Keep report references and their fallback text owned by the template."""
        if any(
            run.kind != "text"
            or run.text is None
            or run.ref is not None
            or run.fallback is not None
            for run in content
        ):
            raise ValueError("Paragraph edits accept text runs only")
        return content


def is_editable_paragraph(block: Block) -> bool:
    """Match the standalone report's editable prose boundary."""
    return (
        block.type == "paragraph"
        and block.blockType in {"generative", "constrained"}
        and not block.listType
        and block.state not in {"locked", "omitted"}
    )


def _section_blocks(
    sections: list[Section], report: Report, target: str, *, in_target: bool = False
) -> Iterator[Block]:
    for section in sections:
        if not visible(section, report):
            continue
        selected = in_target or section.key == target
        if selected:
            yield from (block for block in section.blocks if visible(block, report))
        yield from _section_blocks(
            section.children or [], report, target, in_target=selected
        )


def prepare_section_edits(
    report: Report, section_key: str, edits: tuple[ParagraphEdit, ...]
) -> dict[str, StoredGeneratedBlock]:
    """Check proposed edits against the current chapter and form V4 paragraph updates."""
    blocks = {
        block.id: block
        for block in _section_blocks(report.sections, report, section_key)
    }
    paragraphs: dict[str, StoredGeneratedBlock] = {}
    for edit in edits:
        block = blocks.get(edit.block_id)
        if block is None:
            raise SectionEditRejected("Block is outside the visible chapter")
        if not is_editable_paragraph(block):
            raise SectionEditRejected("Block is not an editable paragraph")
        paragraphs[block.id] = StoredGeneratedBlock(
            content=list(edit.content), state="ready"
        )
    return paragraphs
