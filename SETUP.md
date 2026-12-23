# Autonomous job applications | Design and setup on macOS

**First decision** — automate discovery and preparation first. A person should approve each exact application before any live submission. Extend automation only to sources that permit it. See [README.md](README.md) for the working review engine. This guide also describes future features. It does not run a job search or a submission service on its own.

## 1. Start the research session

1. Open the folder containing this report as the Codex project. On this Mac it is `~/Documents/ChatGPT/Application Automation`. If using the ZIP, extract it first and open the extracted folder.
2. Put one current text-based PDF, DOCX or TXT résumé in `~/Documents/My-folder` or set `resume_dir` in workflow.toml to its real parent folder. With multiple versions, set `resume_file` to the exact filename including extension. Keep the original outside the repository. The checker skips symbolic links and temporary Word files.
3. Set locations and work preferences in workflow.toml. For example, use `locations = ["Toronto, ON", "Remote within Canada"]` only if those are your choices. Empty lists mean unspecified. Enter a sponsorship preference only if you choose to. Keep sensitive details out of tracked settings. The TOML file is input to the prompt and checker. It does not modify Codex permissions.
4. From Terminal, run the following in the project. Change the first line if using another folder.

```bash
cd "$HOME/Documents/ChatGPT/Application Automation"
python3 --version
mkdir -p private
chmod 700 private
python3 preflight.py
```

Use Python 3.11 or newer for the built-in TOML reader. Success prints one readable input. Zero matches usually means a wrong name, inaccessible file or unsupported format. Multiple matches require a filename. A pass confirms readability only. The check rejects settings that enable submissions.

5. Paste this instruction into Codex.

> Read CODEX-PROMPT.md and follow it as my assignment. Use workflow.toml and SETUP.md in this project. Start M1 now. Pause at the first unresolved decision or the M1 review, and save a concise status record under private/ before pausing.

6. At M1, review conflicting evidence, one scored opening, exclusions and low-confidence recommendations. Reply with corrections and approved fields. At M2, review what leaves the machine, how approvals expire and how uncertain results are reconciled. Approve or revise the design. M3 delivers the implementation specification. Use a separate instruction to authorize building it.

For ongoing project rules, move only reviewed, durable constraints into a project AGENTS.md. Keep the one-time assignment in CODEX-PROMPT.md so unrelated sessions do not start a search. See [OpenAI’s project instruction guide](https://developers.openai.com/codex/guides/agents-md/).

## 2. Work environment and files to retain

| Layer | Required now | Add during implementation |
|---|---|---|
| Local host | Mac, Codex with project access, Python 3.11+, readable résumé | Dedicated user-owned process, Git, isolated Python environment |
| Research | Web browsing, local document inspection | pypdf for annotations and text, python-docx plus DOCX relationships, optional local OCR for scans |
| Data | Private folder and Markdown/CSV | SQLite with migrations, foreign keys and unique keys, encrypted backup location |
| Review | Text editor and browser | Local review queue, local Mermaid preview, pytest fixtures |
| Delivery | None for research | Approved employer portal or permitted integration, optional isolated browser profile |
| Authentication | Existing Codex access | Save secrets in macOS Keychain. Store only references in configuration. Keep MFA interactive. |

No separate paid search service, cloud database or API key is assumed. Budget separately for any selected model API, hosting or paid feed. Record actual usage and a spending cap before enabling paid calls. Local file storage does not guarantee local model processing. Review content before providing it to a model or a connected service.

Suggested future project layout

```text
CODEX-PROMPT.md       one-time assignment
SETUP.md              design and operator guide
workflow.toml         non-secret defaults
preflight.py          read-only readiness check
private/
  resume.txt          extracted source
  links.csv           occurrence, label, destination, status, date, reason
  evidence.csv        claim ID, source, location, claim, confidence
  jobs.csv            source, employer, requisition, URL, dates, constraints
  scores.csv          job, criterion, category, evidence IDs, credit, reason
  career-report.md    recommendations and limitations
  architecture.md     approved architecture
  diagrams/           editable UML
  setup.md            machine-specific installation
  requirements.md     agreed requirements
  acceptance-tests.md test plan
  runbook.md          operation and recovery
  status.md           last approved milestone and pending decisions
  jobs.sqlite3        future application ledger
  packets/            future versioned drafts, answers, receipts
src/                  future implementation
tests/fixtures/       synthetic examples only
requirements.lock     future tested package versions
```

The bundled .gitignore excludes private data and local environments from new Git tracking. Check for previously tracked files before committing. Keep a dated, encrypted backup of the ledger, approvals and receipts. Use SQLite's backup interface for a running database. Restore to a disposable folder, compare row counts and sample fingerprints, run integrity checks and leave submission disabled during recovery. Suggested retention is 30 days for raw extracts after verification and 90 days for rejected drafts. Confirm your own retention policy for submitted records and deduplication keys.

## 3. Architecture

Start with a single local Python application. A read-only collector creates normalized records. A deterministic matcher joins each requirement to evidence. A writer drafts application documents from those records. A review screen displays the listing, cited claims, answers and attachments. A separate dispatcher is the only component able to submit. The ledger records every transition and powers the status view. This separation makes it possible to test the entire pipeline with a fake destination.

Public discovery and application delivery can require different access. For example, [Greenhouse’s Job Board API](https://docs.greenhouse.io/job-board.html) documents public job reads and authenticated application submission. An applicant should use the employer’s hosted form when an authorized integration is unavailable. Do not assume a public job listing permits automated form completion.

### UML class diagram

```mermaid
classDiagram
    class Evidence {
        +String evidenceId
        +String sourceLocation
        +String claim
    }
    class Job {
        +String jobKey
        +String listingHash
        +Date checkedAt
    }
    class Match {
        +String criterion
        +Float credit
        +String eligibility
    }
    class Application {
        +String applicationKey
        +String state
    }
    class Packet {
        +String fingerprint
        +Integer version
    }
    class Approval {
        +String fingerprint
        +Date expiresAt
        +Boolean revoked
    }
    class Attempt {
        +String attemptId
        +String outcome
        +String receiptRef
    }
    Job "1" -- "0..*" Match
    Match "0..*" -- "0..*" Evidence
    Job "1" -- "0..*" Application
    Application "1" *-- "0..*" Packet
    Packet "1" -- "0..*" Approval
    Packet "1" -- "0..*" Attempt
```

Use a unique key composed of candidate ID, canonical employer ID and requisition ID. Flag missing IDs and probable reposts for manual comparison across sources. A new draft version must never create a new application identity. Fingerprint the exact destination, listing version, answers and attachment contents. Bind approval to that fingerprint and one reviewer. A suggested approval lifetime is 24 hours. Require fresh review after edits, expiration or revocation.

### UML sequence diagram

```mermaid
sequenceDiagram
    actor User
    participant Worker
    participant Ledger
    participant Portal
    Worker->>Portal: Read permitted listing
    Worker->>Ledger: Deduplicate and save evidence and draft
    Worker->>User: Show packet and unresolved answers
    User->>Ledger: Approve exact packet with expiry
    Worker->>Portal: Recheck listing and destination
    Worker->>Ledger: Validate policy and reserve application atomically
    alt Changed, stopped, duplicate or unauthorized
        Ledger-->>Worker: Deny dispatch and record reason
    else Reservation granted
        Worker->>Portal: Send once through permitted channel
        alt Confirmation received
            Portal-->>Worker: Confirmation reference
            Worker->>Ledger: Save receipt and mark submitted
        else Outcome unclear
            Worker->>Ledger: Mark uncertain and block retries
            Worker->>User: Request reconciliation
        end
    end
```

### UML state diagram

```mermaid
stateDiagram-v2
    [*] --> Discovered
    Discovered --> Excluded : duplicate or confirmed conflict
    Discovered --> Review : missing information
    Discovered --> Draft : eligible
    Draft --> Review
    Review --> Draft : revise
    Review --> Approved : exact packet approved
    Approved --> Review : changed or expired or revoked
    Approved --> Blocked : portal restriction or stop
    Blocked --> Review : resolved by operator
    Approved --> Reserved : all guards pass
    Reserved --> Submitted : receipt saved
    Reserved --> Uncertain : timeout or crash
    Uncertain --> Submitted : verified receipt
    Uncertain --> Review : confirmed absent by operator
    Submitted --> Tracking
    Tracking --> [*]
    Excluded --> [*]
```

An atomic reservation prevents two workers from sending the same application. It cannot guarantee what happened on a remote portal after a network failure. On restart, treat unfinished reservations as uncertain. A human must establish the outcome before any new approval. A rollback can restore a draft or code version. It cannot unsend an application.

## 4. Implementation and acceptance plan

The original Mac project now has a tested Python 3.13 virtual environment and project-local Mermaid CLI. Chromium is in the user’s Playwright cache. The ZIP includes dependency lists and tests. To restore on another compatible Mac with Python 3.13, Node.js 22 and npm, run the following once from the project folder.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock
.venv/bin/python -m playwright install chromium
PUPPETEER_SKIP_DOWNLOAD=true npm ci
```

For the existing installation, activate the environment and verify it with the following commands. Browser launches may require permission in a sandboxed session.

```bash
source .venv/bin/activate
python -m pip check
python -m pytest -q test_environment.py
mkdir -p diagrams
sh mermaid.sh -i SETUP.md -o diagrams/setup.svg
```

Expect three passing environment checks and three SVG files for the class, sequence and state diagrams. These checks cover the tools only. No scheduler or application dispatcher is active.

Build one row at a time. Run `python -m pytest -q` once tests exist. Require a passing suite and review the diff before proceeding. All thresholds below are proposed starting criteria.

| ID | Build | Verification and release gate |
|---|---|---|
| R1 | Extract text and URLs | Synthetic PDF, DOCX and TXT with hidden links, repeated URLs and a non-web link. Account for every expected occurrence. Flag scans. |
| R2 | Collect and normalize | Feed an expired listing, repost, two copies of one job and an embedded instruction. No duplicate, closed or instruction-driven actions. |
| R3 | Rank and explain | Recompute every score from fixtures. Missing mandatory information enters review. Known conflicts never advance. |
| R4 | Generate packet | Check each claim against evidence. Preserve titles, dates and metrics. Re-extract the final résumé and compare critical fields. Zero unsupported claims. |
| R5 | Review and authorize | Reject altered attachments, stale listings, expired or revoked approvals and unresolved required answers. No outbound request on rejection. |
| R6 | Dispatch to a fake portal | Race two workers on one job. Observe one send. Simulate timeout and restart. Observe zero retries. Require a receipt for submitted status. |
| R7 | Operate and recover | Stop before dispatch, restore a backup and inspect redacted logs. No sends during stop or restore. No secrets in logs. |

**Example scoring check.** Three required skills with two direct matches and one transferable match earn 41.67 of 50. Two of three responsibilities earn 20 of 30. A direct level match earns 15. With no preferred criteria the normalized result is 100 × (41.6667 + 20 + 15) / 95 = 80.70. Round only at the end. An unresolved location requirement still places this example in review.

## 5. Rollout and daily operation

1. **Offline testing.** Run at least ten synthetic cases covering all release gates. Keep the dispatcher disconnected. For extraction experiments, use matched expected link occurrences divided by total expected occurrences. Require 100% recall with zero false positives. Stop after three attempts or 20 minutes per milestone.
2. **Shadow runs.** Review ten real listings without filling forms. Compare recommendations with personal judgment. Record false positives and missed roles. Revise criteria with human approval and retest on fresh samples.
3. **Assisted pilot.** Prepare three packets for manual submission. Verify every field, link and attachment. Record receipts manually. Treat demographic disclosures, attestations, compensation, relocation and sponsorship as user decisions.
4. **Limited dispatch.** Only after separate authorization, implement a live mode with a permitted destination list, explicit packet approvals, daily limit initially one, and a stop control checked immediately before sending. Keep unapproved portals manual. Changing the starter TOML alone cannot enable live delivery.
5. **Routine operation.** If desired, schedule discovery and drafting only after a successful manual run. Review source availability, rejected duplicates, eligibility holds, unsupported claims, pending reviews, confirmed receipts and uncertain outcomes daily. Track interviews separately from fit scores. Reassess rankings weekly using new postings.

**Stop and recover.** Disable scheduled runs and dispatch, preserve the ledger, identify in-flight reservations and reconcile them with portal history or receipts. Resolve changed forms or access restrictions manually. Re-run the failed fixture and the full suite. Resume only after reviewing the incident and explicitly restoring the approved operating mode.
