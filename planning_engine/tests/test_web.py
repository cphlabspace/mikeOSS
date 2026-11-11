"""Web API tests: upload -> plan -> review/override -> export."""

import base64
import io

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from planning_engine.web import create_app

H = {"X-Requested-With": "planning-ui"}


@pytest.fixture
def client(tmp_path):
    return TestClient(create_app(tmp_path / "data"))


@pytest.fixture
def run_id(client, fixture_path):
    return _upload(client, fixture_path)


def _upload(client, path, **form):
    with open(path, "rb") as fh:
        r = client.post("/api/runs", headers=H, data=form,
                        files={"file": (path.name, fh, "text/plain")})
    assert r.status_code == 200, r.text
    return r.json()["id"]


# ---------------------------------------------------------------------------
# Upload and summary
# ---------------------------------------------------------------------------

def test_upload_creates_run_and_summary(client, run_id):
    s = client.get(f"/api/runs/{run_id}").json()
    assert s["counts"]["total"] == 50
    assert s["counts"]["stock"] + s["counts"]["review"] \
        + s["counts"]["no_stock"] == 50
    assert s["parse"]["encoding"] == "latin-1"
    assert len(s["parse"]["duplicates"]) == 1
    assert len(s["matrix"]) == 9
    assert sum(u["count"] for u in s["urgency"]) == 50
    assert sum(m["count"] for m in s["matrix"]) == 50

    runs = client.get("/api/runs").json()["runs"]
    assert [r["id"] for r in runs] == [run_id]
    assert runs[0]["summary"]["total"] == 50


def test_upload_wrong_file_is_a_human_sentence(client):
    r = client.post("/api/runs", headers=H, files={
        "file": ("notes.txt", io.BytesIO(b"a,b,c\n1,2,3\n"), "text/plain")})
    assert r.status_code == 400
    assert "semicolon" in r.json()["error"].lower()
    assert client.get("/api/runs").json()["runs"] == []  # nothing stored


def test_upload_missing_column_names_it(client, fixture_path):
    text = fixture_path.read_bytes().decode("latin-1")
    broken = text.replace("Vendor;", "Supplier;", 1).encode("latin-1")
    r = client.post("/api/runs", headers=H, files={
        "file": ("x.txt", io.BytesIO(broken), "text/plain")})
    assert r.status_code == 400
    assert "Vendor" in r.json()["error"]


def test_upload_with_parameters(client, fixture_path):
    rid = _upload(client, fixture_path, target_stock_days="30",
                  order_frequency_days="7", label="weekly cycle")
    s = client.get(f"/api/runs/{rid}").json()
    assert s["params"]["target_stock_days"] == 30
    assert s["params"]["order_frequency_days"] == 7
    assert s["run"]["label"] == "weekly cycle"


def test_bad_parameter_rejected(client, fixture_path):
    with open(fixture_path, "rb") as fh:
        r = client.post("/api/runs", headers=H,
                        data={"target_stock_days": "0"},
                        files={"file": ("f.txt", fh, "text/plain")})
    assert r.status_code == 422
    assert "Target stock days" in r.json()["error"]


def test_unknown_run_is_404(client):
    r = client.get("/api/runs/doesnotexist")
    assert r.status_code == 404 and "no longer exists" in r.json()["error"]


# ---------------------------------------------------------------------------
# Item lists
# ---------------------------------------------------------------------------

def test_po_view_sorted_by_urgency_then_value(client, run_id):
    page = client.get(f"/api/runs/{run_id}/items",
                      params={"view": "po"}).json()
    rows = page["rows"]
    assert rows and all(r["po_qty"] > 0 for r in rows)
    keys = [(r["urgency_rank"], -r["po_value"]) for r in rows]
    assert keys == sorted(keys)
    assert page["totals"]["po_value"] == pytest.approx(
        sum(r["po_value"] for r in rows))


def test_filters_search_sort_and_paging(client, run_id):
    base = f"/api/runs/{run_id}/items"
    crit = client.get(base, params={"urgency": "CRITICAL"}).json()
    assert crit["total"] > 0
    assert {r["urgency"] for r in crit["rows"]} == {"CRITICAL"}

    multi = client.get(base, params={"abc": "A,B"}).json()
    assert {r["abc"] for r in multi["rows"]} <= {"A", "B"}

    found = client.get(base, params={"q": "kabelrulle"}).json()
    assert [r["item_no"] for r in found["rows"]] == ["EET-1029"]

    ubi = client.get(base, params={"brand": "ubiquiti"}).json()
    assert [r["item_no"] for r in ubi["rows"]] == ["EET-1026"]

    capped = client.get(base, params={"flag": "capped"}).json()
    assert capped["total"] >= 1 and all(r["capped"] for r in capped["rows"])

    desc = client.get(base, params={"sort": "stock_value", "dir": "desc",
                                    "size": 10}).json()
    values = [r["stock_value"] for r in desc["rows"]]
    assert values == sorted(values, reverse=True)
    assert desc["pages"] == 5 and len(desc["rows"]) == 10

    page2 = client.get(base, params={"size": 20, "page": 3}).json()
    assert page2["page"] == 3 and len(page2["rows"]) == 10

    assert client.get(base, params={"sort": "nope"}).status_code == 422
    assert client.get(base, params={"flag": "nope"}).status_code == 422


def test_blank_values_sort_last_in_both_directions(client, run_id):
    base = f"/api/runs/{run_id}/items"
    for direction in ("asc", "desc"):
        rows = client.get(base, params={"sort": "planned_rop",
                                        "dir": direction,
                                        "size": 500}).json()["rows"]
        seen_blank = False
        for r in rows:
            if r["planned_rop"] is None:
                seen_blank = True
            else:
                assert not seen_blank


def test_facets(client, run_id):
    f = client.get(f"/api/runs/{run_id}/facets").json()
    assert "Ubiquiti" in f["brand"] and "China sea" in f["vendor"]


# ---------------------------------------------------------------------------
# Item detail and overrides
# ---------------------------------------------------------------------------

def test_item_detail_explains_itself(client, run_id):
    d = client.get(f"/api/runs/{run_id}/item",
                   params={"item_no": "EET-1002"}).json()
    assert d["urgency"] == "CRITICAL"
    assert len(d["weekly_raw"]) == len(d["week_labels"]) == 16
    assert "Order" in d["recommendation"]
    labels = [s["label"] for s in d["explain"]]
    assert "Model reorder point" in labels and "Order now" in labels
    assert d["po_qty"] == max(0, d["planned_rop"] - d["inventory_position"])


def test_item_detail_unknown(client, run_id):
    r = client.get(f"/api/runs/{run_id}/item", params={"item_no": "NOPE"})
    assert r.status_code == 404


def test_override_flows_through_everything(client, run_id):
    base = f"/api/runs/{run_id}"
    before = client.get(f"{base}/item", params={"item_no": "EET-1001"}).json()
    assert before["overridden"] is False and before["po_qty"] == 0

    new_rop = before["inventory_position"] + 250
    r = client.put(f"{base}/override", headers=H, json={
        "item_no": "EET-1001", "rop": new_rop, "roq": 300,
        "note": "Customer project in Q1"})
    assert r.status_code == 200
    after = r.json()
    assert after["overridden"] is True
    assert after["planned_rop"] == new_rop and after["planned_roq"] == 300
    assert after["po_qty"] == 250                       # follows the override
    assert after["model_rop"] == before["model_rop"]    # model untouched
    assert after["override"]["note"] == "Customer project in Q1"

    s = client.get(base).json()
    assert s["counts"]["overridden"] == 1

    csv_text = client.get(f"{base}/export/erp-upload.csv").content.decode(
        "utf-8-sig")
    assert f"EET-1001;{new_rop};300" in csv_text

    wb = load_workbook(io.BytesIO(
        client.get(f"{base}/export/workbook").content))
    upload = {row[0]: (row[1], row[2])
              for row in wb["ERP Upload"].iter_rows(min_row=2,
                                                    values_only=True)}
    assert upload["EET-1001"] == (new_rop, 300)

    cleared = client.delete(f"{base}/override", headers=H,
                            params={"item_no": "EET-1001"}).json()
    assert cleared["overridden"] is False
    assert cleared["planned_rop"] == before["model_rop"]


def test_override_puts_review_item_into_erp_upload(client, run_id):
    base = f"/api/runs/{run_id}"
    d = client.get(f"{base}/item", params={"item_no": "EET-1009"}).json()
    assert d["gate"] == "review" and d["planned_rop"] is None
    assert "EET-1009;" not in client.get(
        f"{base}/export/erp-upload.csv").content.decode("utf-8-sig")

    client.put(f"{base}/override", headers=H,
               json={"item_no": "EET-1009", "rop": 90, "roq": 60, "note": ""})
    assert "EET-1009;90;60" in client.get(
        f"{base}/export/erp-upload.csv").content.decode("utf-8-sig")


@pytest.mark.parametrize("rop, roq", [(-1, 5), (5, -1), ("12", 5),
                                      (1.5, 5), (None, 5), (True, 5)])
def test_override_validation(client, run_id, rop, roq):
    r = client.put(f"/api/runs/{run_id}/override", headers=H,
                   json={"item_no": "EET-1001", "rop": rop, "roq": roq})
    assert r.status_code == 422
    assert "whole number" in r.json()["error"]


# ---------------------------------------------------------------------------
# Exceptions, problem stock, exports
# ---------------------------------------------------------------------------

def test_exceptions_and_problems(client, run_id):
    exc = client.get(f"/api/runs/{run_id}/exceptions").json()
    assert sum(c["count"] for c in exc["categories"]) == len(exc["rows"])
    assert {"Dead stock", "Needs review"} <= {c["category"]
                                              for c in exc["categories"]}

    prob = client.get(f"/api/runs/{run_id}/problems").json()
    cats = {s["category"]: s for s in prob["summary"]}
    assert cats["DEAD STOCK"]["count"] >= 1
    assert cats["STOCKOUT"]["count"] >= 1
    assert all(s["actions"] for s in prob["summary"])
    only = client.get(f"/api/runs/{run_id}/problems",
                      params={"brand": "NetWave"}).json()
    assert all(r["brand"] == "NetWave" for r in only["rows"])


def test_workbook_and_problem_exports_open(client, run_id):
    r = client.get(f"/api/runs/{run_id}/export/workbook")
    assert r.status_code == 200
    assert "attachment" in r.headers["content-disposition"]
    assert load_workbook(io.BytesIO(r.content)).sheetnames == [
        "Executive Summary", "PO Recommendations", "Exceptions",
        "vs Current ROP", "ERP Upload", "Full Data"]
    r = client.get(f"/api/runs/{run_id}/export/problems")
    assert load_workbook(io.BytesIO(r.content)).sheetnames == [
        "Summary", "Problem Items", "Action List"]


def test_items_csv_respects_filters_and_european_format(client, run_id):
    text = client.get(f"/api/runs/{run_id}/export/items.csv",
                      params={"view": "po"}).content.decode("utf-8-sig")
    lines = text.strip().split("\r\n")
    assert lines[0].startswith("Item No.;Description;")
    po = client.get(f"/api/runs/{run_id}/items", params={"view": "po"}).json()
    assert len(lines) - 1 == po["total"]
    assert "," in lines[1].split(";")[22]  # cost price uses a decimal comma


def test_csv_neutralises_formula_injection(client, fixture_path):
    text = fixture_path.read_bytes().decode("latin-1")
    evil = text.replace("HDMI cable 2m premium;", "=HYPERLINK(\"x\");", 1)
    r = client.post("/api/runs", headers=H, files={
        "file": ("e.txt", io.BytesIO(evil.encode("latin-1")), "text/plain")})
    rid = r.json()["id"]
    out = client.get(f"/api/runs/{rid}/export/items.csv",
                     params={"q": "EET-1001"}).content.decode("utf-8-sig")
    assert "'=HYPERLINK" in out


def test_workbook_never_turns_erp_text_into_a_formula(client, fixture_path):
    text = fixture_path.read_bytes().decode("latin-1")
    evil = text.replace("USB-C dock 90W;", "=HYPERLINK(\"http://x\");", 1)
    rid = client.post("/api/runs", headers=H, files={
        "file": ("e.txt", io.BytesIO(evil.encode("latin-1")), "text/plain")
    }).json()["id"]
    wb = load_workbook(io.BytesIO(
        client.get(f"/api/runs/{rid}/export/workbook").content))
    hits = 0
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                assert cell.data_type != "f", (ws.title, cell.coordinate)
                hits += cell.value == '=HYPERLINK("http://x")'
    assert hits >= 2   # present as plain text in PO list and Full Data


# ---------------------------------------------------------------------------
# Settings, what-if, delete, audit
# ---------------------------------------------------------------------------

def test_settings_roundtrip_apply_to_new_runs(client, fixture_path):
    s = client.get("/api/settings").json()
    assert s["target_stock_days"] == 40
    assert s["model_profile"] == "statistical"
    assert s["leadtime_overrides"]["Ubiquiti"] == 14
    assert s["service_levels"]["AX"]["z_score"] == 2.33

    s["target_stock_days"] = 55
    s["leadtime_overrides"]["LinkMaster"] = 21
    s["lead_time_cv"] = 0.2
    saved = client.put("/api/settings", headers=H, json=s)
    assert saved.status_code == 200

    rid = _upload(client, fixture_path)
    summary = client.get(f"/api/runs/{rid}").json()
    assert summary["params"]["target_stock_days"] == 55
    assert summary["params"]["lead_time_cv"] == 0.2
    d = client.get(f"/api/runs/{rid}/item",
                   params={"item_no": "EET-1001"}).json()
    assert d["lead_time_days"] == 21 and d["lead_time_source"] == "override"


@pytest.mark.parametrize("patch, message", [
    ({"order_frequency_days": 0}, "Order frequency"),
    ({"outlier_cap_multiple": 0.5}, "Outlier cap"),
    ({"lead_time_cv": 2}, "Lead-time uncertainty"),
    ({"model_profile": "magic"}, "Model"),
    ({"leadtime_overrides": {"Acme": -3}}, "Acme"),
])
def test_settings_validation(client, patch, message):
    s = client.get("/api/settings").json() | patch
    r = client.put("/api/settings", headers=H, json=s)
    assert r.status_code == 422 and message in r.json()["error"]


def test_runs_keep_their_own_parameters(client, run_id):
    """Changing settings later must not silently change an old run."""
    before = client.get(f"/api/runs/{run_id}/item",
                        params={"item_no": "EET-1002"}).json()
    s = client.get("/api/settings").json() | {"order_frequency_days": 28}
    client.put("/api/settings", headers=H, json=s)
    client.app.state.service._computed.clear()   # as after a restart
    client.app.state.service._rows.clear()
    after = client.get(f"/api/runs/{run_id}/item",
                       params={"item_no": "EET-1002"}).json()
    assert after["model_roq"] == before["model_roq"]


def test_what_if_recalculation(client, run_id):
    base = client.get(f"/api/runs/{run_id}/item",
                      params={"item_no": "EET-1002"}).json()
    r = client.post(f"/api/runs/{run_id}/recalculate", headers=H,
                    json={"order_frequency_days": 28, "label": "monthly"})
    assert r.status_code == 200
    new_id = r.json()["id"]
    assert new_id != run_id
    alt = client.get(f"/api/runs/{new_id}/item",
                     params={"item_no": "EET-1002"}).json()
    assert alt["model_roq"] == pytest.approx(base["model_roq"] * 2, abs=1)
    assert alt["model_rop"] == base["model_rop"]   # ROP ignores order freq
    assert len(client.get("/api/runs").json()["runs"]) == 2


def test_classic_profile_what_if(client, run_id):
    new_id = client.post(f"/api/runs/{run_id}/recalculate", headers=H,
                         json={"model_profile": "classic"}).json()["id"]
    stat = client.get(f"/api/runs/{run_id}/item",
                      params={"item_no": "EET-1011"}).json()
    classic = client.get(f"/api/runs/{new_id}/item",
                         params={"item_no": "EET-1011"}).json()
    assert stat["forecast_model"] == "damped_trend"
    assert classic["forecast_model"] == "mean"
    assert stat["model_rop"] > classic["model_rop"]   # rising item


def test_delete_run(client, run_id):
    assert client.delete(f"/api/runs/{run_id}", headers=H).status_code == 200
    assert client.get(f"/api/runs/{run_id}").status_code == 404
    assert client.get("/api/runs").json()["runs"] == []
    assert not (client.app.state.store.run_dir(run_id)).exists()


def test_audit_trail(client, run_id):
    client.put(f"/api/runs/{run_id}/override", headers=H,
               json={"item_no": "EET-1001", "rop": 5, "roq": 5, "note": "x"})
    actions = [a["action"] for a in client.get("/api/audit").json()["rows"]]
    assert actions[:2] == ["override.set", "run.created"]


def test_state_survives_restart(tmp_path, fixture_path):
    first = TestClient(create_app(tmp_path / "data"))
    rid = _upload(first, fixture_path)
    first.put(f"/api/runs/{rid}/override", headers=H,
              json={"item_no": "EET-1001", "rop": 7, "roq": 9, "note": ""})
    first.app.state.store.close()

    second = TestClient(create_app(tmp_path / "data"))
    d = second.get(f"/api/runs/{rid}/item",
                   params={"item_no": "EET-1001"}).json()
    assert (d["planned_rop"], d["planned_roq"]) == (7, 9)
    assert second.get(f"/api/runs/{rid}").json()["counts"]["total"] == 50


# ---------------------------------------------------------------------------
# Security
# ---------------------------------------------------------------------------

def test_writes_require_csrf_header(client, fixture_path):
    with open(fixture_path, "rb") as fh:
        r = client.post("/api/runs", files={"file": ("f.txt", fh)})
    assert r.status_code == 403
    assert client.put("/api/settings", json={}).status_code == 403
    assert client.delete("/api/runs/x").status_code == 403


def test_security_headers(client):
    r = client.get("/api/me")
    assert "script-src 'self'" in r.headers["content-security-policy"]
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["x-content-type-options"] == "nosniff"


def _basic(user, password):
    token = base64.b64encode(f"{user}:{password}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


def test_basic_auth_required_when_users_configured(tmp_path, fixture_path):
    c = TestClient(create_app(tmp_path / "data", users={"anna": "s3cret"}))
    for path in ("/", "/api/me", "/static/app.js", "/api/runs"):
        r = c.get(path)
        assert r.status_code == 401, path
        assert "Basic" in r.headers["www-authenticate"]
    assert c.get("/api/me", headers=_basic("anna", "wrong")).status_code == 401
    assert c.get("/api/me", headers=_basic("bob", "s3cret")).status_code == 401
    assert c.get("/api/me", headers={"Authorization": "Basic !!!"}
                 ).status_code == 401

    ok = c.get("/api/me", headers=_basic("anna", "s3cret"))
    assert ok.json() == {"user": "anna", "auth": True}

    with open(fixture_path, "rb") as fh:
        c.post("/api/runs", headers=H | _basic("anna", "s3cret"),
               files={"file": ("f.txt", fh)})
    log = c.get("/api/audit", headers=_basic("anna", "s3cret")).json()["rows"]
    assert log[0]["user"] == "anna"     # audit trail records who did it


def test_ui_is_served(client):
    r = client.get("/")
    assert r.status_code == 200 and "<title>" in r.text
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/static/styles.css").status_code == 200
