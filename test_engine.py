import sqlite3

import pytest
from docx import Document
from streamlit.testing.v1 import AppTest

import engine
from engine import Job, extract, greenhouse, run, score


def sample(**fields):
    return Job(company="Example", id="1", title="Analyst", url="https://example.org", **fields)


def test_weighting():
    job = sample(required=["SQL", "sql", "Java"], preferred=["C++"])
    points, evidence = score(job, "SQL JavaScript C++")
    assert points == 54.55 and len(evidence) == 3
    assert not evidence[1]["excerpt"]
    assert score(sample(), "") == (None, [])


def test_document(tmp_path):
    doc = Document()
    doc.sections[0].header.paragraphs[0].text = "Example"
    doc.add_table(rows=1, cols=1).cell(0, 0).text = "https://example.org"
    path = tmp_path / "test.docx"
    doc.save(path)
    text, links = extract(path)
    assert "Example" in text and links == ["https://example.org"]


def test_history_and_filters(tmp_path):
    path = engine.ROOT / "examples/resume.txt"
    job = sample()
    assert not run(path, [sample(active=False)], tmp_path)["jobs"]
    assert not run(path, [job], tmp_path, ["example"])["jobs"]
    with pytest.raises(ValueError):
        run(path, [job, sample(active=False)], tmp_path)
    assert len(run(path, [job, job], tmp_path)["jobs"]) == 1
    run(path, [job], tmp_path)
    with sqlite3.connect(tmp_path / "jobs.sqlite3") as db:
        assert db.execute("SELECT status FROM history").fetchall() == [("Review",)]


def test_board(monkeypatch):
    class Response:
        status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            return {"jobs": [{"id": 4, "title": "Analyst", "content": "&lt;p&gt;SQL&lt;/p&gt;",
                              "absolute_url": "https://example.org", "location": {"name": "US"}}]}

    monkeypatch.setattr(engine.requests, "get", lambda *a, **kw: Response())
    assert next(greenhouse("example", ["SQL", "Docker"])).required == ["SQL"]
    with pytest.raises(ValueError):
        list(greenhouse("../other", ["SQL"]))


def test_review(tmp_path, monkeypatch):
    root = engine.ROOT
    run(root / "examples/resume.txt", [sample(required=["Python"])], tmp_path / "private/demo")
    monkeypatch.setattr(engine, "ROOT", tmp_path)
    app = AppTest.from_file(str(root / "dashboard.py")).run(timeout=60)
    assert not app.exception and app.metric[0].value == "100.0%"
    app.selectbox[0].select("Shortlisted").run()
    app.button[0].click().run()
    assert not app.exception and app.selectbox[0].value == "Shortlisted"
    with sqlite3.connect(tmp_path / "private/demo/jobs.sqlite3") as db:
        assert db.execute("SELECT status FROM history ORDER BY id").fetchall() == [
            ("Review",), ("Shortlisted",)]
