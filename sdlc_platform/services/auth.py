"""Token authentication + role checks.

Tokens come from PLATFORM_API_TOKENS ("user:role1|role2:token,..."). Each
request resolves to a Principal whose id is recorded on every edit, comment
and approval. Approval permissions are declared per stage in the stage
registry (sdlc_platform/workflow/stages.py).
"""
import hashlib
import hmac
import logging
from dataclasses import dataclass
from typing import Dict, FrozenSet, Optional

from config.settings import settings
from sdlc_platform.services.errors import PermissionDeniedError

logger = logging.getLogger(__name__)

ROLES = {"pm", "tech_lead", "designer", "admin", "viewer"}


@dataclass(frozen=True)
class Principal:
    user_id: str
    roles: FrozenSet[str]

    def has_any(self, roles) -> bool:
        return "admin" in self.roles or bool(self.roles & set(roles))

    def require(self, roles, action: str) -> None:
        if not self.has_any(roles):
            raise PermissionDeniedError(f"{self.user_id} lacks role {sorted(roles)} required to {action}")


DEV_PRINCIPAL = Principal("local-dev", frozenset({"admin"}))


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _parse(raw: str) -> Dict[str, Principal]:
    table: Dict[str, Principal] = {}
    for entry in settings.csv(raw):
        parts = entry.split(":", 2)
        if len(parts) != 3 or not parts[2]:
            logger.warning("Ignoring malformed PLATFORM_API_TOKENS entry for user '%s'", parts[0] if parts else "?")
            continue
        user, roles, token = parts
        role_set = frozenset(r for r in roles.split("|") if r in ROLES)
        table[_digest(token)] = Principal(user, role_set or frozenset({"viewer"}))
    return table


_table: Optional[Dict[str, Principal]] = None


def _tokens() -> Dict[str, Principal]:
    global _table
    if _table is None:
        _table = _parse(settings.platform_api_tokens)
    return _table


def reset_tokens_cache() -> None:
    global _table
    _table = None


def dev_auth_active() -> bool:
    return not _tokens() and settings.platform_dev_auth and settings.app_env == "development"


def authenticate(token: Optional[str]) -> Optional[Principal]:
    if dev_auth_active():
        return DEV_PRINCIPAL
    if not token:
        return None
    digest = _digest(token)
    for known, principal in _tokens().items():
        if hmac.compare_digest(known, digest):
            return principal
    return None
