# Engineering audit — first repair cycle (2026-12-31)

Baseline main: b37988974d43c11b56ce8e41179ebd09e3c3d420. Code and tracked text inventory inspected; this is internal, partial verification, not independent validation.

## Architecture and feature register
CLI and FastAPI routes call WorkflowUseCases, which loads Workflow/Task entities, uses a scheduler and TaskExecutor, and persists JSON task records plus performance metrics via SQLite. React calls the API. Classical execution and workflow persistence are implemented; ownership/dependency behavior verified with a synthetic executor and real SQLite. Simulator adapters, API/dashboard, monitoring and CLI are implemented but not runtime verified in this cycle. Cloud hardware, Rust integration and deployment manifests are experimental.

| Priority | Finding | Action / state |
|---|---|---|
| P0 | Every invocation previously wrote running, including concurrent or terminal IDs | Atomic pending-only conditional update; tested competing independent connections and completed replay |
| P1 | Scheduler could drop tasks or violate dependencies | Validate complete unique ordered IDs; tested incomplete and reverse order |
| P1 | Task success persisted only at next state update; failures lacked terminal time | Persist each success and failed timestamp; tested failure |
| P1 | Interrupted claim can leave running state | Fail closed; no automatic replay; explicit recovery design outstanding |
| P1 | Trusted-local API has no validated auth / resource limits for public use | Keep local; security review needed before remote access |
| P2 | Simulator pin/install, frontend build and Rust/containers unverified | CI and reviewer must run clean install and exact demo |
| P2 | No frontend lockfile and historical production-readiness claims | Lock verified dependency graph; qualify historical claims |

## Tests and evidence
Executed locally on Python 3.12.16: python -m unittest discover -s tests/python -p test_execution_safety_unittest.py -v — 5 tests passed. Uses real SQLite, synthetic task results, no paid services. Deprecation warnings exist for naive UTC timestamps. Full pytest, quantum libraries and Node package graph were not available/installed here; no full-suite, simulation, build, deployment or performance result is claimed.

## Independent reviewer plan
Fresh Python venv; install backend/python/requirements.txt; run pytest; run the example in README with a disposable database. Verify X and Bell counts, PennyLane normalization, allowed shot/seed inputs and statistical tolerance. Run npm install/build; compare API and dashboard error states. Inspect process-kill and recovery behavior; confirm deployment restrictions. Test cloud/Rust separately or leave explicitly experimental.

Proposed next release: 1.1.0-alpha.1, after acceptance gates. Scorecard: execution ownership PASS (targeted); scheduler invariants PASS (targeted); failure metadata PASS (targeted); full simulator/API/frontend reproduction UNVERIFIED; security and independent review OPEN. No release published or endorsement claimed.
