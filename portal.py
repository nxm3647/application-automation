"""Greenhouse public schema and an opt-in hosted-form adapter."""
import hashlib
import json
import re
from contextlib import contextmanager
from datetime import datetime, timezone

import requests


def digest(value):
    if not isinstance(value, bytes):
        value = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(value).hexdigest()


def endpoint(board, job):
    if not re.fullmatch(r"[\w-]+", board, re.ASCII) or not re.fullmatch(r"[0-9]+", job):
        raise ValueError("Invalid board or posting ID")
    return f"https://job-boards.greenhouse.io/{board}/jobs/{job}"


def listing(board, job):
    url = endpoint(board, job)
    response = requests.get(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{job}",
                            params={"questions": "true"}, timeout=15, allow_redirects=False)
    if response.status_code != 200:
        raise ValueError(f"Listing unavailable ({response.status_code})")
    data = response.json()
    if str(data["id"]) != job or data["absolute_url"].split("?")[0] != url:
        raise ValueError("Unexpected destination")
    deadline = data.get("application_deadline")
    if deadline and datetime.fromisoformat(deadline) <= datetime.now(timezone.utc):
        raise ValueError("Closed posting")
    if not data["questions"]:
        raise ValueError("Empty form")
    return data


def questions(data):
    return data["questions"] + (data.get("location_questions") or [])


def validate(data, answers, files):
    """One supplied value per required question. Unknown widgets require handoff."""
    issues = []
    used = set()
    for question in questions(data):
        chosen = [field for field in question["fields"]
                  if field["name"] in answers or field["name"] in files]
        if not chosen and not question["required"]:
            continue
        if len(chosen) != 1:
            issues.append(question["label"])
            continue
        field = chosen[0]
        name, kind = field["name"], field["type"]
        used.add(name)
        if kind == "input_file" and name in files:
            continue
        value = answers.get(name)
        if not isinstance(value, str) or not value.strip():
            issues.append(question["label"])
        elif kind == "multi_value_single_select":
            if value not in [option["label"] for option in field["values"]]:
                issues.append(question["label"])
        elif kind not in {"input_text", "textarea"}:
            issues.append("Manual widget: " + question["label"])
    if (set(files) | set(answers)) - used or set(files) & set(answers):
        issues.append("Unrecognized or duplicate fields")
    return issues


def fill(page, data, answers, files, url):
    if page.url != url or page.get_by_role("heading", name=data["title"], exact=True).count() != 1:
        raise ValueError("Destination or heading changed")
    if page.locator('iframe[src*="captcha" i], [data-sitekey]').count():
        raise ValueError("Challenge requires manual review")
    if page.locator("input:checked").count():
        raise ValueError("Unreviewed preselected answer")
    for question in questions(data):
        for field in question["fields"]:
            name = field["name"]
            if name not in answers and name not in files:
                continue
            if not re.fullmatch(r"[a-zA-Z0-9_-]+", name):
                raise ValueError("Unexpected field name")
            widget = page.locator("#" + name)
            if widget.count() != 1:
                raise ValueError("Form changed")
            if name.startswith("question_"):
                labels = page.locator(f'label[for="{name}"]').all_text_contents()
                clean = lambda s: " ".join(s.rstrip(" *").split())
                if len(labels) != 1 or clean(labels[0]) != clean(question["label"]):
                    raise ValueError("Question changed")
            if name in files:
                widget.set_input_files(files[name])
            elif field["type"] == "multi_value_single_select":
                widget.click()
                page.get_by_role("option", name=answers[name], exact=True).click()
            else:
                widget.fill(answers[name])
                if widget.input_value() != answers[name]:
                    raise ValueError("Value changed after fill")
    if page.url != url or page.locator("input:invalid, textarea:invalid, select:invalid").count():
        raise ValueError("Manual form validation needed")


@contextmanager
def hosted(data, answers, files, url):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            page.set_default_timeout(12000)
            page.goto(url, wait_until="domcontentloaded")
            page.get_by_role("heading", name=data["title"], exact=True).wait_for()
            fill(page, data, answers, files, url)

            def submit():
                if page.url != url or page.locator('iframe[src*="captcha" i], [data-sitekey]').count():
                    raise ValueError("Handoff required")
                page.get_by_role("button", name="Submit application", exact=True).click()
                confirmation = page.get_by_role("heading", name=re.compile(
                    r"^(thank you for applying|application submitted|thank you for your application)[.!]?$", re.I))
                confirmation.wait_for(timeout=25000)
                if not page.url.startswith(url.split('/jobs/')[0] + "/") or "/confirmation" not in page.url:
                    return None
                return {"url": page.url.split("?")[0], "heading": confirmation.inner_text()}

            yield submit
        finally:
            browser.close()
