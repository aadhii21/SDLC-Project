from typing import Optional

from config.settings import settings
from integrations.repository.base import RepositoryError, RepositoryProvider

_provider: Optional[RepositoryProvider] = None


def _use_bitbucket_mcp() -> bool:
    from integrations.mcp.client import get_mcp_client

    mode = settings.bitbucket_transport
    return mode == "mcp" or (mode == "auto" and get_mcp_client("atlassian").authorized)


def get_repository_provider() -> RepositoryProvider:
    global _provider
    if _provider is None:
        if settings.repo_provider == "bitbucket":
            from integrations.repository.bitbucket import BitbucketProvider
            if _use_bitbucket_mcp():
                from integrations.repository.bitbucket_mcp import BitbucketMcpProvider
                _provider = BitbucketMcpProvider(rest=BitbucketProvider())
            else:
                _provider = BitbucketProvider()
        else:
            raise RepositoryError(f"Unknown REPO_PROVIDER '{settings.repo_provider}' (bitbucket). Other providers implement RepositoryProvider in base.py")
    return _provider


def set_repository_provider(provider: Optional[RepositoryProvider]) -> None:
    global _provider
    _provider = provider
