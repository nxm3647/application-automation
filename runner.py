"""Local bridge for the Codex Gmail connector. See OPERATIONS.md."""
import argparse
import json
import os
import time
from pathlib import Path
from datetime import datetime
from portal import endpoint, questions
from workflow import ZONE

from engine import ROOT
from preflight import load_config
from workflow import (connect, day, decision, dispatch, event, feedback, read_packet,
                      report, stage, stopped)


def enqueue(db, folder, key, subject, body, attachments=()):
    out = folder / "outbox"
    out.mkdir(exist_ok=True)
    target = out / (key + ".json")
    if db.execute("SELECT 1 FROM mail WHERE key=?", (key,)).fetchone():
        return
    target.write_text(json.dumps(dict(to="me", subject=subject, body=body,
                                      attachments=list(attachments)), indent=2))
    print(target)


def confirmations(db, folder, config):
    """Replay verified events until Gmail delivery is acknowledged, once per posting."""
    cutoff = config.get("confirmation_after_event")
    if cutoff is None:
        return
    if not config.get("application_email") or config["application_email"] != config.get("review_account"):
        raise ValueError("Check the receipt mailbox before sending")
    rows = db.execute("""
        SELECT p.ref,p.title,p.batch,min(e.at) AS confirmed
        FROM packets p JOIN events e ON p.ref=e.ref
        WHERE p.state='submitted' AND e.event='submitted'
          AND length(trim(p.receipt))>0 AND e.rowid>?
        GROUP BY p.ref ORDER BY confirmed""", (cutoff,))
    for row in rows:
        ref = row["ref"]
        board, job = ref.rsplit("-", 1)
        stamp = datetime.fromtimestamp(row["confirmed"], ZONE).strftime("%Y-%m-%d %H:%M %Z")
        enqueue(db, folder, "confirmation-" + ref,
                "Application submitted [" + ref + "]",
                f"Your application tracker recorded a confirmed submission.\n\n"
                f"Position: {row['title']}\nEmployer board: {board}\n"
                f"Posting: {endpoint(board, job)}\nBatch: {row['batch']}\n"
                f"Confirmed: {stamp}\n\nThis is a tracker notification. "
                "The employer may send a separate acknowledgment.")


def prepare(db, folder, address=None, phone=None):
    for path in sorted((folder / "packets").glob("*/packet.json")):
        ref = path.parent.name
        try:
            state = stage(db, folder, ref, address, phone)
            if state != "review":
                continue
            packet, data, files, url, issues, fp = read_packet(folder, ref)
            row = db.execute("SELECT * FROM packets WHERE ref=?", (ref,)).fetchone()
            if issues or row["fingerprint"] != fp:
                continue
            token = row["token"]
            labeled = {q["label"]: packet["answers"][f["name"]]
                       for q in questions(data) for f in q["fields"] if f["name"] in packet["answers"]}
            body = (f"{data['title']}\n{url}\nPacket {fp}\n"
                    f"Exact form answers by label: {json.dumps(labeled, ensure_ascii=False)}\n{json.dumps(packet['answers'])}\n"
                    f"Files: {json.dumps(packet['files'])}\n"
                    "Review every answer and attachment. Approval authorizes ONE application. "
                    "Send yourself a new plain-text email with subject 'Application decision' "
                    "and just one of these lines within 24 hours. Do not quote this email.\n"
                    f"APPROVE {token}\nREJECT {token}")
            enqueue(db, folder, "review-" + token, "Application review " + ref, body,
                    [str(path.parent / f["name"]) for f in files.values()])
        except Exception as error:
            print(f"{ref} held: {type(error).__name__}")
            with db:
                db.execute("UPDATE packets SET state='stale', detail='Listing or file check failed', "
                           "expires=0 WHERE ref=? AND state IN ('review','approved')", (ref,))


def accept(db, account, envelope):
    # Read these fields from Gmail's API metadata, never from message text or forwarded headers.
    if (not account or envelope["account"] != account or envelope["from"] != account
            or envelope["to"] != [account] or envelope["subject"] != "Application decision"
            or "SENT" not in envelope["labels"] or "DRAFT" in envelope["labels"]):
        raise ValueError("Unauthenticated decision")
    if db.execute("SELECT 1 FROM decisions WHERE message=?", (envelope["id"],)).fetchone():
        return
    body = envelope["body"].strip()
    key = "review-" + body.split(" ")[-1]
    notice = db.execute("SELECT created FROM mail WHERE key=?", (key,)).fetchone()
    if not notice or notice["created"] > envelope["timestamp"]:
        raise ValueError("Missing prior review delivery")
    decision(db, envelope["id"], envelope["timestamp"], body)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["confirmations", "prepare", "inbox", "dispatch", "report", "sent",
                                           "status", "feedback", "stop", "resolve"])
    parser.add_argument("args", nargs="*")
    args = parser.parse_args()
    folder = ROOT / "private/live"
    db = connect(folder)
    config = load_config(ROOT)
    if args.action == "prepare":
        prepare(db, folder, config.get("application_email"), config.get("application_phone"))
    elif args.action == "inbox":
        for path in sorted((folder / "inbox").glob("*.json")):
            try:
                accept(db, config.get("review_account"), json.loads(path.read_text()))
            except (ValueError, KeyError, TypeError) as exc:
                print(path.name, "ignored", type(exc).__name__)
    elif args.action == "sent":
        key, message = args.args
        if not message or Path(key).name != key or not (folder / "outbox" / (key + ".json")).is_file():
            parser.error("Expected an existing notice key and Gmail id")
        with db:
            db.execute("INSERT OR IGNORE INTO mail VALUES(?,?,?)", (key, message, int(time.time())))
    elif args.action == "dispatch":
        if stopped(db, folder):
            print("Dispatch paused. Check STOP and unresolved attempts.")
            return
        for row in db.execute("SELECT ref FROM packets WHERE state='approved' ORDER BY expires").fetchall():
            try:
                result = dispatch(db, folder, row["ref"], config)
                print(row["ref"], result)
                if result in ("uncertain", "limit"):
                    break
            except Exception as exc:
                print(row["ref"], "held", type(exc).__name__)
                break
    elif args.action == "report":
        text = report(db, folder)
        (folder / f"{day()}.txt").write_text(text)
        enqueue(db, folder, "report-" + day(), "Application report " + day(), text)
    elif args.action == "feedback":
        with db:
            feedback(db, *args.args)
    elif args.action == "stop":
        (folder / "STOP").touch()
    elif args.action == "resolve":
        ref, outcome, evidence = args.args
        with db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT state FROM packets WHERE ref=?", (ref,)).fetchone()
            if (not row or row["state"] not in ("reserved", "uncertain")
                    or outcome not in ("submitted", "manual") or not evidence.strip()):
                parser.error("Confirm receipt or manual handoff with evidence")
            db.execute("UPDATE packets SET receipt=? WHERE ref=?", (evidence, ref))
            event(db, ref, outcome)
    elif args.action == "status":
        print(report(db, folder))
    if args.action in ("dispatch", "resolve", "confirmations"):
        confirmations(db, folder, config)


if __name__ == "__main__":
    main()
