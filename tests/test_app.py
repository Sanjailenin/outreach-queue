import os
import sys
import tempfile
import time
from types import SimpleNamespace

import pytest

# Configure before importing the app: isolated database, known password, no real API calls.
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="outreach-test-")
os.environ["ADMIN_PASSWORD"] = "test-password"
os.environ.pop("ANTHROPIC_API_KEY", None)
os.environ.pop("ANTHROPIC_AUTH_TOKEN", None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app as app_module  # noqa: E402
import db  # noqa: E402
import personalize  # noqa: E402

SAMPLE_CSV = """first_name,last_name,company,role,profile_url,notes,type
Maya,Example,Northwind,Head of Growth,https://www.linkedin.com/in/maya-1/,panel talk,message
Jonas,Sample,Contoso,VP Ops,linkedin.com/in/jonas-2?trk=abc,,connection
Priya,P,Fabrikam,PM,https://www.linkedin.com/in/priya-3,,message
Luca,Demo,Tailspin,Founder,https://www.linkedin.com/in/luca-4,,message
Dupe,Maya,Northwind,Head of Growth,https://linkedin.com/in/maya-1,,message
Bad,Row,Nowhere,None,https://example.com/someone,,message
"""


@pytest.fixture(autouse=True)
def fresh_db():
    with db.connect() as conn:
        for table in ("messages", "leads", "senders"):
            conn.execute(f"DELETE FROM {table}")
    yield


@pytest.fixture
def client():
    flask_app = app_module.app
    flask_app.config["TESTING"] = True
    return flask_app.test_client()


def login(client):
    client.post("/login", data={"password": "test-password"})
    with client.session_transaction() as s:
        s["csrf"] = "t"
    return "t"


def wait_for_worker(timeout=10):
    deadline = time.time() + timeout
    while personalize.worker_running() and time.time() < deadline:
        time.sleep(0.05)


# ---------------------------------------------------------------- units

def test_fill_template_with_and_without_custom_line():
    lead = {"first_name": "Maya", "last_name": "E", "company": "Northwind", "role": "PM"}
    t = "Hi {first_name},\n\n{custom_line}\n\nI saw {company}. {unknown}"
    assert personalize.fill_template(t, lead, "Loved your talk.") == "Hi Maya,\n\nLoved your talk.\n\nI saw Northwind. {unknown}"
    assert personalize.fill_template("Hi {first_name}, {custom_line} Let's connect.", lead) == "Hi Maya, Let's connect."


def test_normalize_url():
    assert db.normalize_url("linkedin.com/in/jonas-2?trk=abc") == "https://www.linkedin.com/in/jonas-2"
    assert db.normalize_url("https://www.LinkedIn.com/in/Maya-1/") == "https://www.linkedin.com/in/maya-1"
    assert db.normalize_url("javascript:alert(1)//linkedin.com/").startswith("https://")


def test_csv_import_dedupes_and_balances():
    db.add_sender("A")
    db.add_sender("B")
    added, dupes, invalid, updated = db.add_leads(app_module.parse_leads_csv(SAMPLE_CSV))
    assert (added, dupes, invalid, updated) == (4, 1, 1, 0)
    per_sender = [s["assigned"] for s in db.sender_stats()]
    assert per_sender == [2, 2]
    kinds = {l["first_name"]: l["kind"] for l in db.list_leads()}
    assert kinds["Jonas"] == "connection" and kinds["Maya"] == "message"


def test_send_column_holds_and_releases():
    db.add_sender("A")
    csv_text = (
        "first_name,profile_url,send\n"
        "Yes,https://www.linkedin.com/in/yes-1,yes\n"
        "No,https://www.linkedin.com/in/no-2,no\n"
        "Empty,https://www.linkedin.com/in/empty-3,\n"
    )
    rows = app_module.parse_leads_csv(csv_text)
    assert [r["send"] for r in rows] == [True, False, None]
    db.add_leads(rows)
    holds = {l["first_name"]: l["on_hold"] for l in db.list_leads()}
    assert holds == {"Yes": 0, "No": 1, "Empty": 0}

    templates = {t["kind"]: t["id"] for t in db.list_templates()}
    assert db.queue_drafts(templates) == 2  # the held lead gets no draft

    # Re-importing with send = yes releases the held lead; an unchanged row is just a duplicate.
    added, dupes, invalid, updated = db.add_leads(app_module.parse_leads_csv(
        "first_name,profile_url,send\nNo,https://www.linkedin.com/in/no-2,yes\nYes,https://www.linkedin.com/in/yes-1,yes\n"))
    assert (added, dupes, invalid, updated) == (0, 1, 0, 1)
    assert db.queue_drafts(templates) == 1

    # Holding a lead with a draft removes it from the sender's queue.
    sender = db.list_senders()[0]
    yes_lead = next(l for l in db.list_leads() if l["first_name"] == "Yes")
    db.set_hold(yes_lead["id"], True)
    personalize.start_worker()
    wait_for_worker()
    assert "Yes" not in {m["first_name"] for m in db.sender_queue(sender["id"])}


def test_csv_full_name_column():
    leads = app_module.parse_leads_csv("Name,LinkedIn URL\nAda Lovelace,https://www.linkedin.com/in/ada\n")
    assert leads[0]["first_name"] == "Ada" and leads[0]["last_name"] == "Lovelace"


def test_write_custom_line_uses_fallbacks_and_handles_refusal():
    calls = []

    def fake_create(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text='"Great to see Northwind growing."')])

    client = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=fake_create)))
    lead = {"first_name": "Maya", "last_name": "E", "company": "Northwind", "role": "PM", "notes": "", "kind": "message"}
    assert personalize.write_custom_line(client, lead, "Hi {first_name}, {custom_line}") == "Great to see Northwind growing."
    assert calls[0]["fallbacks"] == "default"
    assert calls[0]["betas"] == ["server-side-fallback-2026-07-01"]
    assert calls[0]["model"] == personalize.MODEL

    def refuse(**kwargs):
        return SimpleNamespace(stop_reason="refusal", content=[])

    client.beta.messages.create = refuse
    with pytest.raises(RuntimeError):
        personalize.write_custom_line(client, lead, "{custom_line}")


def test_extension_zip(client):
    import io
    import json
    import zipfile

    r = client.get("/extension.zip")
    assert r.status_code == 200
    zf = zipfile.ZipFile(io.BytesIO(r.data))
    names = set(zf.namelist())
    for f in ("manifest.json", "background.js", "linkedin.js", "popup.html", "popup.js"):
        assert f"outreach-queue-extension/{f}" in names
    manifest = json.loads(zf.read("outreach-queue-extension/manifest.json"))
    assert manifest["manifest_version"] == 3
    assert manifest["host_permissions"] == ["https://www.linkedin.com/*"]


# ---------------------------------------------------------------- flow

def test_admin_pages_need_login(client):
    assert client.get("/").status_code == 302
    assert client.get("/leads").status_code == 302
    assert client.post("/login", data={"password": "nope"}).status_code == 200


def test_post_without_csrf_is_rejected(client):
    client.post("/login", data={"password": "test-password"})
    assert client.post("/senders", data={"name": "X"}).status_code == 400


def test_end_to_end_flow(client):
    csrf = login(client)
    client.post("/senders", data={"csrf": csrf, "name": "Anna", "daily_cap": "2"})
    client.post("/senders", data={"csrf": csrf, "name": "Ben", "daily_cap": "20"})
    r = client.post("/leads", data={"csrf": csrf, "pasted": SAMPLE_CSV}, follow_redirects=True)
    assert b"Imported 4 leads" in r.data

    templates = {t["kind"]: t["id"] for t in db.list_templates()}
    client.post("/generate", data={"csrf": csrf, "template_message": templates["message"],
                                   "template_connection": templates["connection"]})
    wait_for_worker()
    counts = db.status_counts()
    assert counts.get("draft") == 4, counts

    anna = db.list_senders()[0]
    page = client.get(f"/s/{anna['token']}")
    assert page.status_code == 200 and b"Hi Anna" in page.data
    drafts = db.sender_queue(anna["id"])
    assert len(drafts) == 2
    assert "{custom_line}" not in drafts[0]["body"] and "Hi " in drafts[0]["body"]

    # edit + send, then the daily cap of 2 kicks in
    url = f"/s/{anna['token']}/m/{drafts[0]['id']}"
    assert client.post(url, json={"action": "sent", "body": "Edited text"}).json["ok"]
    assert client.post(url, json={"action": "sent"}).status_code == 409  # already sent
    assert client.post(f"/s/{anna['token']}/m/{drafts[1]['id']}", json={"action": "sent"}).json["ok"]

    # a third lead for Anna should be blocked by the cap
    db.add_leads([{"first_name": "Zed", "profile_url": "https://www.linkedin.com/in/zed", "kind": "message"}])
    db.reassign_lead(db.list_leads()[-1]["id"], anna["id"])
    db.queue_drafts(templates)
    personalize.start_worker()
    wait_for_worker()
    extra = db.sender_queue(anna["id"])[0]
    r = client.post(f"/s/{anna['token']}/m/{extra['id']}", json={"action": "sent"})
    assert r.status_code == 429

    assert client.post(url, json={"action": "replied"}).json["ok"]
    msg = db.get_message_for_sender(drafts[0]["id"], anna["id"])
    assert msg["status"] == "replied" and msg["body"] == "Edited text"

    # senders can't touch each other's messages; bad tokens 404
    ben = db.list_senders()[1]
    assert client.post(f"/s/{ben['token']}/m/{drafts[0]['id']}", json={"action": "skip"}).status_code == 404
    assert client.get("/s/not-a-real-token").status_code == 404

    # the extension's JSON view of Ben's queue
    api = client.get(f"/s/{ben['token']}/api/queue").json
    assert api["sender"] == "Ben" and api["remaining"] == 20
    assert {d["kind"] for d in api["drafts"]} <= {"message", "connection"}
    assert all(d["profile_url"].startswith("https://www.linkedin.com/in/") for d in api["drafts"])
    assert client.get("/s/not-a-real-token/api/queue").status_code == 404
    # every draft carries both texts, so the helper can switch after checking the profile
    templates_by_kind = {t["kind"]: t["body"] for t in db.list_templates()}
    for d in api["drafts"]:
        assert d["message_text"] and d["note_text"] and d["message_text"] != d["note_text"]
        own = d["message_text"] if d["kind"] == "message" else d["note_text"]
        assert own == d["body"]
    one = api["drafts"][0]
    other_kind = "connection" if one["kind"] == "message" else "message"
    assert client.post(f"/s/{ben['token']}/m/{one['id']}", json={"action": "sent", "kind": other_kind}).json["ok"]
    assert {l["id"]: l["kind"] for l in db.list_leads()}[
        db.get_message_for_sender(one["id"], ben["id"])["lead_id"]] == other_kind
    assert templates_by_kind  # sanity
    # Anna is at her cap, so the extension gets nothing to do
    assert client.get(f"/s/{anna['token']}/api/queue").json["drafts"] == []

    export = client.get("/export.csv")
    assert export.status_code == 200 and b"Edited text" in export.data
    assert client.get("/").status_code == 200
