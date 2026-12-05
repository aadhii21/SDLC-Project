"""Integration status + repository (Bitbucket) operations."""
from typing import Dict, List, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select

from ai_agents.llm.skills import list_skills
from config.settings import settings
from integrations.repository import RepositoryError, get_repository_provider
from integrations.repository.base import feature_branch_name
from integrations.figma.service import get_figma_service
from sdlc_platform.api import serializers as ser
from sdlc_platform.api.deps import current_principal
from sdlc_platform.db.base import session_scope
from sdlc_platform.db.models import Feature, JiraIssue, RepositoryLink
from sdlc_platform.services import knowledge
from sdlc_platform.services.auth import Principal, dev_auth_active
from sdlc_platform.services.errors import IntegrationNotConfiguredError, NotFoundError, ValidationFailedError
from integrations.jira.transport import jira_transport
from sdlc_platform.services.logs import log_event

router = APIRouter(prefix="/api", tags=["integrations"])


def _provider():
    provider = get_repository_provider()
    if not provider.configured:
        raise IntegrationNotConfiguredError(f"{provider.name} repository provider is not configured")
    return provider


def _repo_error(error: RepositoryError):
    raise IntegrationNotConfiguredError(str(error)) if error.status in (401, 403) else ValidationFailedError(str(error))


@router.get("/integrations/status")
async def status(principal: Principal = Depends(current_principal)) -> dict:
    llm_ready = bool(settings.gemini_api_key) if settings.llm_provider == "gemini" else bool(settings.llm_api_key and settings.llm_model)
    jira = jira_transport()
    provider = get_repository_provider()
    return {
        "llm": {"provider": settings.llm_provider, "configured": llm_ready},
        "jira": {"configured": jira.configured, "transport": jira.name, "project": settings.jira_project_key or None},
        "figma": await get_figma_service().status(),
        "repository": {"provider": provider.name, "configured": provider.configured,
                       "transport": getattr(provider, "transport", "rest"), "write_enabled": settings.repo_write_enabled},
        "knowledge": knowledge.vector_status(),
        "auth": {"dev_mode": dev_auth_active()},
        "skills": list_skills(),
    }


@router.get("/repositories")
async def repositories(principal: Principal = Depends(current_principal)) -> List[dict]:
    try:
        return await _provider().list_repositories()
    except RepositoryError as error:
        _repo_error(error)


@router.get("/repositories/{repo}/branches")
async def branches(repo: str, principal: Principal = Depends(current_principal)) -> List[dict]:
    try:
        return [b.__dict__ for b in await _provider().list_branches(repo)]
    except RepositoryError as error:
        _repo_error(error)


@router.get("/repositories/{repo}/commits")
async def commits(repo: str, branch: Optional[str] = None, principal: Principal = Depends(current_principal)) -> List[dict]:
    try:
        return [c.__dict__ for c in await _provider().list_commits(repo, branch)]
    except RepositoryError as error:
        _repo_error(error)


@router.get("/repositories/{repo}/tree")
async def tree(repo: str, path: str = "", ref: Optional[str] = None, principal: Principal = Depends(current_principal)) -> List[dict]:
    try:
        return [e.__dict__ for e in await _provider().list_tree(repo, path, ref)]
    except RepositoryError as error:
        _repo_error(error)


@router.get("/repositories/{repo}/pull-requests/{pr_id}")
async def pull_request(repo: str, pr_id: str, principal: Principal = Depends(current_principal)) -> dict:
    try:
        pr = await _provider().get_pull_request(repo, pr_id)
    except RepositoryError as error:
        _repo_error(error)
    return {**pr.__dict__, "comments": [c.__dict__ for c in pr.comments]}


class BranchBody(BaseModel):
    repository: str = Field(min_length=1, max_length=200)
    jira_issue_key: str = Field(pattern=r"^[A-Z][A-Z0-9]+-\d+$")
    from_ref: Optional[str] = None


class PullRequestBody(BaseModel):
    repository: str
    branch: str
    title: str = Field(min_length=3, max_length=255)
    description: str = Field(default="", max_length=20000)
    destination: Optional[str] = None
    files: Dict[str, str] = Field(default_factory=dict, description="Optional files to commit before opening the PR")
    commit_message: str = Field(default="", max_length=2000)


@router.post("/features/{feature_id}/repository/branch", status_code=201)
async def create_branch(feature_id: str, body: BranchBody, principal: Principal = Depends(current_principal)) -> dict:
    principal.require({"tech_lead"}, "create branches")
    with session_scope() as session:
        feature = session.get(Feature, feature_id)
        if feature is None:
            raise NotFoundError("feature not found")
        if not session.scalar(select(JiraIssue).where(JiraIssue.feature_id == feature_id, JiraIssue.issue_key == body.jira_issue_key)):
            raise ValidationFailedError(f"{body.jira_issue_key} is not a Jira issue of this feature")
        title = feature.title
    provider = _provider()
    name = feature_branch_name(body.jira_issue_key, title)
    try:
        branch = await provider.create_branch(body.repository, name, body.from_ref)
    except RepositoryError as error:
        _repo_error(error)
    with session_scope() as session:
        link = RepositoryLink(feature_id=feature_id, provider=provider.name, repository=body.repository, branch=branch.name,
                              jira_issue_key=body.jira_issue_key, created_by=principal.user_id)
        session.add(link)
        log_event(session, feature_id, "repository.branch", f"Branch {branch.name} in {body.repository}", actor=principal.user_id)
        session.flush()
        return ser.repo_link_json(link)


@router.post("/features/{feature_id}/repository/pull-request", status_code=201)
async def create_pull_request(feature_id: str, body: PullRequestBody, principal: Principal = Depends(current_principal)) -> dict:
    principal.require({"tech_lead"}, "open pull requests")
    with session_scope() as session:
        link = session.scalar(select(RepositoryLink).where(RepositoryLink.feature_id == feature_id,
                                                           RepositoryLink.repository == body.repository,
                                                           RepositoryLink.branch == body.branch))
        if link is None:
            raise ValidationFailedError("branch is not linked to this feature -- create it through the platform first")
        issue_key = link.jira_issue_key
    provider = _provider()
    try:
        if body.files:
            await provider.commit_files(body.repository, body.branch, body.files, body.commit_message or f"{issue_key}: update")
        title = body.title if issue_key and issue_key in body.title else f"{issue_key} {body.title}"
        pr = await provider.create_pull_request(body.repository, source=body.branch, destination=body.destination,
                                                title=title, description=body.description)
    except RepositoryError as error:
        _repo_error(error)
    with session_scope() as session:
        link = session.scalar(select(RepositoryLink).where(RepositoryLink.feature_id == feature_id,
                                                           RepositoryLink.repository == body.repository,
                                                           RepositoryLink.branch == body.branch))
        link.pull_request_id, link.pull_request_url = pr.id, pr.url
        log_event(session, feature_id, "repository.pull_request", f"PR #{pr.id} opened: {pr.url}", actor=principal.user_id)
        return ser.repo_link_json(link)
