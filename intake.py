"""Daily discovery. Cache ranked public opportunities separately from approved packets."""
import json
import re

from engine import ROOT, extract, greenhouse, score
from learning import prioritize
from preflight import check, load_config
from workflow import day, prior_application


def discover(folder, config, source=greenhouse):
    target = folder / ("shortlist-" + day() + ".json")
    if target.exists():
        return json.loads(target.read_text())
    text, _ = extract(check(config))
    rows, errors, seen = [], [], set()
    excluded = {name.casefold() for name in config["excluded_employers"]}
    for board in config.get("approved_sources", []):
        if board.casefold() in excluded:
            continue
        try:
            for job in source(board, config["skills"]):
                ref = f"{board}-{job.id}"
                if (ref in seen or (folder / "packets" / ref).exists()
                        or not re.search(config["title_pattern"], job.title, re.I)
                        or re.search(config["exclude_pattern"], job.title, re.I)
                        or prior_application(folder, ref)):
                    continue
                seen.add(ref)
                coverage, evidence = score(job, text)
                rows.append(dict(ref=ref, job=job.model_dump(mode="json"),
                                 score=coverage, evidence=evidence))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            errors.append(f"{board}: {type(exc).__name__}")
    prioritize(rows, folder / "workflow.sqlite3")
    for row in rows:
        job = row["job"]
        local = config.get("candidate", {}).get("preferred_city")
        if row["priority"] is not None:
            if local and local.casefold() in job["location"].casefold():
                row["priority"] += 8
            if re.search(r"new grad|graduate|entry.level|university|early career", job["title"], re.I):
                row["priority"] += 10
    rows.sort(key=lambda r: (r["priority"] is not None, r["priority"]), reverse=True)
    result = {"day": day(), "errors": errors, "candidates": rows[:20]}
    if not errors or rows:
        folder.mkdir(mode=0o700, exist_ok=True, parents=True)
        target.write_text(json.dumps(result, indent=2))
    return result


if __name__ == "__main__":
    result = discover(ROOT / "private/live", load_config(ROOT))
    print(len(result["candidates"]), "provisional leads", result["errors"])
