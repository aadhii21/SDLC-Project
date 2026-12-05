"""Executes workflow runs in the API process and keeps the WorkflowRun table
in sync with the LangGraph checkpoint.

Lanes: a feature has at most one active run PER LANE (main, design_web,
design_mobile). Each run has its own LangGraph thread, asyncio task and lock,
so the web and mobile design lanes execute, pause and resume independently.

Durability: checkpoints live in PostgreSQL (AsyncPostgresSaver). On startup
`recover()` resumes runs that were mid-node when the process died and
reconciles runs paused at a gate whose approval was decided meanwhile. Node
implementations are idempotent per (run, step), so re-executing an
interrupted node never duplicates versions, Jira issues or Figma pages.
"""
import asyncio
import logging
import uuid
from typing import Dict, List, Optional

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from sqlalchemy import select

from config.settings import settings
from sdlc_platform.db.base import session_scope
from sdlc_platform.db.models import WorkflowRun
from sdlc_platform.services import approvals
from sdlc_platform.services.errors import ConflictError, NotFoundError
from sdlc_platform.services.logs import log_event
from sdlc_platform.workflow import stage_design
from sdlc_platform.workflow.graph import build_graph
from sdlc_platform.workflow.registry import BY_KEY, lane_of, lanes

logger = logging.getLogger(__name__)


def _psycopg_url(url: str) -> str:
    return url.replace("postgresql+psycopg://", "postgresql://", 1)


class WorkflowRunner:
    def __init__(self) -> None:
        self._graph = None
        self._pool = None
        self._tasks: Dict[str, asyncio.Task] = {}
        self._locks: Dict[str, asyncio.Lock] = {}

    async def setup(self, checkpointer=None) -> None:
        if checkpointer is None:
            if settings.workflow_checkpointer == "memory":
                checkpointer = InMemorySaver()
            else:
                from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
                from psycopg.rows import dict_row
                from psycopg_pool import AsyncConnectionPool

                self._pool = AsyncConnectionPool(
                    _psycopg_url(settings.database_url), max_size=10, open=False,
                    kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
                )
                await self._pool.open()
                checkpointer = AsyncPostgresSaver(self._pool)
                await checkpointer.setup()
        self._graph = build_graph().compile(checkpointer=checkpointer)

    async def close(self) -> None:
        for task in list(self._tasks.values()):
            task.cancel()
        if self._pool is not None:
            await self._pool.close()

    @property
    def graph(self):
        if self._graph is None:
            raise RuntimeError("WorkflowRunner.setup() has not been called")
        return self._graph

    @staticmethod
    def _task_key(feature_id: str, lane: str) -> str:
        return f"{feature_id}:{lane}"

    def _lock(self, key: str) -> asyncio.Lock:
        return self._locks.setdefault(key, asyncio.Lock())

    @staticmethod
    def _config(thread_id: str) -> dict:
        return {"configurable": {"thread_id": thread_id}, "recursion_limit": 200}

    # --- public API ------------------------------------------------------------------

    def active_run(self, session, feature_id: str, lane: str = "main") -> Optional[WorkflowRun]:
        return session.scalar(select(WorkflowRun).where(
            WorkflowRun.feature_id == feature_id, WorkflowRun.lane == lane, WorkflowRun.status.in_(("running", "waiting")))
            .order_by(WorkflowRun.created_at.desc()).limit(1))

    async def start(self, feature_id: str, *, start_stage: str = "prd", entry_mode: str = "generate", actor: str,
                    decision: Optional[dict] = None, triggered_by: Optional[str] = None) -> str:
        """Start a new run of `start_stage`'s lane. An existing waiting run of
        that lane is superseded (e.g. an approved artifact was edited and the
        lane restarts from it); other lanes are not touched.

        `decision` seeds entry_mode="revise" (changes_requested | regenerate).
        `triggered_by` makes a hand-off idempotent: if a run with that key
        exists, its id is returned and nothing new is started."""
        if start_stage not in BY_KEY:
            raise NotFoundError(f"unknown stage {start_stage}")
        lane = lane_of(start_stage)
        with session_scope() as session:
            if triggered_by:
                existing = session.scalar(select(WorkflowRun).where(WorkflowRun.feature_id == feature_id,
                                                                    WorkflowRun.triggered_by == triggered_by))
                if existing is not None:
                    return existing.id
            current = self.active_run(session, feature_id, lane)
            if current is not None and current.status == "running":
                raise ConflictError(f"{BY_KEY[start_stage].title} is currently executing a step -- try again when it pauses")
            if current is not None:
                current.status = "superseded"
            run = WorkflowRun(feature_id=feature_id, thread_id=uuid.uuid4().hex, status="running", lane=lane,
                              start_stage=start_stage, current_stage=start_stage, triggered_by=triggered_by)
            session.add(run)
            session.flush()
            log_event(session, feature_id, "workflow.started", f"Run started at {start_stage} ({entry_mode})",
                      actor=actor, run_id=run.id, stage=start_stage)
            run_id, thread_id = run.id, run.thread_id
        payload = {"feature_id": feature_id, "run_id": run_id, "start_stage": start_stage,
                   "entry_mode": entry_mode, "seq": 0, "decision": decision, "retry_target": None, "error": None}
        self._launch(feature_id, lane, run_id, thread_id, payload)
        return run_id

    async def resume(self, feature_id: str, *, kind: str, stage: str, value: Optional[dict] = None) -> str:
        """Resume the run paused on (kind, stage). Validated against the
        persisted waiting_on, so a duplicate/stale request is refused."""
        lane = lane_of(stage)
        with session_scope() as session:
            run = self.active_run(session, feature_id, lane)
            if run is None:
                raise ConflictError("no active workflow run for this feature")
            waiting = run.waiting_on or {}
            if run.status != "waiting" or waiting.get("kind") != kind or waiting.get("stage") != stage:
                raise ConflictError(f"workflow is not waiting for {kind} at '{stage}' (state: {run.status} {waiting})")
            run.status = "running"
            run_id, thread_id = run.id, run.thread_id
        # A falsy resume value is treated by LangGraph as "no resume" and the
        # interrupt fires again -- always send a non-empty payload.
        self._launch(feature_id, lane, run_id, thread_id, Command(resume={"kind": kind, **(value or {})}))
        return run_id

    async def reconcile(self, feature_id: str, lane: Optional[str] = None) -> bool:
        """If a run waits at a gate whose current version is already decided
        in the DB (e.g. the resume call was lost), resume it now. Checks one
        lane, or every lane when `lane` is None."""
        resumed = False
        for name in [lane] if lane else lanes():
            with session_scope() as session:
                run = self.active_run(session, feature_id, name)
                if run is None or run.status != "waiting" or (run.waiting_on or {}).get("kind") != "approval":
                    continue
                stage = run.waiting_on["stage"]
                decided = approvals.decided_for_current(session, approvals.get_artifact(session, feature_id, stage)) is not None
            if decided:
                await self.resume(feature_id, kind="approval", stage=stage)
                resumed = True
        return resumed

    async def recover(self) -> None:
        reset = stage_design.reset_interrupted_renders()
        if reset:
            logger.info("Marked %d interrupted Figma render(s) as failed (retryable)", reset)
        with session_scope() as session:
            interrupted = [(r.feature_id, r.lane, r.id, r.thread_id) for r in session.scalars(
                select(WorkflowRun).where(WorkflowRun.status == "running"))]
            waiting = [(r.feature_id, r.lane) for r in session.scalars(select(WorkflowRun).where(WorkflowRun.status == "waiting"))]
        for feature_id, lane, run_id, thread_id in interrupted:
            logger.info("Recovering interrupted run %s (%s)", run_id, lane)
            with session_scope() as session:
                log_event(session, feature_id, "workflow.recovered", "Resuming run interrupted by a restart", run_id=run_id)
            self._launch(feature_id, lane, run_id, thread_id, None)  # None = continue from the last checkpoint
        for feature_id, lane in waiting:
            try:
                await self.reconcile(feature_id, lane)
            except ConflictError:
                pass

    def _feature_tasks(self, feature_id: str) -> List[asyncio.Task]:
        prefix = f"{feature_id}:"
        return [task for key, task in self._tasks.items() if key.startswith(prefix) and not task.done()]

    async def wait_idle(self, feature_id: str, timeout: float = 120) -> None:
        """Wait until no lane of the feature is executing -- including lanes
        started by other lanes while waiting (e.g. the design hand-off)."""
        async def drain() -> None:
            while tasks := self._feature_tasks(feature_id):
                await asyncio.gather(*(asyncio.shield(t) for t in tasks), return_exceptions=True)

        await asyncio.wait_for(drain(), timeout)

    def is_busy(self, feature_id: str, lane: Optional[str] = None) -> bool:
        if lane is not None:
            task = self._tasks.get(self._task_key(feature_id, lane))
            return task is not None and not task.done()
        return bool(self._feature_tasks(feature_id))

    # --- execution -------------------------------------------------------------------

    def _launch(self, feature_id: str, lane: str, run_id: str, thread_id: str, payload) -> None:
        key = self._task_key(feature_id, lane)
        task = asyncio.create_task(self._execute(key, feature_id, run_id, thread_id, payload), name=f"workflow-{run_id}")
        self._tasks[key] = task
        task.add_done_callback(lambda done, k=key: self._release(k, done))

    def _release(self, key: str, task: asyncio.Task) -> None:
        """Drop bookkeeping for finished runs so memory stays bounded."""
        if self._tasks.get(key) is task:
            del self._tasks[key]
        lock = self._locks.get(key)
        if lock is not None and not lock.locked() and key not in self._tasks:
            del self._locks[key]

    async def _execute(self, key: str, feature_id: str, run_id: str, thread_id: str, payload) -> None:
        config = self._config(thread_id)
        async with self._lock(key):
            error: Optional[str] = None
            try:
                await self.graph.ainvoke(payload, config)
            except Exception as exc:  # nodes handle expected failures; this is a bug/infra failure
                logger.exception("Workflow run %s crashed", run_id)
                error = f"{type(exc).__name__}: {exc}"
            snapshot = await self.graph.aget_state(config)
            waiting_on = None
            for task in snapshot.tasks:
                if task.interrupts:
                    waiting_on = task.interrupts[0].value
                    break
            with session_scope() as session:
                run = session.get(WorkflowRun, run_id)
                if run.status == "superseded":
                    return
                if error:
                    run.status, run.error = "failed", error[:4000]
                    log_event(session, feature_id, "workflow.crashed", error, level="error", run_id=run_id)
                elif waiting_on is not None:
                    run.status, run.waiting_on, run.error = "waiting", waiting_on, None
                    run.current_stage = waiting_on.get("stage", run.current_stage)
                else:
                    run.status, run.waiting_on = "completed", None


runner = WorkflowRunner()
