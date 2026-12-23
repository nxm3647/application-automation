"""Read-only input check. Run with Python 3.11 or newer."""
import sys
from pathlib import Path
if sys.version_info < (3, 11):
    sys.exit("Use Python 3.11 or newer.")
import tomllib

def check(config):
    limit = config.get("max_daily_submissions")
    valid = (config.get("mode") == "research_design" and limit == 0) or (
        config.get("mode") == "approved_dispatch" and type(limit) is int and 1 <= limit <= 20)
    if not valid or config.get("require_packet_approval") is not True:
        raise ValueError("Require packet approval and either research_design (0) or approved_dispatch (1-20).")
    folder = Path(config["resume_dir"]).expanduser()
    if not folder.is_dir():
        raise ValueError(f"Set resume_dir to an existing folder. Cannot access {folder}")
    selected = config.get("resume_file", "")
    candidates = [p for p in folder.iterdir() if not p.name.startswith((".", "~$"))
                  and p.suffix.lower() in {".pdf", ".docx", ".txt"}
                  and not p.is_symlink() and p.is_file()
                  and (not selected or p.name == selected)]
    if len(candidates) != 1:
        raise ValueError(f"{len(candidates)} matching files. Set resume_file to one exact PDF, DOCX or TXT filename.")
    with candidates[0].open("rb") as source:
        if not source.read(1):
            raise ValueError("Selected file is empty.")
    return candidates[0]

def load_config(root, *, local=True):
    config = tomllib.loads((root / "workflow.toml").read_text())
    overrides = root / "workflow.local.toml"
    if local and overrides.exists():
        config.update(tomllib.loads(overrides.read_text()))
    return config


if __name__ == "__main__":
    try:
        print("One readable input found:", check(load_config(Path(__file__).resolve().parent)))
        print("Extraction, link access and job preferences still need verification.")
    except (OSError, KeyError, ValueError, TypeError) as exc:
        sys.exit(f"Input check stopped. {exc}")
