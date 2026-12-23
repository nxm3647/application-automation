"""Offline checks for the application automation project."""
def test_documents(tmp_path):
    from docx import Document
    from jinja2 import Template
    from pydantic import TypeAdapter
    from bs4 import BeautifulSoup
    import sqlite3, tomllib
    title = TypeAdapter(str).validate_python(tomllib.loads('title="Analyst"')['title'])
    html = Template("<h1>{{ title }}</h1>").render(title=title)
    doc = Document()
    doc.add_paragraph(BeautifulSoup(html, "html.parser").h1.text)
    file = tmp_path / "sample.docx"
    doc.save(file)
    with sqlite3.connect(":memory:") as db:
        assert db.execute("select ?", (Document(file).paragraphs[0].text,)).fetchone() == (title,)

def test_browser_pdf():
    from playwright.sync_api import sync_playwright
    from pypdf import PdfReader
    from io import BytesIO
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.set_content("<h1>Analyst</h1>")
        assert "Analyst" in PdfReader(BytesIO(page.pdf())).pages[0].extract_text()
        browser.close()

def test_dashboard():
    from streamlit.testing.v1 import AppTest
    app = AppTest.from_string('import streamlit as st\nst.title("Jobs")').run(timeout=30)
    assert not app.exception and app.title[0].value == "Jobs"
