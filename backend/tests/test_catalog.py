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


def test_name_hints_put_recent_names_first_and_leave_out_a_list_too_long_to_fit():
    from app.catalog import Catalog, CatalogOption
    many = [CatalogOption(f"crm-frep-{n}", "clients", f"Person {n:04d}", "Fund Client") for n in range(3000)]
    small = [CatalogOption("co-1", "companies", "Fabrikam Inc", None)]
    cat = Catalog(many + small)
    hint = cat.name_hints(first=["crm-frep-2999", "gone-id", "crm-frep-42"])
    assert hint.startswith("Names: Person 2999, Person 0042, ")
    assert "Fabrikam Inc" in hint and "Person 0000" not in hint   # not the first few by the alphabet
    assert Catalog(many).name_hints() == ""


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



# ------------------------------------------------------------------ type-ahead (the screen)
def labels(catalog, kind, q, limit=20):
    return [o.label for o in catalog.type_ahead(kind, q, limit)]


def test_type_ahead_finds_what_is_typed_partway(catalog):
    assert labels(catalog, "clients", "mich") == ["Michael Brown"]
    assert labels(catalog, "deals", "con") == ["Contoso Ltd - Series C Placement"]
    assert labels(catalog, "deals", "north") == ["Northwind Holdings - IPO 2027"]
    assert labels(catalog, "companies", "ap")[0] == "Apple Inc"
    assert labels(catalog, "clients", "sar ch") == ["Sarah Chen"]           # the start of each word
    assert labels(catalog, "clients", "rahul mum") == ["Rahul Sharma"]       # with the description
    assert labels(catalog, "clients", "capitl")[:2] == ["ABC Capital", "ABC Capital Management"]   # a typo
    assert labels(catalog, "clients", "zzz") == []


def test_type_ahead_lists_everything_in_order_before_anything_is_typed(catalog):
    deals = labels(catalog, "deals", "")
    assert deals == sorted(deals, key=str.lower) and len(deals) == 5
    assert len(catalog.type_ahead("clients", "", 3)) == 3


def test_partial_words_still_never_resolve_a_spoken_name(catalog):
    # what the voice assistant uses is unchanged: part of a word is not a match
    assert catalog.resolve("clients", "mich").status == "not_found"
    assert catalog.resolve("deals", "con").status == "not_found"
