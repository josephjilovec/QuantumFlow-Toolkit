import json
import pytest
from backend.python.quantum.cirq_backend import CirqBackend
from backend.python.quantum.qiskit_backend import QiskitBackend
from backend.python.quantum.pennylane_backend import PennyLaneBackend

@pytest.mark.parametrize("runner", [CirqBackend().execute_cirq_circuit, QiskitBackend().execute_qiskit_circuit])
def test_actual_local_simulator(runner):
    assert runner({"circuit":"simple_x", "shots":50})["result"] == {"1": 50}
    counts = runner({"circuit":"bell_state", "shots":100})["result"]
    assert set(counts) <= {"00", "11"}
    assert sum(counts.values()) == 100

def test_actual_pennylane():
    result = PennyLaneBackend().execute_pennylane_circuit({"circuit":"simple_variational", "shots":32, "params":[0]})
    assert result["result"] == {"0":32}
    json.dumps(result)

def test_scheduler_keeps_dependencies():
    from backend.python.workflow.scheduler import WorkflowScheduler
    from backend.python.core.entities import Task, TaskType
    tasks = [Task(id=0, type=TaskType.QUANTUM, config={"shots":1000}), Task(id=1, type=TaskType.CLASSICAL, config={"operation":"preprocess"}, dependencies=[0])]
    assert [t.id for t in WorkflowScheduler().schedule_tasks(tasks)] == [0, 1]
