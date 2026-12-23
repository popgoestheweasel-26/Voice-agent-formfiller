"""Pydantic models shared by the REST API, the voice bridge and the tool handlers."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

FieldSource = Literal["default", "voice", "manual"]


class Option(BaseModel):
    """An option that exists in the catalog. Autocomplete fields only ever hold these."""

    id: str
    label: str
    sublabel: str | None = None

    @property
    def display(self) -> str:
        return f"{self.label} ({self.sublabel})" if self.sublabel else self.label


class FormSnapshot(BaseModel):
    """The form as the browser currently shows it. The browser is the source of truth."""

    fund_client: Option | None = None
    corporate_access: bool = False
    deal: Option | None = None
    date: str = ""  # YYYY-MM-DD
    time: str = ""  # HH:MM, 24h
    topic: str = ""
    activity_format: str = ""
    companies: list[Option] = Field(default_factory=list)
    research: list[Option] = Field(default_factory=list)
    cc_internal_team: bool = False
    notes_html: str = ""
    notes_text: str = ""
    files: list[str] = Field(default_factory=list)
    sources: dict[str, FieldSource] = Field(default_factory=dict)


class ActivityCreate(BaseModel):
    """Payload of the final save. Options are re-checked against the catalog in strict mode;
    in relaxed mode values that are not in the catalog are stored as given."""

    fund_client: Option | None = None
    corporate_access: bool = False
    deal: Option | None = None
    date: str = ""
    time: str = ""
    topic: str = ""
    activity_format: str = ""
    companies: list[Option] = Field(default_factory=list)
    research: list[Option] = Field(default_factory=list)
    cc_internal_team: bool = False
    notes_html: str = ""
    transcription: str = ""
