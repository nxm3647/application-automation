"""Private packet ledger. Only dispatch() can reach the hosted submission button."""
import json
from io import BytesIO
import re
import secrets
import sqlite3
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from learning import adjustments, topic
from portal import digest, endpoint, hosted, listing, questions, validate

ZONE = ZoneInfo("America/Chicago")
TTL = 24 * 3600


def day():
    return datetime.now(ZONE).date().isoformat()


def connect(folder):
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    db = sqlite3.connect(folder / "workflow.sqlite3", timeout=20)
    db.row_factory = sqlite3.Row
    db.executescript("""
    CREATE TABLE IF NOT EXISTS packets(
        ref TEXT PRIMARY KEY, batch TEXT NOT NULL, title TEXT, fingerprint TEXT,
        state TEXT, detail TEXT, token TEXT UNIQUE, expires INTEGER, receipt TEXT);
    CREATE TABLE IF NOT EXISTS events(
        ref TEXT, day TEXT, event TEXT, at INTEGER, detail TEXT);
    CREATE TABLE IF NOT EXISTS attempts(
        ref TEXT PRIMARY KEY, day TEXT, started INTEGER);
    CREATE TABLE IF NOT EXISTS decisions(
        message TEXT PRIMARY KEY, ref TEXT, action TEXT);
    CREATE TABLE IF NOT EXISTS feedback(
        ref TEXT PRIMARY KEY, category TEXT, value INTEGER, result TEXT);
    CREATE TABLE IF NOT EXISTS mail(
        key TEXT PRIMARY KEY, gmail_id TEXT, created INTEGER);
    """)
    return db


def event(db, ref, state, detail=""):
    db.execute("UPDATE packets SET state=?, detail=? WHERE ref=?", (state, detail, ref))
    db.execute("INSERT INTO events VALUES(?,?,?,?,?)", (ref, day(), state, int(time.time()), detail))


def read_packet(folder, ref):
    if not re.fullmatch(r"[a-z0-9_-]+-[0-9]+", ref):
        raise ValueError("Invalid packet reference")
    base = folder / "packets" / ref
    packet = json.loads((base / "packet.json").read_text())
    board, job = ref.rsplit("-", 1)
    url = endpoint(board, job)
    data = listing(board, job)
    files = {}
    for field, name in packet["files"].items():
        path = base / name
        if path.resolve().parent != base.resolve() or path.suffix.lower() not in {".pdf", ".docx"}:
            raise ValueError("Invalid attachment")
        content = path.read_bytes()
        if not content or len(content) > 10_000_000:
            raise ValueError("Invalid attachment size")
        files[field] = {"name": path.name, "buffer": content, "mimeType":
                        "application/pdf" if path.suffix.lower() == ".pdf" else
                        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
    if not isinstance(packet.get("batch"), str) or not packet["batch"].strip():
        raise ValueError("Batch ID required")
    if "resume" not in files:
        raise ValueError("Missing resume")
    issues = validate(data, packet["answers"], files)
    for name in ("eligibility_verified", "salary_verified", "permission_verified"):
        if packet.get(name) is not True:
            issues.append(name)
    issues.extend(packet.get("holds", []))
    fingerprint = digest([url, data, packet, {k: digest(f["buffer"]) for k, f in files.items()}])
    return packet, data, files, url, issues, fingerprint


def us_number(value):
    digits = re.sub(r"[^0-9]", "", value)
    return digits[1:] if len(digits) == 11 and digits.startswith("1") else digits


def contact_matches(packet, files, address, phone=None):
    if phone and "phone" in packet["answers"] and us_number(packet["answers"]["phone"]) != us_number(phone):
        return False
    if not address and not phone:
        return True
    if address and packet["answers"].get("email") != address:
        return False
    for key in ("resume", "cover_letter"):
        if key not in files:
            continue
        item = files[key]
        content = BytesIO(item["buffer"])
        if item["name"].lower().endswith(".docx"):
            from docx import Document
            doc = Document(content)
            text = "\n".join(p.text for p in doc.paragraphs)
            text += " " + " ".join(r.target_ref for r in doc.part.rels.values()
                                    if r.is_external and r.target_ref.startswith("mailto:"))
        else:
            from pypdf import PdfReader
            text = "\n".join(page.extract_text() or "" for page in PdfReader(content).pages)
        emails = set(re.findall(r"[\w.+-]+@[\w.-]+\.[a-zA-Z]+", text))
        if phone:
            numbers = {us_number(n) for n in re.findall(
                r"(?<!\d)(?:\+?1[ .-]?)?\(?\d{3}\)?[ .-]?\d{3}[ .-]?\d{4}(?!\d)", text)}
            if (numbers or key == "resume") and numbers != {us_number(phone)}:
                return False
        if address and emails != {address}:
            return False
    return True


def stage(db, folder, ref, address=None, phone=None):
    packet, data, files, url, issues, fp = read_packet(folder, ref)
    if not contact_matches(packet, files, address, phone):
        issues.append("Review application contact details")
    with db:
        db.execute("BEGIN IMMEDIATE")
        old = db.execute("SELECT * FROM packets WHERE ref=?", (ref,)).fetchone()
        if old and old["state"] in ("submitted", "uncertain", "reserved", "manual", "rejected"):
            return old["state"]
        if old and old["fingerprint"] == fp and old["state"] != "stale" and old["expires"] > time.time() and bool(issues) == (old["state"] == "blocked"):
            return old["state"]
        state = "blocked" if issues else "review"
        token = None if issues else secrets.token_hex(16)
        db.execute("INSERT OR REPLACE INTO packets VALUES(?,?,?,?,?,?,?,?,NULL)",
                   (ref, packet["batch"], data["title"], fp, state, "", token, int(time.time()) + TTL))
        event(db, ref, state, " | ".join(issues))
    return state


def decision(db, message, sent_at, command):
    """Trusted mail adapter must verify Gmail ownership, SENT label and self-recipient."""
    match = re.fullmatch(r"(APPROVE|REJECT) ([a-f0-9]{32})", command)
    if not match or not message:
        raise ValueError("Expected one exact command")
    action, token = match.groups()
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM packets WHERE token=?", (token,)).fetchone()
        now = time.time()
        if not row or row["state"] != "review" or not (
                row["expires"] - TTL <= sent_at <= now < row["expires"]):
            raise ValueError("Unknown, expired or already used review")
        db.execute("INSERT INTO decisions VALUES(?,?,?)", (message, row["ref"], action))
        event(db, row["ref"], "approved" if action == "APPROVE" else "rejected")
        feedback(db, row["ref"], "interested" if action == "APPROVE" else "skip")


def feedback(db, ref, result):
    values = {"interested": 1, "skip": -1, "interview": 1, "offer": 1, "declined": -1, "neutral": 0}
    row = db.execute("SELECT title FROM packets WHERE ref=?", (ref,)).fetchone()
    if not row or result not in values:
        raise ValueError("Unknown job or feedback")
    db.execute("INSERT OR REPLACE INTO feedback VALUES(?,?,?,?)",
               (ref, topic(row["title"]), values[result], result))
    db.execute("INSERT INTO events VALUES(?,?,?,?,?)", (ref, day(), "feedback", int(time.time()), result))


def prior_application(folder, ref):
    """The legacy dashboard uses a different key, so match the requisition ID conservatively."""
    import sqlite3
    import hashlib
    history = folder / "jobs.sqlite3"
    report_file = folder / "report.json"
    if not history.exists() or not report_file.exists():
        return False
    board, job = ref.rsplit("-", 1)
    keys = [hashlib.sha256(json.dumps([board.casefold(), job]).encode()).hexdigest()]
    for item in json.loads(report_file.read_text())["jobs"]:
        if str(item["job"]["id"]) == job:
            keys.append(item["key"])
    with sqlite3.connect(history) as old:
        return any(old.execute("SELECT 1 FROM history WHERE job_key=? AND "
                               "status IN ('Applied manually','Interview','Offer')", (key,)).fetchone()
                   for key in keys)


def stopped(db, folder):
    return (folder / "STOP").exists() or db.execute(
        "SELECT 1 FROM packets WHERE state IN ('reserved','uncertain')").fetchone() is not None


def dispatch(db, folder, ref, config, adapter=hosted):
    """Reserve before the first remote write, even a file upload. Never retry on ambiguity."""
    if (not isinstance(config.get("permitted_boards"), list)
            or config.get("mode") != "approved_dispatch" or config.get("require_packet_approval") is not True
            or ref.rsplit("-", 1)[0] not in config.get("permitted_boards", [])):
        return "disabled"
    limit = config.get("max_daily_submissions", 0)
    if type(limit) is not int or not 1 <= limit <= 20:
        return "disabled"
    row = db.execute("SELECT * FROM packets WHERE ref=?", (ref,)).fetchone()
    if not row or row["state"] != "approved" or stopped(db, folder):
        return "held"
    packet, data, files, url, issues, fp = read_packet(folder, ref)
    if not contact_matches(packet, files, config.get("application_email"), config.get("application_phone")):
        issues.append("Review application contact details")
    with db:
        db.execute("BEGIN IMMEDIATE")
        current = db.execute("SELECT * FROM packets WHERE ref=?", (ref,)).fetchone()
        if current["state"] != "approved" or stopped(db, folder):
            return "held"
        if prior_application(folder, ref) or issues or current["fingerprint"] != fp or current["expires"] <= time.time():
            event(db, ref, "stale", "Packet changed or approval expired")
            return "stale"
        today = day()
        if db.execute("SELECT count(*) FROM attempts WHERE day=?", (today,)).fetchone()[0] >= limit:
            return "limit"
        db.execute("INSERT INTO attempts VALUES(?,?,?)", (ref, today, int(time.time())))
        event(db, ref, "reserved")
    receipt = None
    reason = "No confirmation"
    try:
        with adapter(data, packet["answers"], files, url) as submit:
            if (folder / "STOP").exists() or day() != today or current["expires"] <= time.time():
                reason = "Stopped before submit"
            else:
                receipt = submit()
    except Exception as exc:
        reason = type(exc).__name__
    with db:
        if receipt:
            db.execute("UPDATE packets SET receipt=? WHERE ref=?", (json.dumps(receipt), ref))
            event(db, ref, "submitted")
            return "submitted"
        event(db, ref, "uncertain", reason)
    return "uncertain"


def report(db, folder):
    today = day()
    rows = db.execute("SELECT * FROM packets ORDER BY ref").fetchall()
    attempts = db.execute("SELECT count(*) FROM attempts WHERE day=?", (today,)).fetchone()[0]
    sent = db.execute("SELECT count(*) FROM events WHERE event='submitted' AND day=?", (today,)).fetchone()[0]
    lines = [f"Application report • {today} Central", f"{attempts} attempts • {sent} confirmed today",
             "Queue (all batches)"]
    for row in rows:
        state = row["state"]
        if state in ("review", "approved") and row["expires"] <= time.time():
            state = "expired"
        detail = " ".join(row["detail"].split())
        lines.append(f"{row['batch']} / {row['ref']} / {row['title']} — {state}")
        if detail:
            lines.extend("  - " + issue for issue in detail.split(" | "))
    shortlist = folder / f"shortlist-{today}.json"
    if shortlist.exists():
        batch = json.loads(shortlist.read_text())
        lines.append("Discovery results for review (eligibility unverified)")
        lines.extend(batch["errors"])
        for row in batch["candidates"]:
            job = row["job"]
            lines.append(f"{job['title']} — {job['location']} — {endpoint(*row['ref'].rsplit('-', 1))}")
    lines += ["Feedback offsets (priority points only)", json.dumps(adjustments(folder / "workflow.sqlite3"))]
    return "\n".join(lines)
