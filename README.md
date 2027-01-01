# QuantumFlow Toolkit

An experimental toolkit for orchestrating classical processing and quantum-circuit simulation. Stores workflow status/results in SQLite and includes a CLI, HTTP API and React dashboard.

## Quick start (local simulation)

Install Git and Python 3.12. No cloud account, quantum hardware, GPU, or API key is required for the local simulator examples.

```sh
git clone https://github.com/josephjilovec/QuantumFlow-Toolkit.git
cd QuantumFlow-Toolkit
python -m venv .venv
```

Activate: Windows PowerShell `.venv\Scripts\Activate.ps1`; macOS/Linux `source .venv/bin/activate`. Then:

```sh
python -m pip install --upgrade pip
python -m pip install -r backend/python/requirements.txt
python -m backend.python.cli create-workflow --name local-demo --tasks-file examples/local-workflow.json
python -m backend.python.cli run-workflow --id 1
python -m backend.python.cli monitor-workflow --id 1
```

Use the ID printed by create-workflow rather than 1 on subsequent runs. The example calculates a mean and runs three real local simulators (Cirq, Qiskit Aer and PennyLane). Measurement counts should sum to their shot count. Bell-state counts are stochastic; only 00 and 11 are expected.

## API and dashboard

From the repository root with the virtual environment active:

```sh
python -m uvicorn backend.python.api.main:app --host 127.0.0.1 --port 8000
```

Open http://localhost:8000/api/docs for interactive API documentation and http://localhost:8000/api/health for health. In a second terminal, install Node.js 22 or newer LTS, then:

```sh
cd frontend
npm install
npm start
```

Open http://localhost:3000. Use the API docs if a dashboard feature is incomplete. The default database is data/workflows.db. Copy .env.example to .env at the repository root to change the database path, hosts, or CORS configuration; do not commit credentials. The API is for trusted local use only.

## Tests and limitations

Run `python -m pytest` from the root. Tests cover storage, task execution, HTTP workflows and real local simulation. `npm run build` from frontend verifies the dashboard bundle.

Cloud hardware execution, Rust scheduling, Docker and Kubernetes deployment are experimental and not validated by the local tests. Legacy IBMQ cloud execution is explicitly unsupported with the current Qiskit SDK; Cirq and PennyLane cloud adapters are historical/experimental. Cost estimates are illustrative, not provider pricing. Deployment is manual rather than triggered by a documentation or code update. Older prototype tests are preserved in tests/legacy and are not active acceptance tests.

MIT license.

### Execution safety and review
A workflow ID is now single-execution: a conditional SQLite update claims pending work. Running, failed and completed workflows cannot be silently replayed; create a new ID after reviewing the original result. Interrupted runs remain running until a recovery policy is implemented; inspect persistent state rather than blindly retrying. Task results are persisted after each success. Optional scheduler output must preserve every task and its dependencies.

The targeted dependency-light execution-ownership regression suite is `python -m unittest discover -s tests/python -p test_execution_safety_unittest.py -v`. See [engineering audit](docs/ENGINEERING_AUDIT_2026-12-31.md). Older production/deployment claims are historical and do not represent current independent validation.

### Recovering an interrupted workflow (local SQLite)

A worker can stop after writing a running checkpoint. QuantumFlow deliberately
does **not** use elapsed time to assume a worker is dead. First stop and verify
**all workers that could execute the workflow** (including other API or CLI
processes). Back up the database, then inspect the workflow and explicitly
recover it:

```sh
python -m backend.python.cli monitor-workflow --id 1
python -m backend.python.cli recover-workflow --id 1 --confirm-workers-stopped
```

Recovery is a single SQLite transaction; it never invokes the task executor.

- A checkpoint with only completed and pending tasks becomes pending. Run
  `python -m backend.python.cli run-workflow --id 1` to continue; the completed
  results are loaded from storage, and those tasks are not executed again.
- If all tasks have durable completed results, recovery finalizes the workflow.
- A task marked running has an unknown outcome: the worker may have performed
  work but failed to persist its result. Recovery marks the workflow failed,
  preserves completed results and labels the ambiguous task. Do not replay
  until the operator independently reconciles its external outcome.
- Recovery refuses pending or terminal workflows and requires an explicit
  worker-stopped confirmation. Ordinary atomic execution claims still apply.

This is an operator-driven checkpoint recovery mechanism, **not** distributed
worker fencing, automatic timeout takeover, or a guarantee of exactly-once
external effects. The worker-stopped flag is an assertion by the operator, not
proof that a process has exited. Do not use it with any live worker. The
original task outcomes remain available in the SQLite workflow record;
recovery does not rerun or reset completed tasks.

Try a deterministic local interruption (the demo uses a synthetic executor,
not a quantum device):

```sh
python -m examples.interrupted_workflow
python -m unittest discover -s tests/python -p 'test_workflow_recovery_unittest.py' -v
```

Expected demo: before restart, executor calls `[0]`; after recovery,
calls `[0, 1]` and the workflow completes with both persisted results.
