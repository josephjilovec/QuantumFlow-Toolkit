"""
Use cases for workflow management.
Implements application-specific business logic.
"""
from typing import List, Optional
from datetime import datetime
from time import perf_counter
from backend.python.monitor.performance import PerformanceMonitor
from backend.python.core.entities import PerformanceMetrics

from backend.python.core.entities import Workflow, Task, TaskType, WorkflowStatus, TaskStatus
from backend.python.core.exceptions import WorkflowError, ValidationError, TaskExecutionError
from backend.python.core.logging_config import get_logger

logger = get_logger(__name__)


class WorkflowUseCases:
    """Use cases for workflow operations."""
    
    def __init__(self, workflow_repository, task_executor, scheduler):
        """
        Initialize workflow use cases.
        
        Args:
            workflow_repository: Repository for workflow persistence
            task_executor: Executor for task execution
            scheduler: Scheduler for task prioritization
        """
        self.workflow_repository = workflow_repository
        self.task_executor = task_executor
        self.scheduler = scheduler
    
    def create_workflow(self, name: str, tasks: List[dict]) -> int:
        """
        Create a new workflow.
        
        Args:
            name: Workflow name
            tasks: List of task dictionaries
            
        Returns:
            Workflow ID
            
        Raises:
            ValidationError: If workflow data is invalid
            WorkflowError: If workflow creation fails
        """
        try:
            # Validate input
            if not name or not name.strip():
                raise ValidationError("Workflow name cannot be empty")
            
            if not tasks:
                raise ValidationError("Workflow must contain at least one task")
            
            # Convert task dictionaries to Task entities
            task_entities = []
            for i, task_dict in enumerate(tasks):
                try:
                    task_type = TaskType(task_dict.get("type"))
                    config = task_dict.get("config", {})
                    dependencies = task_dict.get("dependencies", [])
                    if not isinstance(config, dict) or not config:
                        raise ValueError("Task config must be a nonempty object")
                    if not isinstance(dependencies, list) or any(type(dep) is not int or dep < 0 or dep >= i for dep in dependencies):
                        raise ValueError("Dependencies must refer to earlier task indices")
                    
                    task = Task(
                        id=i,
                        type=task_type,
                        config=config,
                        dependencies=dependencies
                    )
                    task_entities.append(task)
                except (ValueError, KeyError) as e:
                    raise ValidationError(f"Invalid task at index {i}: {str(e)}")
            
            # Create workflow entity
            workflow = Workflow(
                id=None,
                name=name.strip(),
                tasks=task_entities,
                status=WorkflowStatus.PENDING
            )
            
            # Save to repository
            workflow_id = self.workflow_repository.save(workflow)
            logger.info(f"Created workflow '{name}' with ID {workflow_id}")
            
            return workflow_id
            
        except ValidationError:
            raise
        except Exception as e:
            logger.error(f"Error creating workflow: {str(e)}", exc_info=True)
            raise WorkflowError(f"Failed to create workflow: {str(e)}")
    
    def execute_workflow(self, workflow_id: int) -> dict:
        """
        Execute a workflow.
        
        Args:
            workflow_id: ID of the workflow to execute
            
        Returns:
            Dictionary with execution results
            
        Raises:
            WorkflowError: If workflow execution fails
        """
        claimed = False
        workflow = None
        try:
            # Claim first, then load the current checkpoint: loading before
            # claiming could use a stale snapshot if another worker recovered
            # the workflow in the meantime.
            started_at = datetime.utcnow()
            claimed = self.workflow_repository.claim_pending(workflow_id, started_at)
            if not claimed:
                if not self.workflow_repository.get_by_id(workflow_id):
                    raise WorkflowError(f"Workflow {workflow_id} not found")
                raise WorkflowError("Workflow is not pending; recover an interrupted workflow explicitly")
            workflow = self.workflow_repository.get_by_id(workflow_id)
            if not workflow:
                raise WorkflowError(f"Workflow {workflow_id} disappeared after claim")
            # A recovered pending workflow may have durable completed tasks.
            # Refuse an invalid checkpoint; never silently replay an unknown
            # or failed execution.
            completed_ids = {
                t.id for t in workflow.tasks if t.status == TaskStatus.COMPLETED
            }
            if any(t.status not in (TaskStatus.PENDING, TaskStatus.COMPLETED)
                   for t in workflow.tasks):
                raise WorkflowError("Invalid checkpoint: running or failed task in pending workflow")
            if any(t.status == TaskStatus.COMPLETED and
                   not set(t.dependencies) <= completed_ids for t in workflow.tasks):
                raise WorkflowError("Invalid checkpoint: completed task has incomplete dependency")

            # Schedule tasks if scheduler is available
            if self.scheduler:
                try:
                    prioritized_tasks = self.scheduler.schedule_tasks(
                        workflow.tasks,
                        max_latency=600.0,
                        max_budget=100.0
                    )
                    # Reject incomplete, duplicate, or dependency-violating scheduler output.
                    task_map = {task.id: task for task in workflow.tasks}
                    ids = [t.id for t in prioritized_tasks]
                    if len(ids) != len(task_map) or set(ids) != set(task_map):
                        raise ValueError("Scheduler did not return each task exactly once")
                    seen = set()
                    for task_id in ids:
                        if not set(task_map[task_id].dependencies) <= seen:
                            raise ValueError("Scheduler violated task dependency order")
                        seen.add(task_id)
                    workflow.tasks = [task_map[task_id] for task_id in ids]
                except Exception as e:
                    logger.warning(f"Scheduler failed, using default order: {str(e)}")
            
            # Execute tasks in order
            results = {
                task.id: task.result for task in workflow.tasks
                if task.status == TaskStatus.COMPLETED
            }
            for task in workflow.tasks:
                if task.status == TaskStatus.COMPLETED:
                    continue
                try:
                    # Check dependencies
                    if task.dependencies:
                        for dep_id in task.dependencies:
                            if dep_id not in results:
                                raise TaskExecutionError(
                                    f"Task {task.id} depends on task {dep_id} which has not completed"
                                )
                    
                    # Execute task
                    task.status = TaskStatus.RUNNING
                    task.started_at = datetime.utcnow()
                    self.workflow_repository.update(workflow)
                    
                    start = perf_counter()
                    result = self.task_executor.execute(task)
                    runtime = perf_counter() - start
                    if hasattr(self.workflow_repository, "db_path"):
                        monitor = PerformanceMonitor(str(self.workflow_repository.db_path))
                        try:
                            monitor.track_metrics(PerformanceMetrics(workflow_id=workflow_id, task_id=task.id, runtime=runtime, shots=result.get("shots") if isinstance(result, dict) else None))
                        finally:
                            monitor.close()
                    
                    task.status = TaskStatus.COMPLETED
                    task.result = result
                    task.completed_at = datetime.utcnow()
                    results[task.id] = result
                    self.workflow_repository.update(workflow)
                    
                    logger.info(f"Task {task.id} completed successfully")
                    
                except Exception as e:
                    task.status = TaskStatus.FAILED
                    task.error = str(e)
                    task.completed_at = datetime.utcnow()
                    logger.error(f"Task {task.id} failed: {str(e)}", exc_info=True)
                    raise TaskExecutionError(f"Task {task.id} failed: {str(e)}")
            
            # Update workflow status
            workflow.status = WorkflowStatus.COMPLETED
            workflow.completed_at = datetime.utcnow()
            self.workflow_repository.update(workflow)
            
            return {
                "workflow_id": workflow_id,
                "name": workflow.name,
                "status": workflow.status.value,
                "results": results
            }
            
        except (WorkflowError, TaskExecutionError):
            # Update workflow status to failed
            if claimed and workflow is not None:
                workflow.status = WorkflowStatus.FAILED
                workflow.completed_at = datetime.utcnow()
                self.workflow_repository.update(workflow)
            raise
        except Exception as e:
            logger.error(f"Error executing workflow {workflow_id}: {str(e)}", exc_info=True)
            if claimed and workflow is not None:
                workflow.status = WorkflowStatus.FAILED
                workflow.completed_at = datetime.utcnow()
                self.workflow_repository.update(workflow)
            raise WorkflowError(f"Failed to execute workflow: {str(e)}")
    
    def recover_interrupted_workflow(self, workflow_id: int, *, workers_stopped: bool) -> dict:
        """Recover only with explicit operator confirmation of stopped workers."""
        if workers_stopped is not True:
            raise WorkflowError("Stop and verify all workflow workers before recovery")
        workflow = self.workflow_repository.recover_interrupted(workflow_id, datetime.utcnow())
        if workflow is None:
            raise WorkflowError("Recovery requires an existing running workflow")
        return {
            "workflow_id": workflow.id,
            "status": workflow.status.value,
            "completed_tasks": [t.id for t in workflow.tasks if t.status == TaskStatus.COMPLETED],
            "pending_tasks": [t.id for t in workflow.tasks if t.status == TaskStatus.PENDING],
            "failed_tasks": [t.id for t in workflow.tasks if t.status == TaskStatus.FAILED],
        }

    def get_workflow_status(self, workflow_id: int) -> Optional[dict]:
        """
        Get workflow status.
        
        Args:
            workflow_id: ID of the workflow
            
        Returns:
            Dictionary with workflow status, or None if not found
        """
        try:
            workflow = self.workflow_repository.get_by_id(workflow_id)
            if not workflow:
                return None
            
            return {
                "workflow_id": workflow.id,
                "name": workflow.name,
                "status": workflow.status.value,
                "created_at": workflow.created_at.isoformat() if workflow.created_at else None,
                "started_at": workflow.started_at.isoformat() if workflow.started_at else None,
                "completed_at": workflow.completed_at.isoformat() if workflow.completed_at else None,
                "task_count": len(workflow.tasks),
                "tasks": [
                    {
                        "id": task.id,
                        "type": task.type.value,
                        "status": task.status.value,
                        "error": task.error
                    }
                    for task in workflow.tasks
                ]
            }
        except Exception as e:
            logger.error(f"Error getting workflow status: {str(e)}", exc_info=True)
            return None
    
    def list_workflows(self, limit: int = 100, offset: int = 0) -> List[dict]:
        """
        List workflows.
        
        Args:
            limit: Maximum number of workflows to return
            offset: Number of workflows to skip
            
        Returns:
            List of workflow dictionaries
        """
        try:
            workflows = self.workflow_repository.list(limit=limit, offset=offset)
            return [
                {
                    "workflow_id": w.id,
                    "name": w.name,
                    "status": w.status.value,
                    "created_at": w.created_at.isoformat() if w.created_at else None,
                    "task_count": len(w.tasks)
                }
                for w in workflows
            ]
        except Exception as e:
            logger.error(f"Error listing workflows: {str(e)}", exc_info=True)
            return []

