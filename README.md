# Application Automation

A local job research and review engine for one candidate. Import openings, compare terms with résumé excerpts, download Word cover letter drafts and record progress in SQLite. The demo is offline. See [Approval and dispatch operations](OPERATIONS.md) for the opt-in Greenhouse adapter, Gmail review, daily limits and feedback.

## Run the demo

Use Python 3.13. The original Mac workspace already has the virtual environment.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.lock
python engine.py --demo
streamlit run dashboard.py --server.address 127.0.0.1 --browser.gatherUsageStats false
```

Select **demo** to see two fictional roles. Search by title or location, open the evidence and change a status. Saving a status records a local event only. Stop the server with Ctrl+C.

## Use your own information

Keep the résumé outside the repository. Create an ignored file named `workflow.local.toml` with your own settings. The engine uses these overrides for real runs.

```toml
resume_dir = "~/Documents/My-folder"
resume_file = "resume.pdf"
excluded_employers = []
approved_sources = ["example"]
skills = ["Python", "SQL", "Tableau"]
```

* For curated roles, copy [the example](examples/jobs.json) to `private/jobs.json` after running the demo. Replace the examples with real jobs. Use short phrases in required, responsibilities, experience and preferred. Set active to false for a closed listing. Run `python engine.py --jobs private/jobs.json`.
* For discovery, replace example with an employer's public Greenhouse board token and run `python engine.py --board example` with that token. Only the board token goes to Greenhouse. Skill matching runs locally. The company field is the board token. All recognized mentions share one category, including optional skills. Verify the requirements manually.
* Select **live** in the dashboard for the latest real import. Refresh after each import. Each run replaces the displayed batch and keeps status history by company and job ID. Use consistent IDs across sources. Keep separate project folders for different candidates.

Each score is the weighted percentage of literal term matches (50/30/15/5 respectively), normalized over supplied categories. No criteria means unscored. Matches may include negated statements. A high score does not establish eligibility. Links are inventoried, never opened automatically. The matching CLI does not infer transferable skills or work authorization. Dispatch is separate and requires verified, prepared files.

## Verify and maintain

```sh
python -m playwright install chromium
python -m pytest -q
```

The tests use synthetic inputs and a simulated job board. See [setup and UML](SETUP.md) for the design roadmap and optional diagram tools. [Codex workflow](CODEX-PROMPT.md) describes a separate research assignment. Its review gates and proposed future functionality are independent of the local CLI.

Protect the local private directory and downloaded drafts. Never commit candidate records, secrets, or session data. Git ignores are a convenience, not encryption.
