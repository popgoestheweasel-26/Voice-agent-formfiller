from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.catalog import Catalog, CatalogOption  # noqa: E402
from app.seed import SEED_OPTIONS  # noqa: E402


@pytest.fixture
def catalog() -> Catalog:
    return Catalog(CatalogOption(i, k, l, s, tuple(a)) for i, k, l, s, a in SEED_OPTIONS)
