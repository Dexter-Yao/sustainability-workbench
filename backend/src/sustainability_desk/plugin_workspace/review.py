# ABOUTME(en): Workspace-local evidence choices and review receipts for the board statement.
# ABOUTME(en): The saved report revision owns these facts alongside, but outside, the V4 report state.
from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, field_validator

from sustainability_desk.plugin_workspace._files import source_parts

type EvidenceFingerprint = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class EvidenceLocation(BaseModel):
    """Identify exact document paragraphs or plain-text lines in a selected original."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    relative_path: str
    ordinals: tuple[Annotated[int, Field(ge=1)], ...] = Field(min_length=1)

    @field_validator("relative_path")
    @classmethod
    def check_relative_path(cls, path: str) -> str:
        """Require an original inside the selected workspace."""
        source_parts(path)
        return path

    @field_validator("ordinals")
    @classmethod
    def check_unique_ordinals(cls, ordinals: tuple[int, ...]) -> tuple[int, ...]:
        """Represent each exact location only once."""
        if len(set(ordinals)) != len(ordinals):
            raise ValueError("duplicate_evidence_locations")
        return ordinals


class BoardEvidenceSelection(BaseModel):
    """Chosen source locations and human assessments of board statement answers."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    citations_by_block: dict[str, tuple[EvidenceLocation, ...]] = Field(
        default_factory=dict
    )
    conflicting_blocks: frozenset[str] = frozenset()


class BoardReview(BaseModel):
    """Store the current selection, human batch receipts and the bases of saved prose."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    selection: BoardEvidenceSelection = Field(default_factory=BoardEvidenceSelection)
    confirmed_fingerprints: frozenset[EvidenceFingerprint] = frozenset()
    paragraph_bases: dict[str, EvidenceFingerprint] = Field(default_factory=dict)

    def retain_selected_sources(self, selected_paths: frozenset[str]) -> BoardReview:
        """Drop detached locators and require revalidation of the corresponding prose."""
        citations = {
            block_id: tuple(
                location
                for location in locations
                if location.relative_path in selected_paths
            )
            for block_id, locations in self.selection.citations_by_block.items()
        }
        if citations == self.selection.citations_by_block:
            return self
        affected = {
            block_id
            for block_id, locations in citations.items()
            if locations != self.selection.citations_by_block[block_id]
        }
        return self.model_copy(
            update={
                "selection": self.selection.model_copy(
                    update={"citations_by_block": citations}
                ),
                "paragraph_bases": {
                    block_id: basis
                    for block_id, basis in self.paragraph_bases.items()
                    if block_id not in affected
                },
            }
        )
