"""Local feedback memory. Small ranking changes only, never eligibility changes."""
import re
import sqlite3


def topic(title):
    words = re.findall(r"[a-z]+", title.lower())
    return next((word for word in words if word in
                 {"backend", "frontend", "data", "analytics", "developer", "software", "security"}), None)


def adjustments(path):
    if not path.is_file():
        return {}
    with sqlite3.connect(path) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='feedback'").fetchone():
            return {}
        rows = db.execute("SELECT category, sum(value), count(*) FROM feedback GROUP BY category")
        return {key: round(5 * total / (count + 5), 2) for key, total, count in rows if key}


def prioritize(rows, path):
    offsets = adjustments(path)
    for row in rows:
        base = row["score"]
        row["priority"] = None if base is None else round(
            base + offsets.get(topic(row["job"]["title"]), 0), 2)
    rows.sort(key=lambda r: (r["priority"] is not None, r["priority"]), reverse=True)
