import json
import sqlite3
import time
from contextlib import contextmanager

import pytest
import workflow as w
import portal
from runner import accept, prepare
from learning import prioritize


@pytest.fixture
def env(tmp_path, monkeypatch):
    schema = {"title": "Software Engineer", "questions": [
        {"label": "Resume", "required": True, "fields": [{"type": "input_file", "name": "resume"}]},
        {"label": "Name", "required": True, "fields": [{"type": "input_text", "name": "first_name"}]}]}
    monkeypatch.setattr(w, "listing", lambda *args: schema)
    db = w.connect(tmp_path)
    config = dict(mode="approved_dispatch", permitted_boards=["test"], max_daily_submissions=20,
                  require_packet_approval=True)
    return db, tmp_path, config, schema


def create(env, ref="test-1", holds=None):
    db, folder, _, _ = env
    base = folder / "packets" / ref
    base.mkdir(parents=True)
    (base / "sample.pdf").write_bytes(b"sample")
    (base / "packet.json").write_text(json.dumps(dict(
        batch="X", answers={"first_name": "Example"}, files={"resume": "sample.pdf"},
        eligibility_verified=True, salary_verified=True, permission_verified=True, holds=holds or [])))
    return w.stage(db, folder, ref)


def authorize(env, ref="test-1"):
    db = env[0]
    create(env, ref)
    token = db.execute("SELECT token FROM packets WHERE ref=?", (ref,)).fetchone()[0]
    w.decision(db, ref, int(time.time()), "APPROVE " + token)
    return token


@contextmanager
def mock_portal(*args):
    yield lambda: {"confirmation": "ok"}


def send(env, ref="test-1", adapter=mock_portal):
    db, folder, config, _ = env
    return w.dispatch(db, folder, ref, config, adapter)


def test_budget_and_repeat(env):
    for i in range(1, 22):
        ref = f"test-{i}"
        authorize(env, ref)
        assert send(env, ref) == ("submitted" if i <= 20 else "limit")
    assert send(env) == "held"
    assert "20 attempts • 20 confirmed" in w.report(*env[:2])
    env[2]["max_daily_submissions"] = 21
    assert send(env, "test-21") == "disabled"


def test_approval_and_gmail(env):
    db, folder, *_ = env
    create(env)
    prepare(db, folder)
    notice = next((folder / "outbox").glob("*.json"))
    token = notice.stem.split("-")[1]
    db.execute("INSERT INTO mail VALUES(?,?,?)", (notice.stem, "notice", int(time.time())))
    db.commit()
    envelope = {"account": "me", "from": "me", "to": ["me"], "labels": ["SENT"],
                "subject": "Application decision", "body": "APPROVE " + token,
                "timestamp": int(time.time()), "id": "reply"}
    for patch in [{"labels": ["INBOX"]}, {"from": "fake"}, {"timestamp": 0},
                  {"body": "APPROVE ALL"}, {"body": envelope["body"] + "\nquoted text"}]:
        with pytest.raises(ValueError):
            accept(db, "me", envelope | patch)
    assert send(env) == "held"
    accept(db, "me", envelope)
    accept(db, "me", envelope)
    with pytest.raises(ValueError):
        accept(db, "me", envelope | {"id": "replay"})
    assert send(env) == "submitted"


@pytest.mark.parametrize("case", ["changed", "expired", "paused", "edited", "prior"])
def test_guards(env, case):
    db, folder, config, schema = env
    authorize(env)
    if case == "changed":
        (folder / "packets/test-1/sample.pdf").write_bytes(b"changed")
    elif case == "expired":
        with db:
            db.execute("UPDATE packets SET expires=0")
    elif case == "edited":
        schema["title"] = "Other"
    elif case == "prior":
        (folder / "report.json").write_text('{"jobs":[{"key":"k","job":{"id":"1"}}]}')
        with sqlite3.connect(folder / "jobs.sqlite3") as old:
            old.executescript("CREATE TABLE history(job_key,status);INSERT INTO history VALUES('k','Applied manually');")
    else:
        (folder / "STOP").touch()
    assert send(env) in {"held", "stale"}
    assert not db.execute("SELECT * FROM attempts").fetchall()


def test_timeout(env):
    @contextmanager
    def unknown(*args):
        def click():
            raise TimeoutError
        yield click
    authorize(env)
    authorize(env, "test-2")
    assert send(env, adapter=unknown) == "uncertain"
    assert send(env, "test-2") == "held"
    assert w.stopped(w.connect(env[1]), env[1])


def test_feedback(env):
    db, folder, *_ = env
    assert create(env, holds=["transcript"]) == "blocked"
    assert send(env) == "held"
    rows = [{"job": {"title": title}, "score": 80} for title in ("Data", "Software")]
    with db:
        w.feedback(db, "test-1", "interview")
    prioritize(rows, folder / "workflow.sqlite3")
    assert rows[0]["job"]["title"] == "Software" and 80 < rows[0]["priority"] < 85
    assert rows[0]["score"] == 80


def test_local_browser(env):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.set_content('<h1>Software Engineer</h1><input id="first_name"><input type=file id="resume">')
        portal.fill(page, env[3], {"first_name": "Example"},
                    {"resume": {"name": "file.pdf", "mimeType": "application/pdf", "buffer": b"file"}},
                    "about:blank")
        assert page.locator("#first_name").input_value() == "Example"
        browser.close()


def test_discovery_and_cache(env):
    from engine import Job
    from intake import discover
    folder = env[1]
    (folder / "candidate.txt").write_text("Python")
    config = dict(resume_dir=str(folder), resume_file="candidate.txt", skills=["Python"],
                  mode="research_design", require_packet_approval=True, max_daily_submissions=0,
                  title_pattern="engineer", exclude_pattern="senior", excluded_employers=[],
                  approved_sources=["test"], candidate={"preferred_city": "Dallas"})
    def source(board, skills):
        for i in range(25):
            yield Job(company=board, id=str(i), title="Senior Engineer" if i == 0 else "Engineer",
                      location="Dallas" if i == 24 else "Elsewhere", required=skills,
                      url="https://example.org")
    result = discover(folder, config, source)
    assert len(result["candidates"]) == 20
    assert result["candidates"][0]["ref"] == "test-24"
    assert all(r["ref"] != "test-0" for r in result["candidates"])
    assert discover(folder, config, None) == result


def test_concurrent_workers(env):
    from concurrent.futures import ThreadPoolExecutor
    authorize(env)
    def worker(_):
        return send((w.connect(env[1]), *env[1:]))
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(worker, range(2))) == ["held", "submitted"]


def test_no_board_no_upload(env):
    authorize(env)
    env[2]["permitted_boards"] = []
    assert send(env) == "disabled"
    assert not env[0].execute("SELECT * FROM attempts").fetchall()


def test_report_once(env):
    from runner import enqueue
    db, folder = env[:2]
    enqueue(db, folder, "report-test", "Report", "first")
    db.execute("INSERT INTO mail VALUES('report-test','id',1)")
    enqueue(db, folder, "report-test", "Report", "second")
    assert json.loads((folder / "outbox/report-test.json").read_text())["body"] == "first"


def test_confirmation_delivery(env):
    from runner import confirmations
    db, folder, config, _ = env
    config.update(application_email="test@example.com", review_account="test@example.com",
                  confirmation_after_event=0)
    for n in range(3):
        create(env, f"test-{n}")
        with db:
            db.execute("UPDATE packets SET receipt='verified' WHERE ref=?", (f"test-{n}",))
            w.event(db, f"test-{n}", "uncertain" if n == 2 else "submitted")
    confirmations(db, folder, config)
    paths = sorted((folder / "outbox").glob("*.json"))
    assert [p.stem for p in paths] == ["confirmation-test-0", "confirmation-test-1"]
    for p in paths:
        msg = json.loads(p.read_text())
        assert msg["to"] == "me" and not msg["attachments"]
        db.execute("INSERT INTO mail VALUES(?,?,1)", (p.stem, p.stem))
        p.unlink()
    confirmations(db, folder, config)
    assert not list((folder / "outbox").glob("*.json"))
    with pytest.raises(ValueError):
        confirmations(db, folder, config | {"review_account": "other@example.org"})


def test_application_address(env):
    authorize(env)
    env[2]["application_email"] = "candidate@example.org"
    assert send(env) == "stale"
    from docx import Document
    from io import BytesIO
    doc = Document()
    doc.add_paragraph("candidate@example.org")
    blob = BytesIO()
    doc.save(blob)
    files = {"resume": {"name": "a.docx", "buffer": blob.getvalue()}}
    for address, expected in [("candidate@example.org", True), ("different@example.org", False)]:
        assert w.contact_matches({"answers": {"email": address}}, files, address) == expected


def test_phone_and_email_review_to_receipt(env):
    """Exercise real Word extraction and the local mail bridge without external writes."""
    from docx import Document
    from runner import confirmations

    db, folder, config, schema = env
    account = "candidate@example.org"
    config.update(application_email=account, application_phone="+1 202-555-0101",
                  confirmation_after_event=0, review_account=account)
    create(env)
    for name in ("email", "phone"):
        schema["questions"].append({"label": name, "required": True,
                                    "fields": [{"name": name, "type": "input_text"}]})
    base = folder / "packets/test-1"
    path = base / "packet.json"
    packet = json.loads(path.read_text())
    packet["files"]["resume"] = "example.docx"
    packet["answers"].update(email=account, phone="2025550101")
    path.write_text(json.dumps(packet))

    def make_resume(phone):
        doc = Document()
        doc.add_paragraph(f"Example | {account} | {phone}")
        doc.save(base / "example.docx")

    make_resume("(202) 555-0199")
    prepare(db, folder, account, config["application_phone"])
    assert not list((folder / "outbox").glob("review-*.json"))
    make_resume("(202) 555-0101")
    prepare(db, folder, account, config["application_phone"])
    notice, = (folder / "outbox").glob("review-*.json")
    token = notice.stem.removeprefix("review-")
    with db:
        db.execute("INSERT INTO mail VALUES(?,?,?)", (notice.stem, "notice", int(time.time())))
    accept(db, account, {"account": account, "from": account, "to": [account],
                         "labels": ["SENT"], "subject": "Application decision",
                         "id": "reply", "timestamp": int(time.time()), "body": "APPROVE " + token})
    assert send(env) == "submitted"
    confirmations(db, folder, config)
    receipt, = (folder / "outbox").glob("confirmation-*.json")
    message = json.loads(receipt.read_text())
    assert message["subject"] == "Application submitted [test-1]"
    assert message["to"] == "me" and message["attachments"] == []
    assert "Software Engineer" in message["body"]
    assert "1 attempts • 1 confirmed" in w.report(db, folder)
