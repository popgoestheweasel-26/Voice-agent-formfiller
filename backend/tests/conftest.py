from __future__ import annotations

import atexit
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

import pytest

# Tests never reach a real CRM or webhook receiver, whatever backend/.env says: blank the two
# outgoing addresses before app.config reads .env (it does not override values already set).
# Tests that need one set it themselves, pointing at a server on this computer.
os.environ["CRM_URL"] = ""
os.environ["WEBHOOK_URL"] = ""
# Nor the values saved on the Configuration tab (data/crm_config.json, data/crm_ids.json), which
# override .env, nor its password: they point at an empty folder of their own.
_isolated = Path(tempfile.mkdtemp(prefix="crm-test-"))
atexit.register(shutil.rmtree, _isolated, True)
os.environ["CRM_CONFIG"] = str(_isolated / "crm_config.json")
os.environ["CRM_ID_MAP"] = str(_isolated / "crm_ids.json")
os.environ["CONFIG_PASSWORD"] = ""
os.environ["CRM_CLIENTS_URL"] = ""
os.environ["CRM_EXECS_URL"] = ""
os.environ["CRM_CLIENTS_API_KEY"] = ""
# Test apps do not load the speech voice at start (the real voice is tested on its own).
os.environ.setdefault("TTS_PRELOAD", "false")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.catalog import Catalog, CatalogOption  # noqa: E402
from app.providers.base import Health, ProviderError  # noqa: E402
from app.schemas import FormSnapshot, Option  # noqa: E402
from app.seed import SEED_OPTIONS  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures"


@pytest.fixture
def catalog() -> Catalog:
    return Catalog(CatalogOption(i, k, l, s, tuple(a)) for i, k, l, s, a in SEED_OPTIONS)


class FakeBrowser:
    """Applies patches the way the browser's form store does and records actions."""

    def __init__(self) -> None:
        self.state = FormSnapshot(date="2026-12-24", time="15:29", activity_format="Call",
                                  sources={"date": "default", "time": "default", "activity_format": "default"})
        self.actions: list[str] = []
        self.patches: list[dict] = []
        self.mode = "continuous"
        self.review_open = False
        self.saved: list[FormSnapshot] = []

    def current_state(self) -> FormSnapshot:
        return self.state

    def manual(self, **values: Any) -> None:
        s = self.state.model_copy(deep=True)
        for k, v in values.items():
            setattr(s, k, v)
            s.sources[k] = "manual"
        self.state = s

    async def apply_patch(self, patch: dict) -> dict:
        self.patches.append(patch)
        s = self.state.model_copy(deep=True)
        applied = []
        for key in ("fund_client", "deal"):
            if key in patch:
                setattr(s, key, Option(**patch[key]))
                applied.append(key)
        for key in ("corporate_access", "cc_internal_team", "date", "time", "topic", "activity_format"):
            if key in patch:
                setattr(s, key, patch[key])
                applied.append(key)
        for fld in ("companies", "research"):
            if f"{fld}_remove" in patch:
                setattr(s, fld, [o for o in getattr(s, fld) if o.id not in patch[f"{fld}_remove"]])
            if f"{fld}_add" in patch:
                getattr(s, fld).extend(Option(**o) for o in patch[f"{fld}_add"])
            if f"{fld}_add" in patch or f"{fld}_remove" in patch:
                applied.append(fld)
        if "notes_html" in patch:
            s.notes_html = patch["notes_html"] if patch.get("notes_mode") == "replace" else s.notes_html + patch["notes_html"]
            s.notes_text = s.notes_html
            applied.append("notes")
        for f in applied:
            s.sources[f] = "voice"
        self.state = s
        return {"applied_keys": applied}

    async def request_action(self, action: str, payload: dict) -> dict:
        self.actions.append(action)
        if action == "open_review":
            self.review_open = True
        if action == "submit":
            if not self.review_open:
                return {"ok": False, "error": "review not open"}
            self.saved.append(self.state)
            return {"ok": True, "id": f"act-{len(self.saved)}"}
        return {"ok": True}

    async def set_mode(self, mode: str) -> None:
        self.mode = mode


def blank(**fields: Any) -> str:
    """A complete extraction JSON with the given fields set."""
    base = {"intent": "fill", "fund_client": None, "deal": None, "date": None, "time": None, "topic": None,
            "activity_format": None, "companies_add": [], "companies_remove": [], "research_add": [],
            "research_remove": [], "corporate_access": None, "cc_internal_team": None, "notes": None,
            "clarification_choice": None}
    base.update(fields)
    return json.dumps(base)


class FakeLLM:
    """Returns scripted raw outputs in order; records prompts it was sent."""

    name = "fake-llm"
    local = True
    model = "fake"

    def __init__(self, *outputs: str | Exception):
        self.outputs = list(outputs)
        self.calls: list[str] = []

    async def complete_json(self, system: str, user: str, schema: dict) -> str:
        self.calls.append(user)
        if not self.outputs:
            return blank()
        out = self.outputs.pop(0)
        if isinstance(out, Exception):
            raise out
        return out

    async def health(self) -> Health:
        return Health(True, "ready", {})


class FailingLLM(FakeLLM):
    def __init__(self) -> None:
        super().__init__(ProviderError("Ollama is not reachable at http://localhost:11434. Is it running?"))
