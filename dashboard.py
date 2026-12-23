"""Streamlit review queue. Local actions only."""
import json
import sqlite3
from io import BytesIO

import streamlit as st
from docx import Document

from engine import ROOT

st.set_page_config(page_title="Application review", layout="wide")
st.title("Application review")
mode = st.sidebar.radio("Workspace", ["demo", "live"], index=int(st.query_params.get("workspace") == "live"))
folder = ROOT / "private" / mode
report = folder / "report.json"
if not report.exists():
    st.info("Run engine.py to create this workspace. See README.md for commands.")
    st.stop()
data = json.loads(report.read_text())
st.caption("Keyword coverage only. Check eligibility, source, dates and every excerpt before applying.")
with st.sidebar.expander("Extracted links"):
    for link in data["links"]:
        st.text(link)
query = st.text_input("Search title, company or location").strip().casefold()
states = ["Review", "Shortlisted", "Applied manually", "Interview", "Offer", "Archived"]
for row in data["jobs"]:
    job = row["job"]
    if query not in " ".join(job[k] for k in ("company", "title", "location")).casefold():
        continue
    key = row["key"]
    with st.container(border=True):
        left, right = st.columns([3, 1])
        left.subheader(job["title"])
        left.text(f"{job['company']} · {job['location']}")
        left.text(job["url"])
        right.metric("Coverage", "Unscored" if row["score"] is None else f"{row['score']}%")
        with sqlite3.connect(folder / "jobs.sqlite3") as db:
            history = db.execute("SELECT status, changed FROM history WHERE job_key=? ORDER BY id DESC",
                                 (key,)).fetchall()
            current = history[0][0]
            state = st.selectbox("Tracking status", states, index=states.index(current),
                                 key=f"{mode}-{key}")
            if state != current and st.button("Save status", key="save-" + key):
                db.execute("INSERT INTO history(job_key,status) VALUES (?,?)", (key, state))
                db.commit()
                st.rerun()
        with st.expander("Evidence and history"):
            st.dataframe(row["evidence"])
            st.table([{"Status": status, "UTC": date} for status, date in history])
        excerpts = list(dict.fromkeys(item["excerpt"] for item in row["evidence"] if item["excerpt"]))
        if excerpts:
            doc = Document()
            doc.add_heading(f"{job['title']} — {job['company']}", 1)
            doc.add_paragraph("Review draft • Verify all excerpts and edit before use.")
            doc.add_paragraph("Dear Hiring Team,")
            doc.add_paragraph(f"I am applying for the {job['title']} position at {job['company']}. "
                              "The following highlights from my résumé relate to the role.")
            for line in excerpts:
                doc.add_paragraph(line, style="List Bullet")
            doc.add_paragraph("Thank you for considering my application.")
            buf = BytesIO()
            doc.save(buf)
            st.download_button("Download cover letter draft", buf.getvalue(),
                               f"draft-{key[:10]}.docx", key="draft-" + key)

if mode == "live" and (folder / "workflow.sqlite3").exists():
    from workflow import connect, report, feedback
    ledger = connect(folder)
    st.header("Application queue")
    st.text(report(ledger, folder))
    choices = [r[0] for r in ledger.execute("SELECT ref FROM packets ORDER BY ref")]
    if choices:
        selected = st.selectbox("Record a preference or outcome", choices)
        outcome = st.selectbox("Feedback", ["interested", "skip", "interview", "offer", "declined", "neutral"])
        if st.button("Save feedback"):
            with ledger:
                feedback(ledger, selected, outcome)
            st.success("Saved. The next import will use your updated priorities.")
    if st.button("Pause all submissions"):
        (folder / "STOP").touch()
        st.warning("Dispatch paused.")
    ledger.close()
