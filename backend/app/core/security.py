"""비밀번호 해시와 로그인 토큰 도우미."""

import hashlib
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

_hasher = PasswordHasher()
# 없는 이메일로 로그인해도 해시 검증만큼의 시간을 쓰게 해서, 응답 시간으로 가입 여부를 알아내지 못하게 한다
_DUMMY_HASH = _hasher.hash("dummy-password-for-timing")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    """해시가 없거나(소셜 전용 계정) 틀리면 False. 없는 계정도 같은 시간이 걸리게 더미 해시를 검증한다."""
    try:
        _hasher.verify(password_hash or _DUMMY_HASH, password)
    except (VerificationError, InvalidHashError):
        return False
    return password_hash is not None


def new_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    """DB에는 토큰 원문 대신 해시를 저장한다. DB가 새어도 그대로 로그인에 쓸 수 없다."""
    return hashlib.sha256(token.encode()).hexdigest()
