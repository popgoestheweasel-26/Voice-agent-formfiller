"""Sending saved activities to the company CRM (app/integration/crm.py), against a stand-in CRM
on this computer: the exact JSON the CRM asked for, its headers, the id mapping, and what
happens when the CRM is down, refuses the login or rejects the data."""

from __future__ import annotations

import base64
import importlib
import json
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from app.integration import crm
from app.integration.crm import Held, IdMap, build_payload

# The example request the CRM's team provided, field for field (createdDt is local time).
CRM_EXAMPLE = {
    "IdActivity": 0, "IdFrep": "7729", "IdComprep": "", "Topic": "Test activity", "ActivityType": "Meeting In-Person",
    "Date": "2026-12-28T00:00:00", "ActivityTime": "16:59:00", "Note": "<div>okay</div>", "MeetingType": "In-Person",
    "Location": "", "IsPotential": True, "IdRms": [], "IdProducts": [3211], "IdCompanies": [],
    "uuqid": "00000000-0000-4000-8000-000000000001", "createdDt": None, "IdDeal": 109, "IdDealsManage": 109,
    "deal": "HDFC Bank – Equity Fundraising", "Deal": "HDFC Bank – Equity Fundraising",
    "Filename": "", "filePath": "", "FileBase64": "",
}
CREATED = "2026-12-28T11:29:00.400000+00:00"
ACTIVITY = {
    "id": "a1", "created_at": CREATED,
    "fund_client": {"id": "cli-001", "label": "ABC Capital", "sublabel": "Fund Client"},
    "corporate_access": False, "deal": {"id": "deal-hdfc", "label": "HDFC Bank – Equity Fundraising"},
    "date": "2026-12-28", "time": "16:59", "topic": "Test activity", "activity_format": "Meeting In-Person",
    "companies": [], "research": [{"id": "res-001", "label": "Banks Update"}], "cc_internal_team": False,
    "notes_html": "<div>okay</div>", "files": [],
}
IDS = {"clients": {"cli-001": {"IdFrep": "7729"}, "cli-008": {"IdComprep": "4411"}},
       "deals": {"deal-hdfc": 109, "deal-001": 101}, "companies": {"co-007": 501, "co-008": "502"},
       "research": {"res-001": 3211}}
UUQID = "00000000-0000-4000-8000-000000000001"


def local_created(iso: str) -> str:
    return datetime.fromisoformat(iso).astimezone().strftime("%Y-%m-%dT%H:%M:%S") + ".4"


def ids_file(tmp_path, data=IDS):  # noqa: ANN001, ANN201
    p = tmp_path / "crm_ids.json"
    p.write_text(json.dumps(data), encoding="utf-8")
    return IdMap(p)


def payload(tmp_path, activity=ACTIVITY, **kw):  # noqa: ANN001, ANN201
    ids = kw.pop("ids", None) or ids_file(tmp_path)
    opts = {"uuqid": UUQID, "is_potential": True, "files_dir": None, "send_files": True, **kw}
    return build_payload(activity, ids, **opts)


# ------------------------------------------------------------------------------- the JSON
def test_the_payload_is_exactly_the_crm_example(tmp_path):
    body, warning = payload(tmp_path)
    expected = {**CRM_EXAMPLE, "createdDt": local_created(CREATED)}
    assert body == expected and list(body) == list(expected) and warning is None


def test_formats_dates_and_the_meeting_type(tmp_path):
    for fmt, meeting in [("Meeting Online", "Online"), ("Call", ""), ("Email", ""), ("Model", ""), ("Bespoke", "")]:
        body, _ = payload(tmp_path, {**ACTIVITY, "activity_format": fmt, "time": "09:05"})
        assert (body["ActivityType"], body["MeetingType"], body["ActivityTime"]) == (fmt, meeting, "09:05:00")


def test_company_executives_deals_companies_and_products_use_their_crm_ids(tmp_path):
    a = {**ACTIVITY, "fund_client": {"id": "cli-008", "label": "Michael Brown", "sublabel": "CFO, XYZ Finance"},
         "deal": None, "companies": [{"id": "co-007", "label": "Apple Inc"}, {"id": "co-008", "label": "Microsoft Corp"}]}
    body, _ = payload(tmp_path, a)
    assert (body["IdFrep"], body["IdComprep"]) == ("", "4411")
    assert body["IdCompanies"] == [501, 502] and body["IdProducts"] == [3211]
    assert (body["IdDeal"], body["IdDealsManage"], body["deal"], body["Deal"]) == (0, 0, "", "")


def test_options_that_already_carry_crm_numbers_need_no_mapping(tmp_path):
    a = {**ACTIVITY, "fund_client": {"id": "7729", "label": "ABC Capital", "sublabel": "Fund Client"},
         "deal": {"id": "109", "label": "HDFC Bank – Equity Fundraising"}, "research": [{"id": "3211", "label": "R"}]}
    body, _ = payload(tmp_path, a, ids=ids_file(tmp_path, {}))
    assert (body["IdFrep"], body["IdDeal"], body["IdProducts"]) == ("7729", 109, [3211])
    exec_ = {**a, "fund_client": {"id": "4411", "label": "Michael Brown", "sublabel": "CFO, XYZ Finance"}}
    assert payload(tmp_path, exec_, ids=ids_file(tmp_path, {}))[0]["IdComprep"] == "4411"


@pytest.mark.parametrize("change, message", [
    ({"fund_client": {"id": "cli-099", "label": "Nobody"}}, "no CRM id for client 'Nobody' (cli-099)"),
    ({"fund_client": {"id": "free:acme", "label": "Acme"}}, "'Acme' was typed, not chosen from the list"),
    ({"deal": {"id": "deal-777", "label": "Unknown deal"}}, "no CRM id for deal 'Unknown deal'"),
    ({"companies": [{"id": "co-001", "label": "Contoso"}]}, "no CRM id for company 'Contoso' (co-001)"),
    ({"research": [{"id": "res-009", "label": "Rates"}]}, "no CRM id for research item 'Rates'"),
    ({"date": ""}, "no date given"),
    ({"time": ""}, "no time given"),
    ({"fund_client": None}, "no Fund Client"),
])
def test_nothing_is_guessed_a_missing_value_holds_the_activity(tmp_path, change, message):
    with pytest.raises(Held) as e:
        payload(tmp_path, {**ACTIVITY, **change})
    assert message in str(e.value)


def test_a_client_mapped_to_null_is_still_missing(tmp_path):
    with pytest.raises(Held):
        payload(tmp_path, ids=ids_file(tmp_path, {"clients": {"cli-001": {"IdFrep": None}}, "deals": {"deal-hdfc": 109},
                                                  "research": {"res-001": 3211}}))


def test_the_first_attachment_is_sent_and_the_others_are_named_in_a_warning(tmp_path):
    folder = tmp_path / "files"
    folder.mkdir()
    (folder / "agenda.pdf").write_bytes(b"%PDF-1.4 test")
    (folder / "notes.txt").write_bytes(b"x")
    a = {**ACTIVITY, "files": ["agenda.pdf", "notes.txt"]}
    body, warning = payload(tmp_path, a, files_dir=folder)
    assert body["Filename"] == "agenda.pdf" and base64.b64decode(body["FileBase64"]) == b"%PDF-1.4 test"
    assert "not notes.txt" in warning
    body, warning = payload(tmp_path, a, files_dir=folder, send_files=False)
    assert body["FileBase64"] == "" and "CRM_SEND_FILES" in warning


def test_only_https_addresses_are_accepted_except_on_this_computer():
    assert crm.config_problem("http://crm.example.com/services/activities")
    assert crm.config_problem("crm.example.com")
    assert crm.config_problem("https://crm.example.com/services/activities") is None
    assert crm.config_problem("http://127.0.0.1:9000/services/activities") is None


# ------------------------------------------------------------------------------- sending
class FakeCrm:
    """A stand-in CRM: plan[i] = (status, body) for the i-th request (then the last one)."""

    def __init__(self, plan):  # noqa: ANN001
        self.plan, self.requests = plan, []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                body = self.rfile.read(int(self.headers["Content-Length"]))
                outer.requests.append((self.path, dict(self.headers), json.loads(body)))
                status, answer = outer.plan[min(len(outer.requests) - 1, len(outer.plan) - 1)]
                data = json.dumps(answer).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *a):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/services/activities"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()


@pytest.fixture
def fast(monkeypatch):
    monkeypatch.setattr(crm, "BACKOFF_S", [0.2])
    monkeypatch.setattr(crm, "IDLE_CHECK_S", 0.1)
    monkeypatch.setattr(crm, "HELD_RECHECK_S", 0.3)


@pytest.fixture
def make_app(tmp_path, monkeypatch):
    clients = []

    def make(url: str, ids=IDS, **env):  # noqa: ANN001, ANN202
        (tmp_path / "crm_ids.json").write_text(json.dumps(ids), encoding="utf-8")
        base = {"DATABASE_PATH": str(tmp_path / "activity.db"), "UPLOAD_DIR": str(tmp_path / "uploads"),
                "MEETINGS_DATABASE_PATH": str(tmp_path / "m.db"), "MEETINGS_DIR": str(tmp_path / "m"),
                "WHISPER_PRELOAD": "false", "PIPER_PRELOAD": "false", "API_KEYS": "", "WEBHOOK_URL": "",
                "CRM_URL": url, "CRM_CLIENT_ACCESS_KEY": "client-access-key", "CRM_API_KEY": "x-api-key",
                "CRM_REG_ID": "reg-test-0001", "CRM_BEARER_TOKEN": "token-1", "CRM_UUQID": UUQID,
                "CRM_ID_MAP": str(tmp_path / "crm_ids.json"), "CRM_IS_POTENTIAL": "true", "CRM_SEND_FILES": "true",
                "CRM_CONFIG": str(tmp_path / "crm_config.json"), "CONFIG_PASSWORD": "",
                "CRM_CLIENTS_URL": "", "CRM_EXECS_URL": "", "CRM_CLIENTS_API_KEY": ""}
        base.update(env)
        for k, v in base.items():
            monkeypatch.setenv(k, v)
        from app import config
        config.get_settings.cache_clear()
        import app.main as main
        importlib.reload(main)
        c = TestClient(main.app)
        c.__enter__()
        clients.append(c)
        return c

    yield make
    for c in clients:
        c.__exit__(None, None, None)
    from app import config
    config.get_settings.cache_clear()


def save(c, **fields):  # noqa: ANN001, ANN201
    a = {"fund_client": {"id": "cli-001", "label": "ABC Capital"}, "date": "2026-12-28", "time": "16:59",
         "topic": "Test activity", "activity_format": "Meeting In-Person", "notes_html": "<div>okay</div>",
         "research": [{"id": "res-001", "label": "Equity Research - European Banks Update"}], **fields}
    r = c.post("/api/activities", data={"activity": json.dumps(a)})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def wait_status(c, aid, status, seconds=8.0):  # noqa: ANN001, ANN201
    end = time.time() + seconds
    while time.time() < end:
        row = next((x for x in c.get("/api/crm/status").json()["recent"] if x["activity_id"] == aid), None)
        if row and row["status"] == status:
            return row
        time.sleep(0.05)
    raise AssertionError(f"{aid} never became {status}: {c.get('/api/crm/status').json()}")


def test_off_unless_a_crm_address_is_set(make_app):
    c = make_app("")
    status = c.get("/api/crm/status").json()
    assert status["enabled"] is False and "no CRM address" in status["problem"]
    save(c)                                    # saving works as always
    assert c.get("/api/crm/status").json()["recent"] == []     # and nothing is queued


def test_an_http_address_elsewhere_is_refused_and_reported(make_app):
    c = make_app("http://crm.example.com/services/activities")
    status = c.get("/api/crm/status").json()
    assert status["enabled"] is False and "https" in status["problem"]


def test_a_saved_activity_reaches_the_crm_with_its_headers_and_body(make_app):
    fake = FakeCrm([(200, {"IdActivity": 9001, "success": True})])
    try:
        c = make_app(fake.url)
        aid = save(c, deal={"id": "deal-001", "label": "Contoso Ltd - Series C Placement"})
        row = wait_status(c, aid, "sent")
        assert "9001" in row["crm_response"] and row["attempts"] == 1
        path, headers, body = fake.requests[0]
        assert path == "/services/activities"
        assert headers["ClientAccessKey"] == "client-access-key" and headers["X-Api-Key"] == "x-api-key"
        assert headers["RegID"] == "reg-test-0001" and headers["UUQID"] == UUQID
        assert headers["Authorization"] == "Bearer token-1"
        assert headers["Accept"] == "application/json" and headers["Content-Type"] == "application/json"
        assert list(body) == list(CRM_EXAMPLE)
        assert (body["IdFrep"], body["IdDeal"], body["IdProducts"], body["ActivityType"]) == ("7729", 101, [3211], "Meeting In-Person")
        status = c.get("/api/crm/status").json()
        assert (status["sent"], status["pending"], status["held"], status["failed"]) == (1, 0, 0, 0)
    finally:
        fake.close()


def test_the_preview_shows_the_json_but_no_secret(make_app):
    fake = FakeCrm([(200, {})])
    try:
        c = make_app(fake.url)
        aid = save(c)
        p = c.get(f"/api/crm/preview/{aid}").json()
        assert p["body"]["IdFrep"] == "7729" and "ClientAccessKey" in p["headers"]
        text = json.dumps(p)
        assert "client-access-key" not in text and "token-1" not in text and "x-api-key" not in text
    finally:
        fake.close()


def test_a_crm_that_is_down_gets_the_activity_once_it_is_back(make_app, fast):
    fake = FakeCrm([(503, {"error": "maintenance"}), (500, {}), (200, {"IdActivity": 1})])
    try:
        c = make_app(fake.url)
        aid = save(c)
        wait_status(c, aid, "sent")
        assert len(fake.requests) == 3
    finally:
        fake.close()


def test_a_refused_login_holds_the_activity_until_it_is_retried(make_app, fast):
    fake = FakeCrm([(401, {"message": "token expired"})])
    try:
        c = make_app(fake.url)
        aid = save(c)
        row = wait_status(c, aid, "held")
        assert "CRM_BEARER_TOKEN" in row["last_error"]
        fake.plan = [(200, {"IdActivity": 2})]           # a new token was put in place
        assert c.post("/api/crm/retry").json()["requeued"] == 1
        wait_status(c, aid, "sent")
    finally:
        fake.close()


def test_a_missing_crm_id_holds_the_activity_and_adding_it_sends_it(make_app, tmp_path, fast):
    fake = FakeCrm([(200, {"IdActivity": 3})])
    try:
        c = make_app(fake.url)
        aid = save(c, companies=[{"id": "co-001", "label": "ABC Capital"}])
        row = wait_status(c, aid, "held")
        assert "no CRM id for company 'ABC Capital' (co-001)" in row["last_error"] and not fake.requests
        (tmp_path / "crm_ids.json").write_text(json.dumps({**IDS, "companies": {"co-001": 777}}), encoding="utf-8")
        c.post("/api/crm/retry")
        wait_status(c, aid, "sent")
        assert fake.requests[0][2]["IdCompanies"] == [777]
    finally:
        fake.close()


@pytest.mark.parametrize("answer", [(400, {"message": "IdFrep is invalid"}), (200, {"success": False, "message": "IdFrep is invalid"})])
def test_rejected_data_is_marked_failed_with_the_crms_reason(make_app, answer):
    fake = FakeCrm([answer])
    try:
        c = make_app(fake.url)
        aid = save(c)
        row = wait_status(c, aid, "failed")
        assert "IdFrep is invalid" in row["last_error"] and len(fake.requests) == 1
    finally:
        fake.close()


def test_saving_never_waits_for_the_crm(make_app):
    fake = FakeCrm([(200, {})])
    try:
        c = make_app(fake.url, ids={})                   # nothing mapped: held, but the save still works
        start = time.time()
        aid = save(c)
        assert time.time() - start < 2
        assert c.get("/api/activities").json()[0]["id"] == aid
        wait_status(c, aid, "held")
    finally:
        fake.close()


# ------------------------------------------------------------------------------- Configuration tab
def jwt(exp: float) -> str:
    def part(d):  # noqa: ANN001, ANN202
        return base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")
    return f"{part({'alg': 'HS256'})}.{part({'exp': exp})}.signature-signature"


def test_connection_values_set_on_the_screen_replace_env_without_a_restart(make_app, tmp_path, fast):
    first, second = FakeCrm([(200, {"IdActivity": 1})]), FakeCrm([(200, {"IdActivity": 2})])
    try:
        c = make_app(first.url)
        aid = save(c)
        wait_status(c, aid, "sent")
        token = jwt(time.time() + 3600)
        r = c.put("/api/crm/config/connection", json={
            "url": second.url, "bearer_token": f"Bearer {token}", "api_key": "screen-api-key-0001",
            "reg_id": "reg-screen", "is_potential": False})
        assert r.status_code == 200, r.text
        view = r.json()
        assert view["url"] == second.url and view["reg_id"] == "reg-screen" and view["is_potential"] is False
        assert view["source"]["url"] == "screen" and view["source"]["client_access_key"] == "env"
        assert view["token"]["expired"] is False and view["active"] is True
        text = json.dumps(c.get("/api/crm/config").json())
        assert token not in text and "screen-api-key-0001" not in text and "client-access-key" not in text
        assert view["secrets"]["api_key"] == {"set": True, "ends": "0001"}

        aid2 = save(c)
        wait_status(c, aid2, "sent")
        assert len(first.requests) == 1 and len(second.requests) == 1
        _, headers, body = second.requests[0]
        assert headers["Authorization"] == f"Bearer {token}"      # "Bearer " typed in front is not doubled
        assert headers["X-Api-Key"] == "screen-api-key-0001" and headers["RegID"] == "reg-screen"
        assert headers["ClientAccessKey"] == "client-access-key"    # not changed here: still from .env
        assert body["IsPotential"] is False
        saved = json.loads((tmp_path / "crm_config.json").read_text(encoding="utf-8"))
        assert "client_access_key" not in saved                     # only what was changed is saved

        # Forgetting the screen's values brings back .env.
        view = c.delete("/api/crm/config/connection").json()
        assert view["url"] == first.url and view["source"]["url"] == "env"
        assert not (tmp_path / "crm_config.json").exists()
    finally:
        first.close()
        second.close()


def test_a_secret_left_out_is_kept_and_an_empty_one_clears_it(make_app):
    c = make_app("https://crm.example.com/services/activities")
    view = c.put("/api/crm/config/connection", json={"reg_id": "reg-2"}).json()
    assert view["secrets"]["bearer_token"]["set"] is True          # kept (from .env)
    view = c.put("/api/crm/config/connection", json={"bearer_token": ""}).json()
    assert view["secrets"]["bearer_token"] == {"set": False, "ends": None} and view["token"] is None


@pytest.mark.parametrize("change, message", [
    ({"url": "http://crm.example.com/x"}, "https"),
    ({"url": "crm.example.com"}, "full address"),
    ({"bearer_token": "two words"}, "header"),
    ({"api_key": "line\nbreak"}, "header"),
])
def test_values_that_cannot_work_are_refused(make_app, change, message):
    c = make_app("https://crm.example.com/services/activities")
    r = c.put("/api/crm/config/connection", json=change)
    assert r.status_code == 422 and message in r.text


def test_turning_sending_off_on_the_screen_stops_queueing(make_app):
    fake = FakeCrm([(200, {})])
    try:
        c = make_app(fake.url)
        c.put("/api/crm/config/connection", json={"enabled": False})
        save(c)
        time.sleep(0.3)
        assert c.get("/api/crm/status").json()["recent"] == [] and not fake.requests
        assert c.put("/api/crm/config/connection", json={"enabled": True}).json()["active"] is True
    finally:
        fake.close()


def test_an_expired_token_is_shown_as_expired(make_app):
    c = make_app("https://crm.example.com/services/activities", CRM_BEARER_TOKEN=jwt(time.time() - 60))
    assert c.get("/api/crm/config").json()["connection"]["token"]["expired"] is True


def test_the_password_protects_every_configuration_call(make_app):
    c = make_app("https://crm.example.com/services/activities", CONFIG_PASSWORD="open-sesame-123")
    assert c.get("/api/crm/config/access").json() == {"password_required": True}
    assert c.get("/api/crm/config").status_code == 401
    assert c.put("/api/crm/config/connection", json={"reg_id": "x"}).status_code == 401
    assert c.get("/api/crm/config", headers={"X-Config-Password": "wrong"}).status_code == 401
    assert c.post("/api/crm/config/records", json={"kind": "deals", "label": "D", "crm_id": "5"}).status_code == 401
    ok = c.get("/api/crm/config", headers={"X-Config-Password": "open-sesame-123"})
    assert ok.status_code == 200 and ok.json()["password_required"] is True


def test_another_website_cannot_change_the_settings(make_app):
    c = make_app("https://crm.example.com/services/activities")
    r = c.put("/api/crm/config/connection", json={"reg_id": "x"}, headers={"Origin": "https://evil.example"})
    assert r.status_code == 403


def records(c, kind):  # noqa: ANN001, ANN201
    return {r["id"]: r for r in c.get("/api/crm/config").json()["records"]["kinds"][kind]}


def test_a_crm_record_added_on_the_screen_can_be_picked_and_is_sent_with_its_number(make_app, tmp_path, fast):
    fake = FakeCrm([(200, {"IdActivity": 7})])
    try:
        c = make_app(fake.url, ids={})
        r = c.post("/api/crm/config/records", json={"kind": "clients", "label": "HDFC Fund Desk",
                                                    "crm_id": "7729", "client_type": "fund"})
        assert r.status_code == 200, r.text
        assert r.json()["id"] == "crm-cli-7729"
        c.post("/api/crm/config/records", json={"kind": "deals", "label": "HDFC Bank – Equity Fundraising",
                                                "sublabel": "Open", "crm_id": "109"})
        c.post("/api/crm/config/records", json={"kind": "research", "label": "Banks Q4", "crm_id": "3211"})
        # In the form's lists straight away (no restart).
        assert [o["id"] for o in c.get("/api/options/clients?q=hdfc").json()] == ["crm-cli-7729"]
        assert c.get("/api/options/deals?q=hdfc").json()[0]["label"] == "HDFC Bank – Equity Fundraising"
        aid = save(c, fund_client={"id": "crm-cli-7729", "label": "HDFC Fund Desk", "sublabel": "Fund Client"},
                   deal={"id": "crm-deal-109", "label": "HDFC Bank – Equity Fundraising"},
                   research=[{"id": "crm-res-3211", "label": "Banks Q4"}])
        wait_status(c, aid, "sent")
        body = fake.requests[0][2]
        assert (body["IdFrep"], body["IdComprep"], body["IdDeal"], body["IdProducts"]) == ("7729", "", 109, [3211])
        assert body["Deal"] == "HDFC Bank – Equity Fundraising"
        saved = json.loads((tmp_path / "crm_ids.json").read_text(encoding="utf-8"))
        assert saved["clients"]["crm-cli-7729"] == {"IdFrep": "7729"} and saved["deals"]["crm-deal-109"] == 109
        # The same CRM record twice is refused.
        again = c.post("/api/crm/config/records", json={"kind": "deals", "label": "x", "crm_id": "109"})
        assert again.status_code == 409
    finally:
        fake.close()


def test_giving_a_list_option_its_crm_id_sends_the_held_activity(make_app, fast):
    fake = FakeCrm([(200, {"IdActivity": 8})])
    try:
        c = make_app(fake.url, ids={**IDS, "clients": {}})
        aid = save(c)
        assert "Configuration tab" in wait_status(c, aid, "held")["last_error"]
        r = c.put("/api/crm/config/records/cli-001", json={"crm_id": "1234", "client_type": "exec"})
        assert r.status_code == 200, r.text
        wait_status(c, aid, "sent")                                   # without pressing retry
        body = fake.requests[0][2]
        assert (body["IdFrep"], body["IdComprep"]) == ("", "1234")
        assert records(c, "clients")["cli-001"]["crm_id"] == "1234"
        # Clearing it again: the option stays in the list, without a CRM id.
        c.put("/api/crm/config/records/cli-001", json={"crm_id": None})
        assert records(c, "clients")["cli-001"]["crm_id"] is None
    finally:
        fake.close()


def test_only_records_added_on_the_screen_can_be_renamed_or_removed(make_app):
    c = make_app("https://crm.example.com/services/activities", ids={})
    assert c.put("/api/crm/config/records/cli-001", json={"label": "Renamed"}).status_code == 409
    assert c.delete("/api/crm/config/records/cli-001").status_code == 409
    c.post("/api/crm/config/records", json={"kind": "research", "label": "CRM research 3211", "crm_id": "3211"})
    r = c.put("/api/crm/config/records/crm-res-3211", json={"label": "Banks Q4 Outlook", "sublabel": "Research"})
    assert r.status_code == 200, r.text
    row = records(c, "research")["crm-res-3211"]
    assert (row["label"], row["sublabel"], row["crm_id"], row["added"]) == ("Banks Q4 Outlook", "Research", "3211", True)
    assert c.put("/api/crm/config/records/crm-res-3211", json={"crm_id": None}).status_code == 422
    assert c.delete("/api/crm/config/records/crm-res-3211").status_code == 200
    assert "crm-res-3211" not in records(c, "research")
    assert all(o["id"] != "crm-res-3211" for o in c.get("/api/options/research?q=banks q4").json())


@pytest.mark.parametrize("bad", [
    {"kind": "clients", "label": "No type", "crm_id": "1"},
    {"kind": "deals", "label": "Letters", "crm_id": "12a"},
    {"kind": "deals", "label": "   ", "crm_id": "1"},
    {"kind": "users", "label": "x", "crm_id": "1"},
])
def test_a_record_needs_a_name_a_number_and_for_a_client_its_type(make_app, bad):
    c = make_app("https://crm.example.com/services/activities")
    assert c.post("/api/crm/config/records", json=bad).status_code == 422


def test_a_broken_settings_file_stops_sending_instead_of_using_half_of_it(make_app, tmp_path):
    (tmp_path / "crm_config.json").write_text("{not json", encoding="utf-8")
    c = make_app("https://crm.example.com/services/activities")
    view = c.get("/api/crm/config").json()["connection"]
    assert view["active"] is False and "cannot be read" in view["problem"]
    assert c.put("/api/crm/config/connection", json={"enabled": True}).json()["active"] is True


# ------------------------------------------------------------------------------- the CRM's client list
class FakeClientList:
    """A stand-in for the CRM's client API: answers every GET/POST with (status, body)."""

    def __init__(self, status=200, body=None):  # noqa: ANN001
        self.status, self.body, self.requests = status, body, []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def answer(self):
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n) if n else b""
                outer.requests.append((self.command, self.path, dict(self.headers), raw))
                status, body = outer.body(self.path, raw) if callable(outer.body) else (outer.status, outer.body)
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = answer  # noqa: N815
            do_POST = answer  # noqa: N815

            def log_message(self, *a):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/services/fundclients"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()


FUND_CLIENTS = {"success": True, "data": [
    {"IdFrep": 7729, "Name": "HDFC Fund Desk", "CompanyName": "HDFC AMC"},
    {"IdFrep": 7730, "Name": "Kotak Equity Desk", "CompanyName": "Kotak AMC"},
    {"IdFrep": "abc", "Name": "No number"},
    {"IdFrep": 7731, "Name": ""},
]}


@pytest.fixture
def client_list():
    lists = []

    def make(status=200, body=FUND_CLIENTS):  # noqa: ANN001, ANN202
        f = FakeClientList(status, body)
        lists.append(f)
        return f
    yield make
    for f in lists:
        f.close()


def fund_list(url, **kw):  # noqa: ANN001, ANN003, ANN201
    return {"name": "Fund clients", "url": url, "client_type": "fund", **kw}


def exec_list(url, **kw):  # noqa: ANN001, ANN003, ANN201
    return {"name": "Company execs", "url": url, "client_type": "exec", **kw}


EXECS = {"data": [
    {"IdComprep": 1234, "Name": "Sarah Chen", "Designation": "CEO, Contoso Ltd"},
    {"IdComprep": 1235, "Name": "Rahul Sharma", "Designation": "Director, ABC Technologies"},
]}


def test_the_test_shows_what_each_address_would_bring_and_changes_nothing(make_app, client_list):
    funds, execs = client_list(), client_list(body=EXECS)
    c = make_app("https://crm.example.com/services/activities")
    r = c.post("/api/crm/config/clients-source/test", json={
        "api_key": "fund-clients-key-0001", "lists": [fund_list(funds.url), exec_list(execs.url)]})
    assert r.status_code == 200, r.text
    t = r.json()
    assert t["ok"] is True and t["merged"] == 4
    f, e = t["lists"]
    assert (f["found"], f["usable"], f["skipped"]) == (4, 2, {"no number": 1, "no name": 1})
    assert f["detected"] == {"list_path": "data", "id_field": "IdFrep", "name_field": "Name", "description_field": "CompanyName"}
    assert f["sample"][0] == {"crm_id": "7729", "label": "HDFC Fund Desk", "sublabel": "Fund Client · HDFC AMC"}
    assert e["detected"]["id_field"] == "IdComprep" and e["sample"][0]["sublabel"] == "CEO, Contoso Ltd"
    for fake in (funds, execs):                                   # the same key and headers for both
        method, _, headers, _ = fake.requests[0]
        assert method == "GET" and headers["X-Api-Key"] == "fund-clients-key-0001"
        assert headers["ClientAccessKey"] == "client-access-key" and headers["Authorization"] == "Bearer token-1"
    view = c.get("/api/crm/config").json()["clients_source"]
    assert view["lists"] == [] and view["imported"]["total"] == 0 and view["secret"]["set"] is False


def test_fund_clients_and_company_execs_are_merged_into_one_list_and_sent_with_their_numbers(make_app, client_list, fast):
    funds, execs = client_list(), client_list(body=EXECS)
    crm_server = FakeCrm([(200, {"IdActivity": 11})])
    try:
        c = make_app(crm_server.url, ids={})
        r = c.put("/api/crm/config/clients-source", json={
            "enabled": True, "api_key": "fund-clients-key-0001", "lists": [fund_list(funds.url), exec_list(execs.url)]})
        assert r.status_code == 200, r.text
        view = r.json()
        assert "fund-clients-key-0001" not in r.text and view["secret"] == {"set": True, "ends": "0001"}
        assert [x["name"] for x in view["lists"]] == ["Fund clients", "Company execs"] and all(x["id"] for x in view["lists"])
        r = c.post("/api/crm/config/clients-source/load")
        assert r.status_code == 200, r.text
        result = r.json()["result"]
        assert (result["added"], result["removed"], result["total"]) == (4, 0, 4)
        assert [x["ok"] for x in result["lists"]] == [True, True]
        assert r.json()["clients_source"]["imported"] == {"total": 4, "fund": 2, "exec": 2}
        options = c.get("/api/options/clients?limit=50").json()
        assert [o["label"] for o in options] == ["HDFC Fund Desk", "Kotak Equity Desk", "Rahul Sharma", "Sarah Chen"]
        by_name = {o["label"]: o for o in options}
        assert by_name["Sarah Chen"]["id"] == "crm-comprep-1234" and by_name["HDFC Fund Desk"]["sublabel"] == "Fund Client · HDFC AMC"
        aid = save(c, fund_client=by_name["Sarah Chen"], research=[])
        aid2 = save(c, fund_client=by_name["HDFC Fund Desk"], research=[])
        wait_status(c, aid, "sent")
        wait_status(c, aid2, "sent")
        sent = sorted((b["IdFrep"], b["IdComprep"]) for _, _, b in crm_server.requests)
        assert sent == [("", "1234"), ("7729", "")]                 # no mapping needed for either
        records = c.get("/api/crm/config").json()["records"]
        assert records["imported_clients"] == 4
        assert not any(x["id"].startswith(("crm-frep-", "crm-comprep-")) for x in records["kinds"]["clients"])
        assert c.delete("/api/crm/config/records/crm-comprep-1234").status_code == 409
        c.put("/api/crm/config/clients-source", json={"enabled": False})
        assert "ABC Capital" in [o["label"] for o in c.get("/api/options/clients?limit=50").json()]
    finally:
        crm_server.close()


def test_an_address_that_fails_keeps_its_clients_while_the_others_update(make_app, client_list):
    funds, execs = client_list(), client_list(body=EXECS)
    c = make_app("https://crm.example.com/services/activities")
    c.put("/api/crm/config/clients-source", json={"enabled": True, "lists": [fund_list(funds.url), exec_list(execs.url)]})
    c.post("/api/crm/config/clients-source/load")
    execs.status, execs.body = 500, {"error": "down"}
    funds.body = {"data": [{"IdFrep": 7729, "Name": "HDFC Fund Desk (Mumbai)"}, {"IdFrep": 8000, "Name": "Axis Desk"}]}
    r = c.post("/api/crm/config/clients-source/load")
    assert r.status_code == 200, r.text
    result = r.json()["result"]
    assert (result["added"], result["updated"], result["removed"], result["total"]) == (1, 1, 1, 4)
    assert result["lists"][1] == {"id": result["lists"][1]["id"], "name": "Company execs", "ok": False,
                                  "error": 'HTTP 500: {"error": "down"}', "kept": 2}
    labels = [o["label"] for o in c.get("/api/options/clients?limit=50").json()]
    assert labels == ["Axis Desk", "HDFC Fund Desk (Mumbai)", "Rahul Sharma", "Sarah Chen"]
    state = c.get("/api/crm/config").json()["clients_source"]["state"]
    assert "Company execs: HTTP 500" in state["last_error"] and "kept" in state["last_error"]
    assert "ids" not in json.dumps(state["lists"])                 # not sent to the screen
    # The exec address fails again: its clients are still kept. Then every address fails: nothing changes.
    assert c.post("/api/crm/config/clients-source/load").status_code == 200
    for status, body in ((401, {"message": "bad key"}), (200, {"data": []}), (200, b"<html>")):
        funds.status, funds.body = status, body
        r = c.post("/api/crm/config/clients-source/load")
        assert r.status_code == 409 and "no list could be loaded" in r.text, (status, r.text)
        assert [o["label"] for o in c.get("/api/options/clients?limit=50").json()] == labels
    # An address that is taken away takes its clients with it.
    funds.status, funds.body = 200, FUND_CLIENTS
    c.put("/api/crm/config/clients-source", json={"lists": [fund_list(funds.url)]})
    c.post("/api/crm/config/clients-source/load")
    assert [o["label"] for o in c.get("/api/options/clients?limit=50").json()] == ["HDFC Fund Desk", "Kotak Equity Desk"]


def test_more_addresses_of_one_kind_are_merged_and_a_client_in_two_is_listed_once(make_app, client_list):
    first = client_list()
    second = client_list(body={"data": [{"IdFrep": 7729, "Name": "HDFC Fund Desk"}, {"IdFrep": 9100, "Name": "SBI Desk"}]})
    c = make_app("https://crm.example.com/services/activities")
    c.put("/api/crm/config/clients-source", json={"enabled": True, "lists": [
        fund_list(first.url, name="Mumbai desk"), fund_list(second.url, name="Delhi desk")]})
    result = c.post("/api/crm/config/clients-source/load").json()["result"]
    assert result["total"] == 3 and result["lists"][1]["skipped"] == {"in another list": 1}
    assert [o["label"] for o in c.get("/api/options/clients?limit=50").json()] == ["HDFC Fund Desk", "Kotak Equity Desk", "SBI Desk"]


def test_another_answer_shape_bearer_key_and_post(make_app, client_list, fast):
    body = {"result": {"items": [{"contact": {"ClientNo": 41}, "FirstName": "Asha", "LastName": "Rao"}]}}
    fake, crm_server = client_list(body=body), FakeCrm([(200, {})])
    try:
        c = make_app(crm_server.url, ids={})
        r = c.put("/api/crm/config/clients-source", json={
            "enabled": True, "api_key": "Bearer fund-clients-key-0002", "key_header": "Authorization", "use_crm_headers": False,
            "lists": [exec_list(fake.url, method="POST", body='{"pageSize": 5000}', id_field="contact.ClientNo")]})
        assert r.status_code == 200, r.text
        r = c.post("/api/crm/config/clients-source/load")
        assert r.status_code == 200, r.text
        method, _, headers, sent = fake.requests[0]
        assert method == "POST" and json.loads(sent) == {"pageSize": 5000}
        assert headers["Authorization"] == "Bearer fund-clients-key-0002" and "ClientAccessKey" not in headers
        option = c.get("/api/options/clients?q=asha").json()[0]
        assert (option["id"], option["label"], option["sublabel"]) == ("crm-comprep-41", "Asha Rao", "Company Exec")
        aid = save(c, fund_client=option, research=[])
        wait_status(c, aid, "sent")
        assert (crm_server.requests[0][2]["IdFrep"], crm_server.requests[0][2]["IdComprep"]) == ("", "41")
    finally:
        crm_server.close()


# The shape of the CRM's own /services/fundreps answer: one entry per person at a fund. FrepName
# is in every entry but empty; the person's name is in First/Middle/LastName.
FUND_REPS = {"success": True, "data": [
    {"IdFrep": 501, "FirstName": "Asha", "MiddleName": None, "LastName": "Rao", "FrepName": None,
     "FundName": "HDFC AMC", "Designation": "Fund Manager"},
    {"IdFrep": 502, "FirstName": "Vikram", "MiddleName": "K", "LastName": "Mehta", "FrepName": None,
     "FundName": "HDFC AMC", "Designation": "Analyst"},
    {"IdFrep": 503, "FirstName": "Asha", "MiddleName": "", "LastName": "Rao", "FrepName": None,
     "FundName": "Kotak AMC", "Designation": None},
    {"IdFrep": 504, "FirstName": "", "MiddleName": None, "LastName": None, "FrepName": None,
     "FundName": "SBI Pension Desk", "Designation": None},
]}


def test_fund_reps_are_named_after_the_person_and_described_by_fund_and_role():
    from app.integration.crm_clients import parse_clients, sublabel
    out = parse_clients(FUND_REPS, {"client_type": "fund"})
    assert out["detected"]["name_field"] == "FirstName+MiddleName+LastName|FundName"
    assert out["detected"]["description_field"] == "FundName+Designation"
    assert out["rows"] == [("501", "Asha Rao", "HDFC AMC, Fund Manager"), ("502", "Vikram K Mehta", "HDFC AMC, Analyst"),
                           ("503", "Asha Rao", "Kotak AMC"), ("504", "SBI Pension Desk", "")]
    assert sublabel("fund", "HDFC AMC, Fund Manager") == "Fund Client · HDFC AMC, Fund Manager"


def test_a_name_field_given_on_the_tab_still_wins_over_the_person_name():
    from app.integration.crm_clients import parse_clients
    out = parse_clients(FUND_REPS, {"client_type": "fund", "name_field": "FundName", "description_field": "Designation"})
    assert [r[1] for r in out["rows"]] == ["HDFC AMC", "HDFC AMC", "Kotak AMC", "SBI Pension Desk"]


async def test_the_voice_assistant_tells_people_at_one_fund_apart():
    from datetime import date

    from app.assistant.engine import Engine
    from app.catalog import Catalog, CatalogOption
    from app.integration.crm_clients import option_id, parse_clients, sublabel
    from tests.conftest import FakeBrowser, FakeLLM, blank
    rows = parse_clients(FUND_REPS, {"client_type": "fund"})["rows"]
    catalog = Catalog(CatalogOption(option_id("fund", i), "clients", n, sublabel("fund", d)) for i, n, d in rows)
    browser = FakeBrowser()
    eng = Engine(catalog, browser, FakeLLM(blank(fund_client={"name": "Vikram Mehta", "qualifier": None},
                                                 activity_format="Call")), lambda: date(2026, 12, 24))
    await eng.handle("I had a call with Vikram Mehta.")
    assert browser.state.fund_client.id == "crm-frep-502"
    browser = FakeBrowser()
    eng = Engine(catalog, browser, FakeLLM(blank(fund_client={"name": "Asha Rao", "qualifier": "Kotak"},
                                                 activity_format="Call")), lambda: date(2026, 12, 24))
    await eng.handle("I had a call with Asha Rao from Kotak.")
    assert browser.state.fund_client.id == "crm-frep-503"     # two Asha Raos: the fund tells them apart


def test_a_client_added_by_hand_and_then_in_a_crm_list_is_not_listed_twice(make_app, client_list):
    funds, execs = client_list(), client_list(body=EXECS)
    c = make_app("https://crm.example.com/services/activities", ids={})
    c.post("/api/crm/config/records", json={"kind": "clients", "label": "HDFC desk (typed)", "crm_id": "7729", "client_type": "fund"})
    c.post("/api/crm/config/records", json={"kind": "clients", "label": "S. Chen (typed)", "crm_id": "1234", "client_type": "exec"})
    c.put("/api/crm/config/clients-source", json={"enabled": True, "lists": [fund_list(funds.url), exec_list(execs.url)]})
    result = c.post("/api/crm/config/clients-source/load").json()["result"]
    assert result["duplicates_removed"] == 2
    assert [o["id"] for o in c.get("/api/options/clients?q=hdfc").json()] == ["crm-frep-7729"]
    assert [o["id"] for o in c.get("/api/options/clients?q=chen").json()] == ["crm-comprep-1234"]


@pytest.mark.parametrize("change, message", [
    ({"lists": [{"url": "http://lists.example.com/x"}]}, "https"),
    ({"lists": [{"url": ""}]}, "give its address"),
    ({"lists": [{"url": "https://a.example/x", "method": "POST", "body": "{not json"}]}, "not JSON"),
    ({"lists": [{"id": "a", "url": "https://a.example/x"}, {"id": "a", "url": "https://b.example/x"}]}, "twice"),
    ({"lists": [{"url": f"https://a.example/{n}"} for n in range(11)]}, "lists"),
    ({"key_header": "X Api Key"}, "header name"),
    ({"api_key": "two words"}, "header cannot carry"),
    ({"enabled": True}, "address"),
    ({"refresh_hours": 500}, "refresh_hours"),
])
def test_client_list_settings_that_cannot_work_are_refused(make_app, change, message):
    c = make_app("https://crm.example.com/services/activities")
    r = c.put("/api/crm/config/clients-source", json=change)
    assert r.status_code == 422 and message in r.text, r.text


def test_the_client_lists_need_the_configuration_password(make_app):
    c = make_app("https://crm.example.com/services/activities", CONFIG_PASSWORD="open-sesame-123")
    assert c.put("/api/crm/config/clients-source", json={"refresh_hours": 1}).status_code == 401
    assert c.post("/api/crm/config/clients-source/test", json={}).status_code == 401
    assert c.post("/api/crm/config/clients-source/load").status_code == 401


def test_the_lists_are_refreshed_on_their_own(make_app, client_list, monkeypatch):
    from app.integration import crm_clients
    monkeypatch.setattr(crm_clients, "CHECK_S", 0.1)
    funds, execs = client_list(), client_list(body=EXECS)
    c = make_app("https://crm.example.com/services/activities")
    c.put("/api/crm/config/clients-source", json={"enabled": True, "refresh_hours": 1,
                                                  "lists": [fund_list(funds.url), exec_list(execs.url)]})
    end = time.time() + 8
    while time.time() < end and c.get("/api/crm/config").json()["clients_source"]["imported"]["total"] != 4:
        time.sleep(0.1)
    assert c.get("/api/crm/config").json()["clients_source"]["state"]["trigger"] == "automatic"
    assert (len(funds.requests), len(execs.requests)) == (1, 1)    # and not again within the hour


def test_both_addresses_and_the_key_can_come_from_env(make_app, client_list):
    funds, execs = client_list(), client_list(body=EXECS)
    c = make_app("https://crm.example.com/services/activities", CRM_CLIENTS_URL=funds.url, CRM_EXECS_URL=execs.url,
                 CRM_CLIENTS_API_KEY="env-clients-key-0003")
    view = c.get("/api/crm/config").json()["clients_source"]
    assert [(x["url"], x["client_type"]) for x in view["lists"]] == [(funds.url, "fund"), (execs.url, "exec")]
    assert view["source"]["api_key"] == "env" and view["source"]["lists"] == "env" and view["enabled"] is True
    assert c.post("/api/crm/config/clients-source/load").json()["result"]["total"] == 4
    assert funds.requests[0][2]["X-Api-Key"] == execs.requests[0][2]["X-Api-Key"] == "env-clients-key-0003"


def test_settings_saved_with_one_address_before_still_work(make_app, client_list, tmp_path):
    funds = client_list()
    (tmp_path / "crm_clients.json").write_text(json.dumps({"source": {
        "enabled": True, "url": funds.url, "api_key": "old-format-key-0004", "client_type": "fund"}}), encoding="utf-8")
    c = make_app("https://crm.example.com/services/activities")
    view = c.get("/api/crm/config").json()["clients_source"]
    assert [(x["id"], x["url"]) for x in view["lists"]] == [("list-1", funds.url)] and view["secret"]["ends"] == "0004"
    assert c.post("/api/crm/config/clients-source/load").json()["result"]["total"] == 2


# ------------------------------------------------------------------------------- lists in pages
EXEC_PEOPLE = [{"IdComprep": 1000 + n, "Name": f"Exec {n:02d}", "Designation": f"Director {n}"} for n in range(1, 24)]


def paged(entries, by="page", total_key=None, fail_page=None):  # noqa: ANN001, ANN201
    """A CRM answering ?pageIndex=&pageSize=&offset= the way `by` says: "page" (pageIndex counts
    pages, offset ignored), "rows" (offset = first row, 1-based; pageIndex ignored), "none" (no pages)."""
    from urllib.parse import parse_qs, urlsplit

    def answer(path, raw):  # noqa: ANN001, ANN202
        q = {k.lower(): int(v[0]) for k, v in parse_qs(urlsplit(path).query).items()}
        if raw:
            q.update({k.lower(): v for k, v in json.loads(raw).items()})
        size = q.get("pagesize", 10)
        if by == "page":
            page = q.get("pageindex", 1)
            start = (page - 1) * size
        elif by == "rows":
            start = q.get("offset", 1) - 1
            page = start // size + 1
        else:
            start, page, size = 0, 1, 5
        if fail_page and page == fail_page:
            return 500, {"message": "page failed"}
        body = {"success": True, "data": entries[start:start + size]}
        if total_key:
            body[total_key] = len(entries)
        return 200, body
    return answer


def page_numbers(fake, key="pageIndex"):  # noqa: ANN001, ANN201
    from urllib.parse import parse_qs, urlsplit
    return [int(parse_qs(urlsplit(r[1]).query)[key][0]) for r in fake.requests]


@pytest.mark.parametrize("by", ["page", "rows"])
def test_a_list_in_pages_is_read_to_the_end(make_app, client_list, by):
    fake = client_list(body=paged(EXEC_PEOPLE, by=by))
    c = make_app("https://crm.example.com/services/activities")
    url = fake.url.replace("fundclients", "companyreps") + "?pageIndex=1&pageSize=10&offset=1"
    t = c.post("/api/crm/config/clients-source/test", json={"lists": [exec_list(url)]}).json()["lists"][0]
    assert (t["ok"], t["found"], t["usable"], t["pages"], t["note"]) == (True, 23, 23, 3, None), t
    c.put("/api/crm/config/clients-source", json={"enabled": True, "lists": [exec_list(url)]})
    fake.requests.clear()
    result = c.post("/api/crm/config/clients-source/load").json()["result"]
    assert (result["total"], result["lists"][0]["pages"]) == (23, 3)
    if by == "page":
        assert page_numbers(fake) == [1, 2, 3]                       # the short third page is the last
    else:
        assert page_numbers(fake, "offset") == [1, 1, 11, 21]       # pageIndex alone gave page 1 again
    labels = [o["label"] for o in c.get("/api/options/clients?q=exec&limit=50").json()]
    assert len(labels) == 23 and labels[0] == "Exec 01" and labels[-1] == "Exec 23"


def test_a_list_that_says_its_total_is_not_asked_for_more(make_app, client_list):
    fake = client_list(body=paged(EXEC_PEOPLE[:20], total_key="totalCount"))
    c = make_app("https://crm.example.com/services/activities")
    c.put("/api/crm/config/clients-source", json={"enabled": True, "lists": [exec_list(fake.url + "?pageIndex=1&pageSize=10")]})
    assert c.post("/api/crm/config/clients-source/load").json()["result"]["total"] == 20
    assert page_numbers(fake) == [1, 2]


def test_an_address_that_ignores_the_page_is_read_once(make_app, client_list):
    fake = client_list(body=paged(EXEC_PEOPLE, by="none"))
    c = make_app("https://crm.example.com/services/activities")
    t = c.post("/api/crm/config/clients-source/test",
               json={"lists": [exec_list(fake.url + "?pageIndex=1&pageSize=10&offset=1")]}).json()["lists"][0]
    assert (t["usable"], t["pages"]) == (5, 1) and "one page" in t["note"]


def test_a_list_that_repeats_its_first_page_while_saying_there_are_more_is_refused(make_app, client_list):
    fake = client_list(body=paged(EXEC_PEOPLE, by="none", total_key="total"))
    c = make_app("https://crm.example.com/services/activities")
    t = c.post("/api/crm/config/clients-source/test", json={"lists": [exec_list(fake.url + "?pageIndex=1&pageSize=5")]}).json()
    assert t["lists"][0]["ok"] is False and "reports 23 clients but gave the same 5" in t["lists"][0]["error"]


def test_a_page_that_fails_keeps_the_clients_loaded_before(make_app, client_list):
    pages = {"fail": None}
    fake = client_list(body=lambda path, raw: paged(EXEC_PEOPLE, fail_page=pages["fail"])(path, raw))
    c = make_app("https://crm.example.com/services/activities")
    c.put("/api/crm/config/clients-source", json={"enabled": True, "lists": [exec_list(fake.url + "?pageIndex=1&pageSize=10")]})
    assert c.post("/api/crm/config/clients-source/load").json()["result"]["total"] == 23
    pages["fail"] = 3
    r = c.post("/api/crm/config/clients-source/load")
    assert r.status_code == 409 and "page 3 could not be read" in r.text
    assert len(c.get("/api/options/clients?q=exec&limit=50").json()) == 23     # nothing half-loaded


def test_pages_asked_in_a_post_body(make_app, client_list):
    fake = client_list(body=paged(EXEC_PEOPLE[:7]))
    c = make_app("https://crm.example.com/services/activities")
    c.put("/api/crm/config/clients-source", json={"enabled": True, "lists": [
        exec_list(fake.url, method="POST", body='{"pageIndex": 1, "pageSize": 3}')]})
    assert c.post("/api/crm/config/clients-source/load").json()["result"]["total"] == 7
    assert [json.loads(r[3])["pageIndex"] for r in fake.requests] == [1, 2, 3]


def test_the_demo_clients_stay_until_the_crm_clients_are_in(make_app, client_list):
    fake = client_list(status=401, body={"success": False, "error": "Login again!"})
    c = make_app("https://crm.example.com/services/activities")
    c.put("/api/crm/config/clients-source", json={"enabled": True, "lists": [exec_list(fake.url + "?pageIndex=1&pageSize=10")]})
    assert "ABC Capital" in [o["label"] for o in c.get("/api/options/clients?limit=50").json()]   # the field is never empty
    r = c.post("/api/crm/config/clients-source/load")
    assert r.status_code == 409 and "Login again!" in r.text
    assert "ABC Capital" in [o["label"] for o in c.get("/api/options/clients?limit=50").json()]
    fake.status, fake.body = 200, {"data": EXEC_PEOPLE[:3]}
    assert c.post("/api/crm/config/clients-source/load").status_code == 200
    assert [o["label"] for o in c.get("/api/options/clients?limit=50").json()] == ["Exec 01", "Exec 02", "Exec 03"]


def test_names_the_assistant_learned_are_listed_used_and_can_be_forgotten(make_app):
    import app.main as main
    c = make_app("https://crm.example.com/services/activities")
    main.learn_heard_name("clients", "Vikram Meera", "cli-001")
    assert main.catalog().resolve("clients", "Vikram Meera").option.id == "cli-001"   # used at once
    names = c.get("/api/crm/config/learned-names").json()["names"]
    assert [(n["kind"], n["heard"], n["option_id"], n["label"]) for n in names] == \
        [("clients", "vikram meera", "cli-001", "ABC Capital")]
    r = c.request("DELETE", "/api/crm/config/learned-names", json={"kind": "clients", "heard": "Vikram Meera"})
    assert r.status_code == 200 and r.json()["names"] == []
    assert main.catalog().resolve("clients", "Vikram Meera").status != "matched"
    assert c.request("DELETE", "/api/crm/config/learned-names", json={"kind": "clients", "heard": "x"}).status_code == 404


def test_learned_names_need_the_configuration_password(make_app):
    c = make_app("https://crm.example.com/services/activities", CONFIG_PASSWORD="open-sesame-123")
    assert c.get("/api/crm/config/learned-names").status_code == 401
    assert c.request("DELETE", "/api/crm/config/learned-names", json={"kind": "clients", "heard": "a"}).status_code == 401
