"""Idempotent Jira creation from an APPROVED Jira plan version.

Duplicate prevention, in order (identical for REST and Atlassian MCP):
  1. jira_issues row with status "created" for (feature, plan item)  -> skip
  2. issue already in Jira carrying the item's idempotency label        -> adopt it
     (covers "Jira created it but our DB write was lost")
  3. otherwise create, then record key/url/parent immediately.

Partial failure keeps every success; a retry only touches what is missing.
Jira is never edited or deleted here -- tasks removed from a later plan
version are reported for manual handling.
"""
import asyncio
import hashlib
import re
from dataclasses import dataclass, field
from typing import List, Optional

from sqlalchemy import select

from ai_agents.jira.assignee_resolver import resolve_assignee
from integrations.jira.transport import IssueDraft, JiraTransport, jira_transport
from sdlc_platform.db.base import session_scope
from sdlc_platform.db.models import ArtifactVersion, Feature, JiraIssue
from sdlc_platform.schemas.jira_plan import JiraPlan
from sdlc_platform.services.errors import IntegrationNotConfiguredError
from sdlc_platform.services.logs import log_event

MAX_PARALLEL_CREATES = 4
_ACCOUNT_ID = re.compile(r"^[0-9a-f]{24}$|^\d+:[0-9a-f-]{36}$")


@dataclass
class JiraCreationResult:
    created: List[str] = field(default_factory=list)
    reused: List[str] = field(default_factory=list)
    failed: List[dict] = field(default_factory=list)
    orphaned: List[str] = field(default_factory=list)

    @property
    def success(self) -> bool:
        return not self.failed


def jira_configured() -> bool:
    return jira_transport().configured


def idempotency_label(feature_id: str, item_key: str) -> str:
    return "sdlc-" + hashlib.sha1(f"{feature_id}:{item_key}".encode()).hexdigest()[:12]


def _section(title: str, items: List[str]) -> str:
    return f"\n{title}:\n" + "\n".join(f"- {i}" for i in items) if items else ""


async def create_issues(feature_id: str, plan_version_id: str, prd_reference: str, actor: str) -> JiraCreationResult:
    transport = jira_transport()
    if not transport.configured:
        raise IntegrationNotConfiguredError(
            "Jira is not configured: run `python -m integrations.mcp.login atlassian` (MCP) or set "
            "JIRA_BASE_URL, JIRA_EMAIL, JIRA_API_TOKEN (REST); JIRA_PROJECT_KEY is required for both")
    with session_scope() as session:
        feature = session.get(Feature, feature_id)
        plan = JiraPlan.model_validate(session.get(ArtifactVersion, plan_version_id).content)
        feature_key = feature.key
        existing = {row.plan_item_key: (row.status, row.issue_key) for row in session.scalars(
            select(JiraIssue).where(JiraIssue.feature_id == feature_id))}

    result = JiraCreationResult()
    plan_keys = {"epic"} | {t.item_key for t in plan.tasks}
    result.orphaned = [k for k, (status, key) in existing.items() if k not in plan_keys and status == "created" and key]

    epic = IssueDraft(
        summary=plan.epic.title, issue_type="Epic", priority=plan.epic.priority,
        description=f"{plan.epic.description}\n\nPRD: {prd_reference}\nPlatform feature: {feature_key}",
        labels=sorted(set(plan.epic.labels + ["sdlc-platform"])),
    )
    epic_key = await _ensure_issue(transport, feature_id, plan_version_id, "epic", epic, result)
    if epic_key is None:
        return result  # children need the epic -- retry will continue from here

    semaphore = asyncio.Semaphore(MAX_PARALLEL_CREATES)

    async def create_task(task) -> None:
        draft = IssueDraft(
            summary=task.title, issue_type=task.issue_type, priority=task.priority, parent_key=epic_key,
            description=(task.description + _section("Scope", task.scope) + _section("Acceptance criteria", task.acceptance_criteria)
                         + _section("Dependencies", task.dependencies) + _section("References", task.references)
                         + f"\n\nTeam: {task.team}\nPRD: {prd_reference}"),
            labels=sorted(set(task.labels + ["sdlc-platform", task.team])),
            assignee_account_id=task.suggested_assignee if _ACCOUNT_ID.match(task.suggested_assignee or "")
            else resolve_assignee(task.team),
        )
        async with semaphore:  # children are independent once the epic exists; bounded for rate limits
            await _ensure_issue(transport, feature_id, plan_version_id, task.item_key, draft, result)

    await asyncio.gather(*(create_task(task) for task in plan.tasks))

    with session_scope() as session:
        log_event(session, feature_id, "jira.creation", (
            f"Jira ({transport.name}): {len(result.created)} created, {len(result.reused)} already existed, "
            f"{len(result.failed)} failed" + (f", {len(result.orphaned)} orphaned (removed from plan; not deleted)"
                                              if result.orphaned else "")),
            stage="jira", level="error" if result.failed else "info", actor=actor,
            data={"failed": result.failed, "orphaned": result.orphaned, "transport": transport.name})
    return result


async def _ensure_issue(transport: JiraTransport, feature_id: str, plan_version_id: str, item_key: str,
                        draft: IssueDraft, result: JiraCreationResult) -> Optional[str]:
    label = idempotency_label(feature_id, item_key)
    idem = f"{feature_id}:{item_key}"
    with session_scope() as session:
        row = session.scalar(select(JiraIssue).where(JiraIssue.idempotency_key == idem).with_for_update())
        if row and row.status == "created" and row.issue_key:
            result.reused.append(row.issue_key)
            return row.issue_key
        if row is None:
            row = JiraIssue(feature_id=feature_id, artifact_version_id=plan_version_id, plan_item_key=item_key,
                            idempotency_key=idem, issue_type=draft.issue_type, summary=draft.summary[:500],
                            status="pending", attempts=0)
            session.add(row)
        row.attempts += 1
        row.artifact_version_id = plan_version_id

    try:
        key, reused, error = await transport.find_by_label(label), True, None
        if key is None:
            draft.labels = sorted(set(draft.labels + [label]))
            (key, error), reused = await transport.create(draft), False
        url = await transport.browse_url(key) if key else None
    except Exception as exc:  # transport outage: record as failed, retry is safe
        key, reused, error, url = None, False, f"{type(exc).__name__}: {exc}"[:800], None

    with session_scope() as session:
        row = session.scalar(select(JiraIssue).where(JiraIssue.idempotency_key == idem))
        if key:
            row.status, row.issue_key, row.issue_url, row.parent_issue_key, row.error = "created", key, url, draft.parent_key, None
            (result.reused if reused else result.created).append(key)
        else:
            row.status, row.error = "failed", error
            result.failed.append({"item": item_key, "summary": draft.summary, "error": error})
    return key
