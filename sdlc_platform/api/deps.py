from typing import Optional

from fastapi import Header, HTTPException, status

from sdlc_platform.services.auth import Principal, authenticate


def current_principal(authorization: Optional[str] = Header(default=None)) -> Principal:
    token = authorization[7:].strip() if authorization and authorization.lower().startswith("bearer ") else None
    principal = authenticate(token)
    if principal is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "missing or invalid bearer token",
                            headers={"WWW-Authenticate": "Bearer"})
    return principal
