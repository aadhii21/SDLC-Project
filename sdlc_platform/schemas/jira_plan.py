"""Editable Jira plan (preview) -- nothing reaches Jira until a version of
this is approved. `item_key` is assigned by the server, never trusted from the
LLM, and is preserved across edits so idempotent creation can recognise a task
it already created."""
from typing import List, Literal

from pydantic import BaseModel, Field

Priority = Literal["Highest", "High", "Medium", "Low", "Lowest"]
Team = Literal["frontend", "backend", "android", "ios", "mobile", "qa", "integration", "design", "devops", "data"]


class JiraEpicItem(BaseModel):
    title: str
    description: str
    priority: Priority = "Medium"
    labels: List[str] = Field(default_factory=list)


class JiraTaskItem(BaseModel):
    item_key: str = Field(default="", description="Leave empty; assigned by the system")
    title: str
    description: str
    scope: List[str] = Field(default_factory=list)
    acceptance_criteria: List[str] = Field(default_factory=list)
    dependencies: List[str] = Field(default_factory=list, description="Titles or item keys of tasks this depends on, or external dependencies")
    priority: Priority = "Medium"
    team: Team
    suggested_assignee: str = Field(default="", description="Leave empty unless the context names a person/accountId")
    issue_type: Literal["Task", "Story", "Sub-task"] = "Task"
    labels: List[str] = Field(default_factory=list)
    references: List[str] = Field(default_factory=list, description="PRD requirement ids (FR-1...) or design references")


class JiraPlan(BaseModel):
    epic: JiraEpicItem
    tasks: List[JiraTaskItem] = Field(default_factory=list)
    rationale: str = Field(default="", description="Why these tasks (and not others) follow from the PRD impact analysis")
    excluded_work: List[str] = Field(default_factory=list, description="Teams/platforms deliberately not given a task, and why")


def normalize_plan(plan: JiraPlan, previous: "JiraPlan | None" = None) -> JiraPlan:
    """Assign stable item keys. Tasks keep an existing key; tasks matching a
    previous task's title inherit its key (so an LLM revision doesn't make
    already-created issues look new); everything else gets the next T<n>."""
    previous_by_title = {t.title.strip().lower(): t.item_key for t in (previous.tasks if previous else []) if t.item_key}
    used = {t.item_key for t in plan.tasks if t.item_key}
    used |= set(previous_by_title.values())
    counter = 1

    def next_key() -> str:
        nonlocal counter
        while f"T{counter}" in used:
            counter += 1
        key = f"T{counter}"
        used.add(key)
        return key

    tasks = []
    seen = set()
    for task in plan.tasks:
        key = task.item_key or previous_by_title.get(task.title.strip().lower()) or next_key()
        if key in seen:  # duplicate key from a manual edit -- never let two tasks share one
            key = next_key()
        seen.add(key)
        tasks.append(task.model_copy(update={"item_key": key}))
    return plan.model_copy(update={"tasks": tasks})
