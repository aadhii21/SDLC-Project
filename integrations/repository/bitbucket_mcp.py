"""Bitbucket through the official Atlassian Remote MCP server.

Implemented over MCP (tools documented by Atlassian):
  * list_tree  -> listCodeDirectory(workspace, repo, commitHash, path)
  * read_file  -> getCodeFile(workspace, repo, path, commitHash)

Branch / commit / pull-request operations: the server advertises
write:bitbucket scopes, but the tool names are only visible after login
(`python -m integrations.mcp.login atlassian` prints them). Until they are
mapped, those operations are delegated to the REST provider when its
credentials exist, and otherwise fail with an explicit message -- a tool
name is never guessed.
"""
from typing import Dict, List, Optional

from config.settings import settings
from integrations.mcp.client import MCPError, extract_json, get_mcp_client
from integrations.repository.base import (
    Branch,
    Commit,
    PullRequest,
    RepositoryError,
    RepositoryProvider,
    TreeEntry,
)
from integrations.repository.bitbucket import BitbucketProvider


class BitbucketMcpProvider(RepositoryProvider):
    name = "bitbucket"
    transport = "mcp"

    def __init__(self, rest: Optional[BitbucketProvider] = None):
        self.client = get_mcp_client("atlassian")
        self.rest = rest or BitbucketProvider()
        self.workspace = settings.bitbucket_workspace

    @property
    def configured(self) -> bool:
        return self.client.authorized and bool(self.workspace)

    def _rest_or_fail(self, operation: str) -> BitbucketProvider:
        if self.rest.configured:
            return self.rest
        raise RepositoryError(
            f"'{operation}' has no mapped Atlassian MCP tool yet and Bitbucket REST credentials are not set "
            "(BITBUCKET_USERNAME / BITBUCKET_API_TOKEN).")

    async def _ref(self, repo: str, ref: Optional[str]) -> str:
        if ref:
            return ref
        return await self.rest.main_branch(repo) if self.rest.configured else settings.bitbucket_default_branch

    async def _call(self, tool: str, args: dict):
        try:
            return extract_json(await self.client.call_tool(tool, args))
        except MCPError as error:
            raise RepositoryError(f"Atlassian MCP {tool}: {error}") from error

    # --- reads over MCP --------------------------------------------------------------

    async def list_tree(self, repo: str, path: str = "", ref: Optional[str] = None) -> List[TreeEntry]:
        args = {"workspace": self.workspace, "repo": repo, "commitHash": await self._ref(repo, ref)}
        if path.strip("/"):
            args["path"] = path.strip("/")
        data = await self._call("listCodeDirectory", args)
        items = data if isinstance(data, list) else (data or {}).get("entries") or (data or {}).get("values") or []
        entries = []
        for item in items:
            if isinstance(item, str):
                entries.append(TreeEntry(item.rstrip("/"), "dir" if item.endswith("/") else "file"))
            elif isinstance(item, dict) and item.get("path"):
                kind = str(item.get("type", "")).lower()
                entries.append(TreeEntry(item["path"], "dir" if "dir" in kind else "file", int(item.get("size") or 0)))
        return entries

    async def read_file(self, repo: str, path: str, ref: Optional[str] = None) -> str:
        data = await self._call("getCodeFile", {"workspace": self.workspace, "repo": repo, "path": path.strip("/"),
                                                "commitHash": await self._ref(repo, ref)})
        if isinstance(data, dict):
            return str(data.get("content") or data.get("text") or "")
        return str(data or "")

    # --- everything else: REST until the MCP tools are mapped ---------------------------

    async def list_repositories(self) -> List[dict]:
        return await self._rest_or_fail("list repositories").list_repositories()

    async def main_branch(self, repo: str) -> str:
        return await self.rest.main_branch(repo) if self.rest.configured else settings.bitbucket_default_branch

    async def list_branches(self, repo: str) -> List[Branch]:
        return await self._rest_or_fail("list branches").list_branches(repo)

    async def list_commits(self, repo: str, branch: Optional[str] = None, limit: int = 20) -> List[Commit]:
        return await self._rest_or_fail("list commits").list_commits(repo, branch, limit)

    async def get_pull_request(self, repo: str, pr_id: str) -> PullRequest:
        return await self._rest_or_fail("read pull requests").get_pull_request(repo, pr_id)

    async def create_branch(self, repo: str, branch: str, from_ref: Optional[str] = None) -> Branch:
        return await self._rest_or_fail("create branches").create_branch(repo, branch, from_ref)

    async def commit_files(self, repo: str, branch: str, files: Dict[str, str], message: str) -> str:
        return await self._rest_or_fail("commit files").commit_files(repo, branch, files, message)

    async def create_pull_request(self, repo: str, *, source: str, destination: Optional[str], title: str,
                                  description: str) -> PullRequest:
        return await self._rest_or_fail("open pull requests").create_pull_request(
            repo, source=source, destination=destination, title=title, description=description)
