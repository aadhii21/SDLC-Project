"""Provider-independent repository interface. Bitbucket is the implemented
provider; another host (e.g. GitHub) = one class implementing RepositoryProvider.

Safety rules shared by every provider (enforced in RepositoryProvider):
  * writes (branch, commit, PR) are refused unless REPO_WRITE_ENABLED=true;
  * never write to the repository's main/default branch;
  * never merge or delete -- merging stays a human action in the provider UI,
    so branch protection and required approvals keep applying.
"""
import asyncio
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Dict, List, Optional

import httpx

from config.settings import settings

MAX_ATTEMPTS = 3
TIMEOUT_SECONDS = 20.0
_BRANCH_NAME = re.compile(r"^[A-Za-z0-9._/-]{1,200}$")


class RepositoryError(RuntimeError):
    def __init__(self, message: str, status: Optional[int] = None):
        super().__init__(message)
        self.status = status


class RepositoryWriteDisabledError(RepositoryError):
    pass


@dataclass
class Branch:
    name: str
    commit: str


@dataclass
class Commit:
    hash: str
    message: str
    author: str
    date: str


@dataclass
class TreeEntry:
    path: str
    type: str  # file | dir
    size: int = 0


@dataclass
class PullRequestComment:
    author: str
    body: str
    created_at: str
    path: Optional[str] = None


@dataclass
class PullRequest:
    id: str
    title: str
    state: str
    url: str
    source_branch: str
    destination_branch: str
    approvals: List[str] = field(default_factory=list)
    comments: List[PullRequestComment] = field(default_factory=list)
    checks: List[Dict] = field(default_factory=list)


class RepositoryProvider(ABC):
    name: str = "base"

    @property
    @abstractmethod
    def configured(self) -> bool: ...

    async def _request(self, method: str, url: str, *, auth=None, headers=None, **kwargs) -> httpx.Response:
        """Bounded retries on transport errors, 429 and 5xx (honours Retry-After)."""
        last: Optional[Exception] = None
        async with httpx.AsyncClient(auth=auth, headers=headers, timeout=TIMEOUT_SECONDS) as client:
            for attempt in range(1, MAX_ATTEMPTS + 1):
                try:
                    response = await client.request(method, url, **kwargs)
                except httpx.TransportError as error:
                    last = error
                else:
                    if response.status_code == 429 or response.status_code >= 500:
                        last = RepositoryError(f"{method} {url} -> {response.status_code}", response.status_code)
                        retry_after = response.headers.get("Retry-After", "")
                        delay = float(retry_after) if retry_after.isdigit() else 2.0 * attempt
                        if attempt < MAX_ATTEMPTS:
                            await asyncio.sleep(min(delay, 30))
                            continue
                    if response.status_code >= 400:
                        detail = response.text[:500]
                        raise RepositoryError(f"{method} {url} -> {response.status_code}: {detail}", response.status_code)
                    return response
                if attempt < MAX_ATTEMPTS:
                    await asyncio.sleep(2.0 * attempt)
        raise RepositoryError(f"{method} {url} failed after {MAX_ATTEMPTS} attempts: {last}")

    def _guard_write(self, branch: str, main_branch: str) -> None:
        if not settings.repo_write_enabled:
            raise RepositoryWriteDisabledError("Repository writes are disabled (set REPO_WRITE_ENABLED=true to allow)")
        if not _BRANCH_NAME.match(branch) or ".." in branch:
            raise RepositoryError(f"invalid branch name '{branch}'")
        if branch == main_branch:
            raise RepositoryError(f"refusing to write directly to the main branch '{main_branch}'")

    # --- read ---
    @abstractmethod
    async def list_repositories(self) -> List[dict]: ...
    @abstractmethod
    async def main_branch(self, repo: str) -> str: ...
    @abstractmethod
    async def list_branches(self, repo: str) -> List[Branch]: ...
    @abstractmethod
    async def list_commits(self, repo: str, branch: Optional[str] = None, limit: int = 20) -> List[Commit]: ...
    @abstractmethod
    async def list_tree(self, repo: str, path: str = "", ref: Optional[str] = None) -> List[TreeEntry]: ...
    @abstractmethod
    async def read_file(self, repo: str, path: str, ref: Optional[str] = None) -> str: ...
    @abstractmethod
    async def get_pull_request(self, repo: str, pr_id: str) -> PullRequest: ...

    # --- write (guarded) ---
    @abstractmethod
    async def create_branch(self, repo: str, branch: str, from_ref: Optional[str] = None) -> Branch: ...
    @abstractmethod
    async def commit_files(self, repo: str, branch: str, files: Dict[str, str], message: str) -> str: ...
    @abstractmethod
    async def create_pull_request(self, repo: str, *, source: str, destination: Optional[str], title: str,
                                  description: str) -> PullRequest: ...


def feature_branch_name(issue_key: str, title: str) -> str:
    """Jira-linked branch name, e.g. feature/FI-123-sip-pause. Bitbucket/Jira
    smart links pick up the issue key from branch names and PR titles."""
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40] or "change"
    return f"feature/{issue_key}-{slug}"
