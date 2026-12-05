"""Web and mobile design tracks (design_type = "web" | "mobile").

Each operation is scoped to one design type; see services/designs.py."""
from typing import List, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from sdlc_platform.api.deps import current_principal
from sdlc_platform.db.base import session_scope
from sdlc_platform.db.models import Feature
from sdlc_platform.services import designs
from sdlc_platform.services.auth import Principal
from sdlc_platform.services.errors import NotFoundError

DesignType = Literal["web", "mobile"]

router = APIRouter(prefix="/api/features/{feature_id}/designs/{design_type}", tags=["designs"])


class ReviseBody(BaseModel):
    feedback: str = Field(min_length=1, max_length=20000)
    target_screens: List[str] = Field(default_factory=list, max_length=50)


class ApproveBody(BaseModel):
    allow_spec_only: bool = False


class RejectBody(BaseModel):
    feedback: str = Field(min_length=1, max_length=20000)


def _require_feature(session, feature_id: str) -> None:
    if session.get(Feature, feature_id) is None:
        raise NotFoundError(f"feature {feature_id} not found")


@router.get("")
def get_track(feature_id: str, design_type: DesignType, principal: Principal = Depends(current_principal)) -> dict:
    """Status, latest generated / latest approved references and full version history."""
    with session_scope() as session:
        _require_feature(session, feature_id)
        return designs.track(session, feature_id, design_type, principal)


@router.get("/versions")
def list_versions(feature_id: str, design_type: DesignType, principal: Principal = Depends(current_principal)) -> List[dict]:
    with session_scope() as session:
        _require_feature(session, feature_id)
        return designs.track(session, feature_id, design_type, principal)["versions"]


@router.get("/versions/{version_id}")
def get_version(feature_id: str, design_type: DesignType, version_id: str,
                principal: Principal = Depends(current_principal)) -> dict:
    with session_scope() as session:
        return designs.version_detail(session, feature_id, design_type, version_id)


@router.get("/approved")
def get_latest_approved(feature_id: str, design_type: DesignType, principal: Principal = Depends(current_principal)) -> dict:
    with session_scope() as session:
        return designs.latest_approved(session, feature_id, design_type)


@router.post("/generate", status_code=202)
async def generate(feature_id: str, design_type: DesignType, principal: Principal = Depends(current_principal)) -> dict:
    return await designs.generate(feature_id, design_type, principal)


@router.post("/revise", status_code=202)
async def revise(feature_id: str, design_type: DesignType, body: ReviseBody,
                 principal: Principal = Depends(current_principal)) -> dict:
    return await designs.revise(feature_id, design_type, feedback=body.feedback, target_screens=body.target_screens,
                                principal=principal)


@router.post("/versions/{version_id}/approve")
async def approve(feature_id: str, design_type: DesignType, version_id: str, body: ApproveBody,
                  principal: Principal = Depends(current_principal)) -> dict:
    return await designs.decide_version(feature_id, design_type, version_id, decision="approved",
                                        allow_spec_only=body.allow_spec_only, principal=principal)


@router.post("/versions/{version_id}/reject")
async def reject(feature_id: str, design_type: DesignType, version_id: str, body: RejectBody,
                 principal: Principal = Depends(current_principal)) -> dict:
    return await designs.decide_version(feature_id, design_type, version_id, decision="rejected",
                                        feedback=body.feedback, principal=principal)


@router.post("/render")
async def render(feature_id: str, design_type: DesignType, principal: Principal = Depends(current_principal)) -> dict:
    """Retry the Figma render of the latest version (idempotent)."""
    return await designs.render(feature_id, design_type, principal)
