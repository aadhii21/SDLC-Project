"""Bitbucket Cloud REST API 2.0 provider (https://developer.atlassian.com/cloud/bitbucket/rest/).

Auth: Atlassian API token (BITBUCKET_USERNAME = account email) or app
password (BITBUCKET_USERNAME = username) -- both are HTTP basic auth.
Permissions/branch restrictions are enforced by Bitbucket itself; this
provider never bypasses them (no admin endpoints, no merges).
"""
from typing import Dict, List, Optional
from urllib.parse import quote

from config.settings import settings
from integrations.repository.base import (
    Branch,
    Commit,
    PullRequest,
    PullRequestComment,
    RepositoryError,
    RepositoryProvider,
    TreeEntry,
)

API = "https://api.bitbucket.org/2.0"


class BitbucketProvider(RepositoryProvider):
    name = "bitbucket"

    def __init__(self, workspace: Optional[str] = None):
        self.workspace = workspace or settings.bitbucket_workspace

    @property
    def configured(self) -> bool:
        return bool(self.workspace and settings.bitbucket_username and settings.bitbucket_api_token)

    def _auth(self):
        if not self.configured:
            raise RepositoryError("Bitbucket is not configured (BITBUCKET_WORKSPACE / BITBUCKET_USERNAME / BITBUCKET_API_TOKEN)")
        return (settings.bitbucket_username, settings.bitbucket_api_token)

    def _repo_url(self, repo: str) -> str:
        return f"{API}/repositories/{quote(self.workspace)}/{quote(repo)}"

    async def _get(self, url: str, **params) -> dict:
        return (await self._request("GET", url, auth=self._auth(), params=params or None)).json()

    async def _paged(self, url: str, limit: int, **params) -> List[dict]:
        items, next_url = [], url
        params = {"pagelen": min(limit, 100), **params}
        while next_url and len(items) < limit:
            page = (await self._request("GET", next_url, auth=self._auth(), params=params)).json()
            items += page.get("values", [])
            next_url, params = page.get("next"), None
        return items[:limit]

    async def list_repositories(self) -> List[dict]:
        values = await self._paged(f"{API}/repositories/{quote(self.workspace)}", 200, sort="-updated_on")
        return [{"slug": r["slug"], "name": r["name"], "main_branch": (r.get("mainbranch") or {}).get("name", "main"),
                 "url": r["links"]["html"]["href"], "updated_on": r.get("updated_on")} for r in values]

    async def main_branch(self, repo: str) -> str:
        data = await self._get(self._repo_url(repo))
        return (data.get("mainbranch") or {}).get("name", "main")

    async def list_branches(self, repo: str) -> List[Branch]:
        values = await self._paged(f"{self._repo_url(repo)}/refs/branches", 100, sort="-target.date")
        return [Branch(v["name"], v["target"]["hash"]) for v in values]

    async def list_commits(self, repo: str, branch: Optional[str] = None, limit: int = 20) -> List[Commit]:
        url = f"{self._repo_url(repo)}/commits" + (f"/{quote(branch, safe='')}" if branch else "")
        values = await self._paged(url, limit)
        return [Commit(c["hash"], c.get("message", "").strip(), (c.get("author") or {}).get("raw", ""), c.get("date", ""))
                for c in values]

    async def list_tree(self, repo: str, path: str = "", ref: Optional[str] = None) -> List[TreeEntry]:
        ref = ref or await self.main_branch(repo)
        url = f"{self._repo_url(repo)}/src/{quote(ref, safe='')}/{quote(path.strip('/'))}"
        values = await self._paged(url.rstrip("/") + "/", 500)
        return [TreeEntry(v["path"], "dir" if v["type"] == "commit_directory" else "file", v.get("size", 0)) for v in values]

    async def read_file(self, repo: str, path: str, ref: Optional[str] = None) -> str:
        ref = ref or await self.main_branch(repo)
        url = f"{self._repo_url(repo)}/src/{quote(ref, safe='')}/{quote(path.strip('/'))}"
        return (await self._request("GET", url, auth=self._auth())).text

    async def get_pull_request(self, repo: str, pr_id: str) -> PullRequest:
        base = f"{self._repo_url(repo)}/pullrequests/{quote(str(pr_id))}"
        pr = await self._get(base)
        comments = await self._paged(f"{base}/comments", 200)
        statuses = await self._paged(f"{base}/statuses", 50)
        return PullRequest(
            id=str(pr["id"]), title=pr["title"], state=pr["state"], url=pr["links"]["html"]["href"],
            source_branch=pr["source"]["branch"]["name"], destination_branch=pr["destination"]["branch"]["name"],
            approvals=[p["user"]["display_name"] for p in pr.get("participants", []) if p.get("approved")],
            comments=[PullRequestComment(author=(c.get("user") or {}).get("display_name", ""),
                                         body=(c.get("content") or {}).get("raw", ""), created_at=c.get("created_on", ""),
                                         path=(c.get("inline") or {}).get("path")) for c in comments if not c.get("deleted")],
            checks=[{"name": s.get("name"), "state": s.get("state"), "url": s.get("url")} for s in statuses],
        )

    async def create_branch(self, repo: str, branch: str, from_ref: Optional[str] = None) -> Branch:
        main = await self.main_branch(repo)
        self._guard_write(branch, main)
        source = from_ref or main
        commits = await self.list_commits(repo, source, limit=1)
        if not commits:
            raise RepositoryError(f"source ref '{source}' has no commits")
        existing = {b.name: b for b in await self.list_branches(repo)}
        if branch in existing:  # idempotent
            return existing[branch]
        data = (await self._request("POST", f"{self._repo_url(repo)}/refs/branches", auth=self._auth(),
                                    json={"name": branch, "target": {"hash": commits[0].hash}})).json()
        return Branch(data["name"], data["target"]["hash"])

    async def commit_files(self, repo: str, branch: str, files: Dict[str, str], message: str) -> str:
        self._guard_write(branch, await self.main_branch(repo))
        if not files:
            raise RepositoryError("no files to commit")
        form = {"message": message, "branch": branch}
        multipart = [(path.lstrip("/"), (path.rsplit("/", 1)[-1], content.encode("utf-8"))) for path, content in files.items()]
        await self._request("POST", f"{self._repo_url(repo)}/src", auth=self._auth(), data=form, files=multipart)
        return (await self.list_commits(repo, branch, limit=1))[0].hash

    async def create_pull_request(self, repo: str, *, source: str, destination: Optional[str], title: str,
                                  description: str) -> PullRequest:
        main = await self.main_branch(repo)
        self._guard_write(source, main)
        payload = {"title": title[:255], "description": description, "close_source_branch": False,
                   "source": {"branch": {"name": source}}, "destination": {"branch": {"name": destination or main}}}
        existing = await self._paged(f"{self._repo_url(repo)}/pullrequests", 50,
                                     q=f'source.branch.name="{source}" AND state="OPEN"')
        if existing:  # idempotent: one open PR per feature branch
            return await self.get_pull_request(repo, str(existing[0]["id"]))
        data = (await self._request("POST", f"{self._repo_url(repo)}/pullrequests", auth=self._auth(), json=payload)).json()
        return await self.get_pull_request(repo, str(data["id"]))
