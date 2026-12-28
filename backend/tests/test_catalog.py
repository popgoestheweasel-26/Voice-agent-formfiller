from app.catalog import match_selected
from app.schemas import Option


def test_exact_name_matches(catalog):
    r = catalog.resolve("clients", "ABC Capital")
    assert r.status == "matched" and r.option.id == "cli-001"


def test_misspelt_company_matches(catalog):
    r = catalog.resolve("companies", "XYZ Finanse")
    assert r.status == "matched" and r.option.id == "co-002"


def test_similar_companies_are_told_apart(catalog):
    assert catalog.resolve("companies", "XYZ Finance").option.id == "co-002"
    assert catalog.resolve("companies", "XYZ Financial Group").option.id == "co-003"


def test_duplicate_person_names_need_clarification(catalog):
    r = catalog.resolve("clients", "John Smith")
    assert r.status == "ambiguous"
    assert {c.option.id for c in r.candidates} == {"cli-006", "cli-007"}


def test_person_disambiguated_by_company(catalog):
    r = catalog.resolve("clients", "John Smith at Northwind")
    assert r.status == "matched" and r.option.id == "cli-007"


def test_display_string_from_clarification_resolves(catalog):
    r = catalog.resolve("clients", "John Smith (CFO, Northwind Holdings)")
    assert r.status == "matched" and r.option.id == "cli-007"


def test_generic_research_needs_clarification(catalog):
    r = catalog.resolve("research", "equity research")
    assert r.status == "ambiguous"
    assert {"res-001", "res-002"} <= {c.option.id for c in r.candidates}


def test_unknown_name_is_not_found(catalog):
    assert catalog.resolve("clients", "Totally Unknown Fund").status == "not_found"


def test_option_id_resolves(catalog):
    assert catalog.resolve("deals", "deal-002").option.id == "deal-002"


def test_match_selected_for_removal():
    selected = [Option(id="co-002", label="XYZ Finance"), Option(id="co-001", label="ABC Capital")]
    assert match_selected(selected, "xyz finance").id == "co-002"
    assert match_selected(selected, "Contoso") is None


def test_name_hints_for_speech_recognition(catalog):
    hint = catalog.name_hints()
    assert hint.startswith("Names: ") and hint.endswith(".")
    assert "Rahul Sharma" in hint and "Bluewater Asset Management" in hint and "Fabrikam Inc" in hint
    assert " - " not in hint                          # "ABC Capital - Block Trade" -> "ABC Capital"
    assert hint.count("ABC Capital,") <= 1            # no duplicates
    assert len(catalog.name_hints(max_chars=60)) <= 60  # capped for Whisper's prompt limit
