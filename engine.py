"""Local résumé matching and review. No submission or credential handling."""
import argparse
import hashlib
import json
import re
import sqlite3
import tomllib
from html import unescape
from pathlib import Path

import requests
from bs4 import BeautifulSoup
from docx import Document
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, StringConstraints
from pypdf import PdfReader
from typing import Annotated

from preflight import check

ROOT = Path(__file__).resolve().parent
WEIGHTS = {"required": 50, "responsibilities": 30, "experience": 15, "preferred": 5}
Term = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class Job(BaseModel):
    model_config = ConfigDict(extra="forbid")
    company: Term
    id: Term
    title: Term
    url: HttpUrl
    location: str = ""
    active: bool = True
    required: list[Term] = Field(default_factory=list)
    responsibilities: list[Term] = Field(default_factory=list)
    experience: list[Term] = Field(default_factory=list)
    preferred: list[Term] = Field(default_factory=list)

    @property
    def key(self):
        identity = [self.company.casefold(), self.id.casefold()]
        return hashlib.sha256(json.dumps(identity).encode()).hexdigest()


def extract(path):
    links = []
    match path.suffix.lower():
        case ".txt":
            text = path.read_text(encoding="utf-8-sig")
        case ".pdf":
            pages = []
            for page in PdfReader(path).pages:
                pages.append(page.extract_text() or "")
                for ref in page.get("/Annots") or []:
                    action = ref.get_object().get("/A")
                    if action and (uri := action.get_object().get("/URI")):
                        links.append(str(uri))
            text = "\n".join(pages)
        case ".docx":
            doc = Document(path)
            parts = [doc.part] + [r.target_part for r in doc.part.rels.values()
                                  if r.reltype in (RT.HEADER, RT.FOOTER)]
            lines = []
            for part in parts:
                links.extend(r.target_ref for r in part.rels.values() if r.reltype == RT.HYPERLINK)
                for paragraph in part.element.xpath(".//w:p"):
                    lines.append("".join(paragraph.xpath(".//w:t/text()")))
            text = "\n".join(lines)
        case _:
            raise ValueError("Expected TXT, DOCX or PDF")
    if not text.strip():
        raise ValueError("No résumé text found. Check scan or OCR quality.")
    links.extend(u.rstrip(".,);") for u in re.findall(r"(?:https?://|www\.)\S+", text, re.I))
    return text, list(dict.fromkeys(links))


def contains(text, term):
    return re.search(r"(?<!\w)" + re.escape(term) + r"(?!\w)", text, re.I) is not None


def greenhouse(board, vocabulary):
    """Fetch public listings only. Mentions are provisional, not verified requirements."""
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", board):
        raise ValueError("Expected a Greenhouse board token")
    response = requests.get(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs",
                            params={"content": "true"}, timeout=20, allow_redirects=False)
    response.raise_for_status()
    if response.status_code != 200:
        raise ValueError("Unexpected board response")
    for entry in response.json()["jobs"]:
        body = BeautifulSoup(unescape(entry["content"]), "html.parser").get_text(" ", strip=True)
        yield Job(company=board, id=str(entry["id"]), title=entry["title"],
                  url=entry["absolute_url"], location=entry["location"]["name"],
                  required=[v for v in vocabulary if contains(body, v)])


def score(job, text):
    evidence = []
    total = weight = 0
    for group, points in WEIGHTS.items():
        terms = list(dict.fromkeys(t.casefold() for t in getattr(job, group)))
        if not terms:
            continue
        hits = 0
        for term in terms:
            line = next((s.strip() for s in text.splitlines() if contains(s, term)), "")
            evidence.append({"category": group, "term": term, "excerpt": line})
            hits += bool(line)
        total += points * hits / len(terms)
        weight += points
    return (round(100 * total / weight, 2) if weight else None), evidence


def run(resume, jobs, output, excluded=()):
    text, links = extract(resume)
    output.mkdir(mode=0o700, parents=True, exist_ok=True)
    excluded = {name.casefold() for name in excluded}
    records = {}
    for job in jobs:
        if job.key in records and records[job.key] != job:
            raise ValueError(f"Conflicting listings for {job.company} {job.id}")
        records[job.key] = job
    rows = []
    for job in records.values():
        if not job.active or job.company.casefold() in excluded:
            continue
        points, evidence = score(job, text)
        rows.append(dict(key=job.key, job=job.model_dump(mode="json"), score=points,
                         evidence=evidence))
    rows.sort(key=lambda r: -1 if r["score"] is None else r["score"], reverse=True)
    report = {"links": links, "jobs": rows}
    with sqlite3.connect(output / "jobs.sqlite3") as db:
        db.execute("""CREATE TABLE IF NOT EXISTS history (
            id INTEGER PRIMARY KEY, job_key TEXT NOT NULL, status TEXT NOT NULL,
            changed TEXT DEFAULT CURRENT_TIMESTAMP)""")
        for row in rows:
            db.execute("""INSERT INTO history(job_key,status) SELECT ?, 'Review'
                          WHERE NOT EXISTS (SELECT 1 FROM history WHERE job_key=?)""",
                       (row["key"], row["key"]))
    (output / "resume.txt").write_text(text)
    temporary = output / "report.json.tmp"
    temporary.write_text(json.dumps(report, indent=2, ensure_ascii=False))
    temporary.replace(output / "report.json")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--demo", action="store_true")
    source.add_argument("--jobs", type=Path)
    source.add_argument("--board", help="Approved Greenhouse board token")
    args = parser.parse_args()
    config = tomllib.loads((ROOT / "workflow.toml").read_text())
    overrides = ROOT / "workflow.local.toml"
    if overrides.exists() and not args.demo:
        config.update(tomllib.loads(overrides.read_text()))
    if args.demo:
        config.update(resume_dir=str(ROOT / "examples"), resume_file="resume.txt")
        args.jobs = ROOT / "examples/jobs.json"
    resume = check(config)
    if args.board:
        if args.board not in config["approved_sources"] or not config.get("skills"):
            parser.error("Set approved_sources and skills in workflow.local.toml first")
        jobs = greenhouse(args.board, config["skills"])
    else:
        jobs = [Job.model_validate(item) for item in json.loads(args.jobs.read_text())]
    folder = ROOT / "private" / ("demo" if args.demo else "live")
    report = run(resume, jobs, folder, config["excluded_employers"])
    print(f"{len(report['jobs'])} jobs for review in {folder}. Zero submissions.")


if __name__ == "__main__":
    main()
