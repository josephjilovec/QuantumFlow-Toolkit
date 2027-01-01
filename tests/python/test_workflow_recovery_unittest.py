"""Offline interruption regression tests against a reopened SQLite database."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from backend.python.core.entities import TaskStatus, WorkflowStatus
from backend.python.core.exceptions import WorkflowError
from backend.python.repositories.workflow_repository import WorkflowRepository
from backend.python.use_cases.workflow_use_cases import WorkflowUseCases


class WorkerStopped(BaseException):
    """Simulate abrupt worker exit; deliberately bypass Exception handlers."""


class WorkflowRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = str(Path(self.tmp.name) / "workflow.sqlite")
        self.repo = WorkflowRepository(self.path)
        self.addCleanup(self.repo.close)
        self.calls = []
        self.executor = SimpleNamespace(execute=self.execute_task)
        self.use_cases = WorkflowUseCases(self.repo, self.executor, None)
        self.id = self.use_cases.create_workflow("recover me", [
            {"type": "classical", "config": {"operation": "preprocess", "data": [1]}},
            {"type": "classical", "config": {"operation": "preprocess", "data": [2]},
             "dependencies": [0]},
        ])

    def execute_task(self, task):
        self.calls.append(task.id)
        return {"answer": task.id + 1}

    def reopen(self):
        self.repo.close()
        self.repo = WorkflowRepository(self.path)
        self.addCleanup(self.repo.close)
        self.use_cases = WorkflowUseCases(self.repo, self.executor, None)

    def interrupt_checkpoint(self, should_interrupt):
        original = self.repo.update

        def update(workflow):
            if should_interrupt(workflow):
                raise WorkerStopped()
            return original(workflow)

        with patch.object(self.repo, "update", side_effect=update):
            with self.assertRaises(WorkerStopped):
                self.use_cases.execute_workflow(self.id)
        self.reopen()

    def recover(self):
        return self.use_cases.recover_interrupted_workflow(self.id, workers_stopped=True)

    def test_resume_durable_completed_prefix_once(self):
        self.interrupt_checkpoint(lambda w: w.tasks[1].status == TaskStatus.RUNNING)
        self.assertEqual(self.calls, [0])
        checkpoint = self.repo.get_by_id(self.id)
        self.assertEqual(checkpoint.tasks[0].result, {"answer": 1})
        self.assertEqual(checkpoint.tasks[1].status, TaskStatus.PENDING)
        with self.assertRaises(WorkflowError):
            self.use_cases.execute_workflow(self.id)
        with self.assertRaises(WorkflowError):
            self.use_cases.recover_interrupted_workflow(self.id, workers_stopped=False)
        self.assertEqual(self.recover()["status"], "pending")
        with self.assertRaises(WorkflowError):
            self.recover()
        self.reopen()
        final = self.use_cases.execute_workflow(self.id)
        self.assertEqual(self.calls, [0, 1])
        self.assertEqual(final["results"], {0: {"answer": 1}, 1: {"answer": 2}})
        self.assertEqual(final["status"], "completed")
        self.assertEqual(self.repo.get_by_id(self.id).started_at, checkpoint.started_at)
        with self.assertRaises(WorkflowError):
            self.use_cases.execute_workflow(self.id)

    def test_uncertain_task_never_replayed(self):
        def execute(task):
            answer = self.execute_task(task)
            if task.id == 1:
                raise WorkerStopped()
            return answer

        with patch.object(self.executor, "execute", side_effect=execute):
            with self.assertRaises(WorkerStopped):
                self.use_cases.execute_workflow(self.id)
        self.reopen()
        checkpoint = self.repo.get_by_id(self.id)
        self.assertEqual(checkpoint.tasks[1].status, TaskStatus.RUNNING)
        result = self.recover()
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["completed_tasks"], [0])
        self.assertEqual(result["failed_tasks"], [1])
        failed = self.repo.get_by_id(self.id)
        self.assertIn("unknown execution outcome", failed.tasks[1].error)
        self.assertEqual(failed.tasks[0].result, {"answer": 1})
        self.assertIsNotNone(failed.completed_at)
        with self.assertRaises(WorkflowError):
            self.use_cases.execute_workflow(self.id)
        self.assertEqual(self.calls, [0, 1])

    def test_final_checkpoint_reconciles_without_replay(self):
        self.interrupt_checkpoint(lambda w: w.status == WorkflowStatus.COMPLETED)
        self.assertEqual(self.calls, [0, 1])
        self.assertEqual(self.repo.get_by_id(self.id).status, WorkflowStatus.RUNNING)
        self.assertEqual(self.recover()["status"], "completed")
        with self.assertRaises(WorkflowError):
            self.use_cases.execute_workflow(self.id)
        self.assertEqual(self.calls, [0, 1])

    def test_pending_and_terminal_workflows_are_not_recovered(self):
        with self.assertRaises(WorkflowError):
            self.recover()
        self.use_cases.execute_workflow(self.id)
        with self.assertRaises(WorkflowError):
            self.recover()
        self.assertEqual(self.repo.get_by_id(self.id).status, WorkflowStatus.COMPLETED)

    def test_cli_requires_explicit_confirmation_and_reconciles_checkpoint(self):
        from click.testing import CliRunner
        from backend.python.cli import cli

        self.interrupt_checkpoint(lambda w: w.tasks[1].status == TaskStatus.RUNNING)
        runner = CliRunner()
        with patch("backend.python.cli.WorkflowRepository") as repository:
            rejected = runner.invoke(cli, ["recover-workflow", "--id", str(self.id)])
            self.assertNotEqual(rejected.exit_code, 0)
            repository.assert_not_called()
        connection = WorkflowRepository(self.path)
        with patch("backend.python.cli.WorkflowRepository", return_value=connection):
            result = runner.invoke(cli, ["recover-workflow", "--id", str(self.id),
                                         "--confirm-workers-stopped"])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn('"status": "pending"', result.output)
        self.assertEqual(self.repo.get_by_id(self.id).status, WorkflowStatus.PENDING)
        self.assertEqual(self.calls, [0])

    def test_recovery_does_not_execute_tasks_and_claim_still_exclusive(self):
        self.interrupt_checkpoint(lambda w: w.tasks[0].status == TaskStatus.RUNNING)
        self.assertEqual(self.calls, [])
        other = WorkflowRepository(self.path)
        self.addCleanup(other.close)
        self.assertEqual(self.recover()["status"], "pending")
        with self.assertRaises(WorkflowError):
            WorkflowUseCases(other, self.executor, None).recover_interrupted_workflow(
                self.id, workers_stopped=True
            )
        self.use_cases.execute_workflow(self.id)
        self.assertEqual(self.calls, [0, 1])
        with self.assertRaises(WorkflowError):
            WorkflowUseCases(other, self.executor, None).execute_workflow(self.id)


if __name__ == "__main__":
    unittest.main()
