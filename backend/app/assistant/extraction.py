"""Strict schema for what the LLM may return, and its validation.

The LLM only describes what the user said. It produces no ids, no records and no actions;
the backend decides what to do with each value. Unknown keys are rejected
(extra="forbid"); invalid JSON is retried once and then reported as a failure.
"""

from __future__ import annotations

import json
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from ..providers.base import LLMProvider, ProviderError

Intent = Literal["fill", "review", "confirm_save", "cancel", "other"]


class NameRef(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(max_length=120, description="Name exactly as the user said it")
    qualifier: str | None = Field(
        default=None, max_length=120,
        description="Words the user used to tell this person apart: their company, city or role",
    )


def _short_list(v: list[str] | None) -> list[str]:
    out = []
    for x in v or []:
        x = " ".join(str(x).split())[:120]
        if x and x.lower() not in {o.lower() for o in out}:
            out.append(x)
    return out[:10]


class Extraction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    intent: Intent = "fill"
    fund_client: NameRef | None = None
    deal: str | None = Field(default=None, max_length=160)
    date: str | None = Field(default=None, max_length=60)
    time: str | None = Field(default=None, max_length=30)
    topic: str | None = Field(default=None, max_length=200)
    activity_format: str | None = Field(default=None, max_length=40)
    companies_add: list[str] = Field(default_factory=list)
    companies_remove: list[str] = Field(default_factory=list)
    research_add: list[str] = Field(default_factory=list)
    research_remove: list[str] = Field(default_factory=list)
    corporate_access: bool | None = None
    cc_internal_team: bool | None = None
    notes: str | None = Field(default=None, max_length=4000)
    clarification_choice: int | None = Field(default=None, ge=1, le=10)

    @field_validator("companies_add", "companies_remove", "research_add", "research_remove", mode="before")
    @classmethod
    def _lists(cls, v: Any) -> list[str]:
        return _short_list(v if isinstance(v, list) else [])

    @field_validator("deal", "date", "time", "topic", "activity_format", "notes", mode="before")
    @classmethod
    def _blank_to_none(cls, v: Any) -> Any:
        if isinstance(v, str):
            v = v.strip()
            if not v or v.lower() in ("null", "none", "n/a", "unknown"):
                return None
        return v

    @field_validator("fund_client", mode="before")
    @classmethod
    def _client(cls, v: Any) -> Any:
        if isinstance(v, str):
            v = {"name": v} if v.strip() else None
        if isinstance(v, dict) and not str(v.get("name") or "").strip():
            return None
        return v

    def is_empty(self) -> bool:
        """True when no form field was extracted (the intent may still be set)."""
        return not any(
            [self.fund_client, self.deal, self.date, self.time, self.topic, self.activity_format,
             self.companies_add, self.companies_remove, self.research_add, self.research_remove,
             self.corporate_access is not None, self.cc_internal_team is not None, self.notes,
             self.clarification_choice]
        )


def _schema() -> dict[str, Any]:
    """JSON schema given to the LLM for constrained decoding (no $refs, small models cope better)."""
    s = {"type": "string"}
    ns = {"type": ["string", "null"]}
    nb = {"type": ["boolean", "null"]}
    arr = {"type": "array", "items": s}
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "intent": {"type": "string", "enum": list(Intent.__args__)},
            "fund_client": {
                "type": ["object", "null"],
                "additionalProperties": False,
                "properties": {"name": s, "qualifier": ns},
                "required": ["name", "qualifier"],
            },
            "deal": ns, "date": ns, "time": ns, "topic": ns, "activity_format": ns,
            "companies_add": arr, "companies_remove": arr, "research_add": arr, "research_remove": arr,
            "corporate_access": nb, "cc_internal_team": nb, "notes": ns,
            "clarification_choice": {"type": ["integer", "null"]},
        },
        "required": ["intent", "fund_client", "deal", "date", "time", "topic", "activity_format",
                     "companies_add", "companies_remove", "research_add", "research_remove",
                     "corporate_access", "cc_internal_team", "notes", "clarification_choice"],
    }


EXTRACTION_SCHEMA = _schema()


class ExtractionFailed(Exception):
    pass


def parse_extraction(raw: str) -> Extraction:
    text = raw.strip()
    # Tolerate code fences or prose around the object; take the outermost {...}.
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ExtractionFailed("no JSON object in model output")
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError as e:
        raise ExtractionFailed(f"invalid JSON: {e.msg}") from e
    if not isinstance(data, dict):
        raise ExtractionFailed("JSON is not an object")
    try:
        return Extraction.model_validate(data)
    except ValidationError as e:
        raise ExtractionFailed(f"schema violation: {e.errors()[0]['loc']} {e.errors()[0]['msg']}") from e


async def extract(llm: LLMProvider, system: str, user: str) -> Extraction:
    """One call, one retry on malformed output. Provider errors propagate (no fallback)."""
    last: Exception | None = None
    for attempt in range(2):
        prompt = user if attempt == 0 else f"{user}\n\nYour previous reply was invalid ({last}). Reply with ONLY the JSON object."
        raw = await llm.complete_json(system, prompt, EXTRACTION_SCHEMA)
        try:
            return parse_extraction(raw)
        except ExtractionFailed as e:
            last = e
    raise ExtractionFailed(str(last))


__all__ = ["Extraction", "NameRef", "EXTRACTION_SCHEMA", "ExtractionFailed", "extract", "parse_extraction", "ProviderError"]
