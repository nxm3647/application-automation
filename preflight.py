"""Read-only input check. Run with Python 3.11 or newer."""
import sys
from pathlib import Path
if sys.version_info < (3, 11):
    sys.exit("Use Python 3.11 or newer.")
import tomllib

def check(config):
    if config.get("mode") != "research_design" or config.get("max_daily_submissions") != 0 or config.get("require_packet_approval") is not True:
        raise ValueError("This starter checks research_design mode with zero submissions and required approval only.")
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

if __name__ == "__main__":
    try:
        print("One readable input found:", check(tomllib.loads(Path(__file__).with_name("workflow.toml").read_text())))
        print("Extraction, link access and job preferences still need verification.")
    except (OSError, KeyError, ValueError, TypeError) as exc:
        sys.exit(f"Input check stopped. {exc}")
