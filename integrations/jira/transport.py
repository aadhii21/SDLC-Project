"""Jira transports: the same two operations over REST or the Atlassian MCP.

The workflow only needs (1) "is there already an issue with this
idempotency label?" and (2) "create this issue". Everything else --
duplicate prevention, partial-failure retry, recording keys -- lives in
sdlc_platform/services/jira_service.py and is transport-independent.
"""
import asyncio
import re
from dataclasses import dataclass, field
from typing import List, Optional, Protocol, Tuple
from urllib.parse import urlparse

from ai_agents.jira import client as jira_client
from ai_agents.jira.mapper import text_to_adf
from config.settings import settings
from integrations.mcp.client import MCPError, extract_json, get_mcp_client

RATE_LIMIT_RETRIES = 3
_ISSUE_KEY = re.compile(r"\b[A-Z][A-Z0-9]+-\d+\b")


@dataclass
class IssueDraft:
    summary: str
    description: str           # plain text / Markdown
    issue_type: str            # Epic | Task | Story | Sub-task
    priority: str = "Medium"
    labels: List[str] = field(default_factory=list)
    parent_key: Optional[str] = None
    assignee_account_id: Optional[str] = None


CreateResult = Tuple[Optional[str], Optional[str]]  # (issue key, error)


class JiraTransport(Protocol):
    name: str

    @property
    def configured(self) -> bool: ...
    async def find_by_label(self, label: str) -> Optional[str]: ...
    async def create(self, draft: IssueDraft) -> CreateResult: ...
    async def browse_url(self, key: str) -> str: ...


class RestJiraTransport:
    """Jira Cloud REST v3 via the project's existing client (email + API token)."""
    name = "rest"

    @property
    def configured(self) -> bool:
        return all([settings.jira_base_url, settings.jira_email, settings.jira_api_token, settings.jira_project_key])

    async def _call(self, method, path: str, payload: Optional[dict] = None, params: Optional[dict] = None) -> dict:
        for attempt in range(1, RATE_LIMIT_RETRIES + 1):  # bounded back-off on 429
            result = await (method(path, payload) if payload is not None else method(path, params))
            if isinstance(result, dict) and result.get("error") and result.get("status") == 429 and attempt < RATE_LIMIT_RETRIES:
                await asyncio.sleep(5 * attempt)
                continue
            return result
        return result

    async def find_by_label(self, label: str) -> Optional[str]:
        result = await self._call(jira_client.jira_get, "/rest/api/3/search/jql", params={
            "jql": f'project = "{settings.jira_project_key}" AND labels = "{label}"', "fields": "summary"})
        if isinstance(result, dict) and not result.get("error"):
            issues = result.get("issues") or []
            return issues[0]["key"] if issues else None
        return None

    async def create(self, draft: IssueDraft) -> CreateResult:
        fields = {
            "project": {"key": settings.jira_project_key}, "summary": draft.summary[:250],
            "description": text_to_adf(draft.description), "issuetype": {"name": draft.issue_type},
            "priority": {"name": draft.priority}, "labels": draft.labels,
        }
        if draft.parent_key:
            fields["parent"] = {"key": draft.parent_key}
        if draft.assignee_account_id:
            fields["assignee"] = {"accountId": draft.assignee_account_id}
        result = await self._call(jira_client.jira_post, "/rest/api/3/issue", {"fields": fields})
        if result.get("error") and result.get("status") == 400 and "priority" in str(result.get("response", "")):
            fields.pop("priority")  # some projects hide priority on the create screen
            result = await self._call(jira_client.jira_post, "/rest/api/3/issue", {"fields": fields})
        if result.get("error"):
            return None, f"HTTP {result.get('status')}: {str(result.get('response'))[:800]}"
        return result["key"], None

    async def browse_url(self, key: str) -> str:
        return f"{settings.jira_base_url.rstrip('/')}/browse/{key}"


class McpJiraTransport:
    """Jira through the official Atlassian Remote MCP server
    (createJiraIssue / searchJiraIssuesUsingJql / getAccessibleAtlassianResources)."""
    name = "mcp"

    def __init__(self) -> None:
        self.client = get_mcp_client("atlassian")
        self._cloud_id: Optional[str] = None
        self._site_url: Optional[str] = None

    @property
    def configured(self) -> bool:
        return self.client.authorized and bool(settings.jira_project_key)

    async def _site(self) -> Tuple[str, str]:
        """(cloudId, site URL). Explicit setting > JIRA_BASE_URL host > first accessible site."""
        if self._cloud_id is None:
            explicit = settings.atlassian_cloud_id or urlparse(settings.jira_base_url).hostname or ""
            if explicit:
                self._cloud_id = explicit
                self._site_url = settings.jira_base_url or f"https://{explicit}"
            else:
                resources = extract_json(await self.client.call_tool("getAccessibleAtlassianResources", {}))
                sites = resources if isinstance(resources, list) else (resources or {}).get("resources", [])
                if not sites:
                    raise MCPError("Atlassian MCP returned no accessible sites for this account")
                self._cloud_id, self._site_url = sites[0]["id"], sites[0].get("url", "")
        return self._cloud_id, self._site_url or ""

    async def find_by_label(self, label: str) -> Optional[str]:
        cloud_id, _ = await self._site()
        result = extract_json(await self.client.call_tool("searchJiraIssuesUsingJql", {
            "cloudId": cloud_id, "jql": f'project = "{settings.jira_project_key}" AND labels = "{label}"',
            "fields": ["summary"], "maxResults": 50}))
        issues = result if isinstance(result, list) else (result or {}).get("issues", [])
        return issues[0].get("key") if issues else None

    async def create(self, draft: IssueDraft) -> CreateResult:
        cloud_id, _ = await self._site()
        args = {
            "cloudId": cloud_id, "projectKey": settings.jira_project_key, "issueTypeName": draft.issue_type,
            "summary": draft.summary[:250], "description": draft.description[:32000], "contentFormat": "markdown",
            "additional_fields": {"priority": {"name": draft.priority}, "labels": draft.labels},
        }
        if draft.parent_key:
            args["parent"] = draft.parent_key
        if draft.assignee_account_id:
            args["assignee_account_id"] = draft.assignee_account_id
        try:
            result = await self.client.call_tool("createJiraIssue", args, retry=False)
        except MCPError as error:
            if "priority" not in str(error):
                return None, str(error)[:800]
            args["additional_fields"].pop("priority")
            try:
                result = await self.client.call_tool("createJiraIssue", args, retry=False)
            except MCPError as retry_error:
                return None, str(retry_error)[:800]
        key = (result or {}).get("key") if isinstance(result, dict) else None
        if not key:
            match = _ISSUE_KEY.search(str(result))
            key = match.group(0) if match else None
        return (key, None) if key else (None, f"createJiraIssue returned no issue key: {str(result)[:300]}")

    async def browse_url(self, key: str) -> str:
        _, site = await self._site()
        return f"{site.rstrip('/')}/browse/{key}" if site else key


def jira_transport() -> JiraTransport:
    """auto: Atlassian MCP once its login exists, otherwise REST credentials."""
    mode = settings.jira_transport
    if mode == "mcp" or (mode == "auto" and get_mcp_client("atlassian").authorized):
        return McpJiraTransport()
    return RestJiraTransport()
