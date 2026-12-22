"""Auth dependency: validate Bearer API token."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import ApiToken, User
from app.security import hash_token


def current_user(
    authorization: Annotated[str | None, Header()] = None,
    db: Session = Depends(get_db),
) -> User:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing bearer token")
    raw = authorization.split(" ", 1)[1].strip()
    row = db.scalar(select(ApiToken).where(ApiToken.token_hash == hash_token(raw)))
    if row is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid token")
    row.last_used_at = datetime.now(timezone.utc)
    db.commit()
    return row.user


CurrentUser = Annotated[User, Depends(current_user)]
