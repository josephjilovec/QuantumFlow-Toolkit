"""Offline regression tests for execution ownership and scheduler validation."""
import tempfile
import unittest
from pathlib import Path
from datetime import datetime
from types import SimpleNamespace
from backend.python.repositories.workflow_repository import WorkflowRepository
from backend.python.use_cases.workflow_use_cases import WorkflowUseCases
from backend.python.core.exceptions import WorkflowError, TaskExecutionError


class ExecutionSafetyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        path = str(Path(self.tmp.name) / "workflow.sqlite")
        self.repo = WorkflowRepository(path)
        self.other = WorkflowRepository(path)
        self.addCleanup(self.repo.close)
        self.addCleanup(self.other.close)
        self.calls = []
        self.executor = SimpleNamespace(execute=lambda task: self.calls.append(task.id) or {"ok": True})
        self.use_cases = WorkflowUseCases(self.repo, self.executor, None)
        self.id = self.use_cases.create_workflow("test", [
            {"type": "classical", "config": {"operation": "preprocess", "data": [1]}},
            {"type": "classical", "config": {"operation": "preprocess", "data": [2]}, "dependencies": [0]}
        ])

    def test_atomic_claim_two_connections(self):
        self.assertTrue(self.repo.claim_pending(self.id, datetime.utcnow()))
        self.assertFalse(self.other.claim_pending(self.id, datetime.utcnow()))
        with self.assertRaises(WorkflowError):
            WorkflowUseCases(self.other, self.executor, None).execute_workflow(self.id)
        self.assertEqual(self.repo.get_by_id(self.id).status.value, "running")
        self.assertEqual(self.calls, [])

    def test_completed_not_replayed_or_marked_failed(self):
        self.use_cases.execute_workflow(self.id)
        with self.assertRaises(WorkflowError):
            self.use_cases.execute_workflow(self.id)
        self.assertEqual(self.calls, [0, 1])
        self.assertEqual(self.repo.get_by_id(self.id).status.value, "completed")

    def test_invalid_scheduler_order_falls_back(self):
        self.use_cases.scheduler = SimpleNamespace(schedule_tasks=lambda tasks, **kwargs: list(reversed(tasks)))
        self.use_cases.execute_workflow(self.id)
        self.assertEqual(self.calls, [0, 1])

    def test_incomplete_schedule_falls_back(self):
        self.use_cases.scheduler = SimpleNamespace(schedule_tasks=lambda tasks, **kwargs: tasks[:1])
        self.use_cases.execute_workflow(self.id)
        self.assertEqual(self.calls, [0, 1])

    def test_failed_workflow_persists_end_time(self):
        def fail(task):
            raise RuntimeError("synthetic")
        self.executor.execute = fail
        with self.assertRaises(TaskExecutionError):
            self.use_cases.execute_workflow(self.id)
        workflow = self.repo.get_by_id(self.id)
        self.assertEqual(workflow.status.value, "failed")
        self.assertEqual(workflow.tasks[0].status.value, "failed")
        self.assertIsNotNone(workflow.completed_at)


if __name__ == "__main__":
    unittest.main()
