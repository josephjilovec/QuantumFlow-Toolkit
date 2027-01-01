"""Reproducible offline recovery demonstration; no provider or credentials."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from backend.python.core.entities import TaskStatus
from backend.python.repositories.workflow_repository import WorkflowRepository
from backend.python.use_cases.workflow_use_cases import WorkflowUseCases


class Interrupted(BaseException):
    pass


def main():
    calls = []

    def execute(task):
        calls.append(task.id)
        return {"mean": sum(task.config["data"]) / len(task.config["data"])}

    with TemporaryDirectory() as tmp:
        path = str(Path(tmp) / "workflow.db")
        repo = WorkflowRepository(path)
        use_cases = WorkflowUseCases(repo, SimpleNamespace(execute=execute), None)
        workflow_id = use_cases.create_workflow("offline recovery demo", [
            {"type": "classical", "config": {"operation": "preprocess", "data": [1, 3]}},
            {"type": "classical", "config": {"operation": "preprocess", "data": [3, 5]},
             "dependencies": [0]},
        ])
        save = repo.update

        def stop_before_second_task(workflow):
            if workflow.tasks[1].status == TaskStatus.RUNNING:
                raise Interrupted()
            save(workflow)

        repo.update = stop_before_second_task
        try:
            use_cases.execute_workflow(workflow_id)
        except Interrupted:
            pass
        finally:
            repo.close()

        repo = WorkflowRepository(path)
        try:
            use_cases = WorkflowUseCases(repo, SimpleNamespace(execute=execute), None)
            before = list(calls)
            recovered = use_cases.recover_interrupted_workflow(workflow_id, workers_stopped=True)
            result = use_cases.execute_workflow(workflow_id)
            assert calls == [0, 1]
            assert result["results"] == {0: {"mean": 2.0}, 1: {"mean": 4.0}}
            print(json.dumps({"calls_before_restart": before, "recovered": recovered,
                              "all_executor_calls": calls, "result": result}, indent=2))
        finally:
            repo.close()


if __name__ == "__main__":
    main()
