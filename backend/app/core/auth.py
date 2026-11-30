"""Bearer 토큰에서 현재 사용자를 꺼내는 의존성.

`/api/auth/login`이 발급한 토큰은 DB의 세션(auth_sessions)에서 검증하고 DB 사용자를 돌려준다.
아직 샘플인 로그인 경로(소셜 로그인·이메일 인증)가 주는 `sample-…` 토큰은 임시로 샘플 회원 혜원,
`admin…` 토큰은 관리자 권한의 혜원으로 본다.
"""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends, Header
from sqlalchemy import select

from app.core.errors import AppError
from app.core.security import hash_token
from app.db import DbSession
from app.fixtures import users as user_fx
from app.models.user import AuthSession
from app.services.auth import user_to_dict


def read_bearer_token(authorization: Annotated[str | None, Header()] = None) -> str | None:
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    return token.strip()


def get_optional_user(token: Annotated[str | None, Depends(read_bearer_token)], db: DbSession) -> dict | None:
    """토큰이 없으면 None(비회원). 토큰이 있는데 유효하지 않으면 401."""
    if token is None:
        return None
    # TODO: 소셜 로그인·이메일 인증이 실제 세션을 발급하게 되면 이 두 줄(샘플 토큰 임시 허용)을 없앤다.
    if token.startswith("admin"):
        return user_fx.ADMIN_USER
    if token.startswith("sample-"):
        return user_fx.HYEWON

    session = db.scalar(select(AuthSession).where(AuthSession.token == hash_token(token), AuthSession.kind == "user"))
    now = datetime.now(UTC)
    expired = session is not None and session.expires_at is not None and session.expires_at <= now
    if session is None or session.revoked_at is not None or expired or session.user.status != "active":
        raise AppError(401, "SESSION_EXPIRED", "로그인이 만료됐어요. 다시 로그인해 주세요.")
    return user_to_dict(session.user)


def get_current_user(user: Annotated[dict | None, Depends(get_optional_user)]) -> dict:
    """로그인한 사용자. 토큰이 없으면 401."""
    if user is None:
        raise AppError(401, "UNAUTHORIZED", "로그인이 필요해요.")
    return user


def get_current_admin(token: Annotated[str | None, Depends(read_bearer_token)]) -> dict:
    """관리자 재인증 토큰(`admin…`)을 가진 사용자. 없으면 401, 일반 토큰이면 403."""
    # TODO: 실제로는 관리자 토큰의 OTP·IP 재인증 여부와 역할 권한을 검증해야 한다.
    if token is None:
        raise AppError(401, "UNAUTHORIZED", "관리자 로그인이 필요해요.")
    if not token.startswith("admin"):
        raise AppError(403, "FORBIDDEN", "관리자 권한이 없어요.")
    return user_fx.ADMIN_USER


OptionalToken = Annotated[str | None, Depends(read_bearer_token)]
CurrentUser = Annotated[dict, Depends(get_current_user)]
OptionalUser = Annotated[dict | None, Depends(get_optional_user)]
CurrentAdmin = Annotated[dict, Depends(get_current_admin)]
