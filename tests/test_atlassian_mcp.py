"""Jira and Bitbucket over the Atlassian MCP transport.

The fake implements the Atlassian MCP tools the platform calls; everything
else (transport argument mapping, idempotency, workflow, provider fallback)
is the real code."""
import re

import pytest

from config.settings import settings
from integrations.jira.transport import McpJiraTransport, RestJiraTransport, jira_transport
from integrations.mcp.client import MCPError, set_mcp_client
from integrations.repository.base import RepositoryError
from integrations.repository.bitbucket import BitbucketProvider
from integrations.repository.bitbucket_mcp import BitbucketMcpProvider
from sdlc_platform.services import jira_service
from tests.conftest import LEAD, PM
from tests.test_workflow_e2e import _artifact, _decide, _detail, _to_jira_review


class FakeAtlassianMCP:
    authorized = True
    configured = True

    def __init__(self):
        self.calls = []
        self.issues = {}
        self.fail_summaries = set()
        self.files = {"README.md": "# Investor app\nSIP module lives in sip/", "sip/pause.py": "def pause(): ..."}

    async def call_tool(self, name, arguments, *, retry=True):
        self.calls.append((name, arguments))
        if name == "getAccessibleAtlassianResources":
            return [{"id": "cloud-123", "url": "https://fundsindia-test.atlassian.net", "name": "fi"}]
        if name == "searchJiraIssuesUsingJql":
            label = re.search(r'labels = "([^"]+)"', arguments["jql"]).group(1)
            return {"issues": [{"key": k} for k, a in self.issues.items() if label in a["additional_fields"]["labels"]]}
        if name == "createJiraIssue":
            if arguments["summary"] in self.fail_summaries:
                raise MCPError("createJiraIssue failed: simulated")
            key = f"FI-{len(self.issues) + 1}"
            self.issues[key] = arguments
            return {"key": key, "id": str(len(self.issues))}
        if name == "listCodeDirectory":
            return {"entries": [{"path": "README.md", "type": "file", "size": 40}, {"path": "sip", "type": "directory"}]}
        if name == "getCodeFile":
            return {"content": self.files[arguments["path"]]}
        raise AssertionError(f"unexpected tool {name}")


@pytest.fixture
def atlassian(monkeypatch):
    fake = FakeAtlassianMCP()
    set_mcp_client("atlassian", fake)
    monkeypatch.setattr(settings, "jira_transport", "mcp")
    monkeypatch.setattr(settings, "jira_project_key", "FI")
    monkeypatch.setattr(settings, "jira_base_url", "")  # forces cloudId discovery through MCP
    monkeypatch.setattr(settings, "bitbucket_workspace", "fundsindia")
    yield fake
    set_mcp_client("atlassian", None)


def test_transport_selection(monkeypatch, atlassian):
    assert isinstance(jira_transport(), McpJiraTransport)
    monkeypatch.setattr(settings, "jira_transport", "rest")
    assert isinstance(jira_transport(), RestJiraTransport)


async def test_jira_issues_created_through_mcp_without_duplicates(client, runner, llm, figma, atlassian):
    fid = await _to_jira_review(client, runner)
    assert atlassian.issues == {}  # nothing before approval
    await _decide(client, runner, fid, "jira", "approved", headers=LEAD)
    detail = await _detail(client, fid)
    assert len(atlassian.issues) == 5 and next(s for s in detail["stages"] if s["key"] == "jira")["status"] == "completed"

    epic_key, epic = next((k, a) for k, a in atlassian.issues.items() if a["issueTypeName"] == "Epic")
    tasks = [a for a in atlassian.issues.values() if a["issueTypeName"] != "Epic"]
    assert all(a["cloudId"] == "cloud-123" and a["projectKey"] == "FI" and a["contentFormat"] == "markdown" for a in atlassian.issues.values())
    assert all(t["parent"] == epic_key for t in tasks)
    assert any(t["additional_fields"]["priority"] == {"name": "High"} for t in tasks)
    assert all(any(label.startswith("sdlc-") and label != "sdlc-platform" for label in a["additional_fields"]["labels"])
               for a in atlassian.issues.values())
    assert all(i["issue_url"].startswith("https://fundsindia-test.atlassian.net/browse/FI-") for i in detail["jira_issues"])

    plan_version = (await _artifact(client, fid, "jira"))["artifact"]["approved_version_id"]
    creates_before = sum(1 for name, _ in atlassian.calls if name == "createJiraIssue")
    result = await jira_service.create_issues(fid, plan_version, "ref", actor="test")
    assert result.created == [] and len(result.reused) == 5
    assert sum(1 for name, _ in atlassian.calls if name == "createJiraIssue") == creates_before


async def test_mcp_partial_failure_then_retry(client, runner, llm, figma, atlassian):
    fid = await _to_jira_review(client, runner)
    atlassian.fail_summaries = {"Pause SIP API"}
    await _decide(client, runner, fid, "jira", "approved", headers=LEAD)
    assert len(atlassian.issues) == 4
    atlassian.fail_summaries = set()
    assert (await client.post(f"/api/features/{fid}/stages/jira/retry", headers=PM)).status_code == 200
    await runner.wait_idle(fid)
    assert len(atlassian.issues) == 5


async def test_bitbucket_reads_through_mcp_and_writes_need_rest(atlassian):
    provider = BitbucketMcpProvider(rest=BitbucketProvider())
    assert provider.configured
    tree = await provider.list_tree("investor-app")
    assert [(e.path, e.type) for e in tree] == [("README.md", "file"), ("sip", "dir")]
    assert "SIP module" in await provider.read_file("investor-app", "README.md")
    list_call = next(a for n, a in atlassian.calls if n == "listCodeDirectory")
    assert list_call == {"workspace": "fundsindia", "repo": "investor-app", "commitHash": "main"}
    with pytest.raises(RepositoryError, match="no mapped Atlassian MCP tool"):
        await provider.create_branch("investor-app", "feature/FI-1-sip-pause")


async def test_integrations_status_reports_transport(client, atlassian):
    status = (await client.get("/api/integrations/status", headers=PM)).json()
    assert status["jira"] == {"configured": True, "transport": "mcp", "project": "FI"}
