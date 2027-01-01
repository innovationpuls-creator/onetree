from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from app.core.security import (
    create_access_token,
    ensure_account_active,
    hash_password,
    verify_password,
)
from app.models import User
from app.schemas import (
    AuthResponse,
    AuthType,
    LoginRequest,
    RegisterRequest,
    UserRead,
    canonical_identifier,
)


def to_user_read(user: User) -> UserRead:
    return UserRead(
        uid=user.uid,
        username=user.username,
        identifier=user.display_identifier,
        role=user.role,
        school=user.school,
        major=user.major,
        class_name=user.class_name,
        provider=user.provider,
        is_active=user.is_active,
        created_at=user.created_at,
        last_login_at=user.last_login_at,
    )


def find_user(session: Session, identifier: str) -> User | None:
    return session.exec(
        select(User).where(User.identifier == canonical_identifier(identifier))
    ).first()


def create_auth_response(user: User, auth_type: AuthType) -> AuthResponse:
    token = create_access_token(
        data={"sub": user.uid, "auth_version": user.auth_version}
    )
    return AuthResponse(
        access_token=token,
        token_type="bearer",
        auth_type=auth_type,
        user=to_user_read(user),
    )


def register_user(session: Session, payload: RegisterRequest) -> AuthResponse:
    if find_user(session, payload.identifier):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="账号已存在",
        )

    user = User(
        uid=str(uuid4()),
        username=payload.username,
        identifier=canonical_identifier(payload.identifier),
        identifier_display=payload.identifier,
        role="student",
        school=payload.school,
        major=payload.major,
        class_name=payload.class_name,
        provider="password",
        password_hash=hash_password(payload.password),
    )
    session.add(user)
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        if getattr(exc.orig, "pgcode", None) == "23505" and find_user(
            session, payload.identifier
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail="账号已存在"
            ) from exc
        raise
    session.refresh(user)
    return create_auth_response(user, "password")


def login_user(session: Session, payload: LoginRequest) -> AuthResponse:
    user = session.exec(
        select(User)
        .where(User.identifier == payload.account)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).first()
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="账号或密码不正确",
        )

    # 密码正确后再说明被禁用，不向猜账号的人透露账号状态。
    ensure_account_active(user)
    user.last_login_at = datetime.now(timezone.utc)
    session.add(user)
    response = create_auth_response(user, "password")
    session.commit()
    return response
