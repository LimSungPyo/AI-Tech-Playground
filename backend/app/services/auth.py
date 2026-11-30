"""인증 서비스. 지금은 샘플 사용자와 가짜 토큰을 돌려준다."""

import uuid
from copy import deepcopy
from datetime import UTC, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.core.security import hash_password, hash_token, new_token, verify_password
from app.fixtures import users as fx
from app.models.user import AuthSession, User


def _sample_token(admin: bool = False) -> str:
    return f"{'admin' if admin else 'sample'}-{uuid.uuid4()}"


KST = timezone(timedelta(hours=9))

MAX_LOGIN_ATTEMPTS = 5
LOCK_MINUTES = 10
SESSION_DAYS = 1
REMEMBER_SESSION_DAYS = 30


def _iso_kst(value: datetime) -> str:
    return value.astimezone(KST).isoformat(timespec="seconds")


def user_to_dict(user: User) -> dict:
    """DB 사용자 → API 응답의 User 모양."""
    return {
        "id": user.id,
        "nickname": user.nickname,
        "email": user.email,
        "level": user.level,
        "avatar": user.avatar,
        "role": user.role,
        "streak_days": user.streak_days,
        "created_at": _iso_kst(user.created_at),
        "interests": user.interests or [],
        "skill": user.skill,
        "partner": user.partner,
        "has_played": user.has_played,
    }


def _issue_session(db: Session, user: User, remember: bool) -> str:
    """세션을 만들어 DB에 저장하고 토큰 원문을 돌려준다(DB에는 해시만 저장)."""
    token = new_token()
    days = REMEMBER_SESSION_DAYS if remember else SESSION_DAYS
    db.add(
        AuthSession(
            user_id=user.id,
            token=hash_token(token),
            kind="user",
            remember=remember,
            expires_at=datetime.now(UTC) + timedelta(days=days),
        )
    )
    return token


def login(db: Session, email: str, password: str, remember: bool) -> dict:
    # TODO: 관리자 계정은 이 경로가 아니라 /api/admin/login(OTP·IP 확인)을 쓴다.
    now = datetime.now(UTC)
    user = db.scalar(select(User).where(User.email == email.lower()))
    password_ok = verify_password(user.password_hash if user else None, password)

    if user is None:
        # 가입 여부를 알려 주지 않으려고 비밀번호가 틀린 것과 같은 응답을 준다
        raise AppError(401, "INVALID_PASSWORD", "비밀번호가 맞지 않아요.", remainingAttempts=MAX_LOGIN_ATTEMPTS - 1)

    if user.locked_until and user.locked_until > now:
        raise AppError(
            423,
            "ACCOUNT_LOCKED",
            "비밀번호를 5번 잘못 입력해서 계정이 잠겼어요.",
            unlockAt=_iso_kst(user.locked_until),
        )
    if user.locked_until:  # 잠금 시간이 지났으면 실패 횟수도 처음부터
        user.locked_until = None
        user.failed_login_count = 0

    if not password_ok:
        user.failed_login_count += 1
        if user.failed_login_count >= MAX_LOGIN_ATTEMPTS:
            user.locked_until = now + timedelta(minutes=LOCK_MINUTES)
            user.failed_login_count = 0
            db.commit()
            raise AppError(
                423,
                "ACCOUNT_LOCKED",
                "비밀번호를 5번 잘못 입력해서 계정이 잠겼어요.",
                unlockAt=_iso_kst(user.locked_until),
            )
        remaining = MAX_LOGIN_ATTEMPTS - user.failed_login_count
        db.commit()
        raise AppError(401, "INVALID_PASSWORD", "비밀번호가 맞지 않아요.", remainingAttempts=remaining)

    if user.status != "active":
        # TODO: withdrawing(탈퇴 유예)은 복구 화면(restore)으로 안내한다.
        raise AppError(403, "ACCOUNT_INACTIVE", "이용할 수 없는 계정이에요.")

    user.failed_login_count = 0
    user.last_seen_at = now
    token = _issue_session(db, user, remember)
    db.commit()
    return {"token": token, "user": user_to_dict(user)}


def social_login(provider: str, code: str) -> dict:
    # TODO: provider(google·kakao·github)의 OAuth code를 토큰으로 교환해 이메일을 확인하고,
    #       같은 이메일의 기존 계정이 있으면 연결 확인(409)을, 없으면 가입·로그인을 처리한다.
    if code == "conflict":
        raise AppError(
            409, "SOCIAL_CONFLICT", "이미 이메일로 가입된 계정이에요.", email="hyewon@gmail.com", provider=provider
        )
    return {"token": _sample_token(), "user": deepcopy(fx.HYEWON)}


def logout(db: Session, token: str | None) -> dict:
    # 샘플 토큰이나 이미 없는 토큰이어도 성공으로 본다(프론트는 어차피 로컬 토큰을 지운다)
    if token:
        session = db.scalar(select(AuthSession).where(AuthSession.token == hash_token(token)))
        if session and session.revoked_at is None:
            session.revoked_at = datetime.now(UTC)
            db.commit()
    return {"ok": True}


def signup(db: Session, email: str, password: str, nickname: str) -> dict:
    # TODO: 지금은 가입하면 바로 active로 저장한다. 6자리 인증 코드를 메일로 보내고(미인증 상태로 저장),
    #       verify_email에서 코드·만료(10분)·시도 횟수(5회)를 확인해 활성화해야 한다.
    email = email.lower()
    if db.scalar(select(User.id).where(User.email == email)):
        raise AppError(409, "EMAIL_TAKEN", "이미 가입된 이메일이에요.")
    db.add(
        User(
            id=f"u_{uuid.uuid4().hex[:12]}",
            email=email,
            password_hash=hash_password(password),
            nickname=nickname,
            status="active",
        )
    )
    try:
        db.commit()
    except IntegrityError:  # 동시에 같은 이메일로 가입한 경우
        db.rollback()
        raise AppError(409, "EMAIL_TAKEN", "이미 가입된 이메일이에요.")
    return {"verification_id": f"v-{uuid.uuid4().hex[:12]}", "email": email}


def verify_email(verification_id: str, code: str) -> dict:
    # TODO: 코드와 만료(10분)·시도 횟수(5회)를 확인하고 계정을 활성화한 뒤 게스트 체험 기록을 옮긴다.
    if code == "000000":
        raise AppError(400, "INVALID_CODE", "코드가 맞지 않아요.", attempts=2, maxAttempts=5)
    return {"token": _sample_token(), "user": deepcopy(fx.NEW_USER), "imported_guest_trials": 3}


def forgot_password(email: str) -> dict:
    # TODO: 가입 여부와 상관없이 같은 응답을 주고, 가입된 이메일이면 30분짜리 재설정 링크를 보낸다.
    return {"ok": True, "expires_in_min": 30}


def reset_password(reset_token: str, password: str) -> dict:
    # TODO: 재설정 토큰을 검증하고 새 비밀번호를 해시해 저장한 뒤 다른 기기 세션을 모두 끊는다.
    return {"ok": True}


def restore(email: str) -> dict:
    # TODO: 탈퇴 유예 중인 계정의 삭제 예약을 취소하고 상태를 활성으로 되돌린다.
    return {"ok": True, "deletion_scheduled_at": "2026-10-29T00:00:00+09:00"}


def merge_guest(trials: int) -> dict:
    # TODO: 브라우저에 저장된 게스트 체험 기록을 현재 사용자 계정의 트라이얼 기록으로 옮기고,
    #       옮긴 회차의 성공률 · 캐릭터 상태 · 예측을 돌려준다.
    return {
        "merged": trials,
        "experiment_id": "001",
        "success_rate": 21,
        "replays": trials,
        "character": {"id": "drosi", "level": 1, "state": "훈련 중"},
        "predictions": ["11 – 30회"],
    }


def resend_verification(verification_id: str) -> dict:
    # TODO: 재전송 간격(60초)을 확인하고 새 6자리 코드를 메일로 보낸다(이전 코드는 무효).
    return {"ok": True, "expires_in_sec": 600, "cooldown_sec": 60}


def link_social(provider: str, email: str, password: str) -> dict:
    # TODO: 기존 이메일 계정의 비밀번호를 확인한 뒤 소셜 계정을 연결하고 로그인시킨다.
    if password == "wrong":
        raise AppError(401, "INVALID_PASSWORD", "비밀번호가 맞지 않아요.", remainingAttempts=4)
    return {"token": _sample_token(), "user": deepcopy(fx.HYEWON)}


def restore_preview(email: str) -> dict:
    # TODO: 탈퇴 유예 계정의 삭제 예정일과 되살릴 기록 수를 읽는다(유예 계정이 아니면 404).
    return {
        "email": email,
        "deletion_scheduled_at": "2026-10-29T00:00:00+09:00",
        "days_left": 12,
        "counts": {"experiments": 4, "characters": 3, "cards": 4, "badges": 5},
    }
