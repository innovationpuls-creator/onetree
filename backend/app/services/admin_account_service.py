from __future__ import annotations

import csv
import io
from collections import Counter
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import HTTPException, status
from psycopg2.errors import ForeignKeyViolation
from pydantic import ValidationError
from pydantic_core import ErrorDetails
from sqlalchemy import delete, text, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlmodel import Session, select

from app.core.security import hash_password, verify_password
from app.models import (
    ChapterProgress,
    ChapterQuiz,
    ChapterQuizAttempt,
    ChapterWeakness,
    ConversationSession,
    CourseResourceQuality,
    CultivationProgram,
    KnowledgeGap,
    KnowledgeGapFollow,
    KnowledgeGapNotice,
    User,
    UserCourseKnowledgeOutline,
    UserProfile,
    UserYearLearningPath,
)
from app.schemas import (
    AdminAccountBatchRequest,
    AdminAccountCreateRequest,
    AdminAccountImportFailure,
    AdminAccountImportResponse,
    AdminAccountUpdateRequest,
    UserRead,
    canonical_identifier,
    validate_account_identifier,
)
from app.services.auth_service import find_user, to_user_read

CSV_FIELDS = [
    "username",
    "identifier",
    "password",
    "role",
    "is_active",
    "school",
    "major",
    "class_name",
]
VALID_ROLES = {"student", "admin"}


def list_accounts(session: Session) -> list[UserRead]:
    users = session.exec(select(User).order_by(User.created_at.desc())).all()
    return [to_user_read(user) for user in users]


def create_account(
    session: Session, payload: AdminAccountCreateRequest, current_user: User
) -> UserRead:
    _lock_admin_mutation(session, current_user)
    if find_user(session, payload.identifier):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="账号已存在",
        )

    now = datetime.now(timezone.utc)
    user = User(
        uid=str(uuid4()),
        username=payload.username,
        identifier=canonical_identifier(payload.identifier),
        identifier_display=payload.identifier,
        role=payload.role,
        school=payload.school,
        major=payload.major,
        class_name=payload.class_name,
        provider="password",
        password_hash=hash_password(payload.password),
        is_active=payload.is_active,
        created_at=now,
        updated_at=now,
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
    return to_user_read(user)


def _lock_admin_mutation(session: Session, actor: User) -> None:
    # 串行校验管理权限，结合禁止自锁的规则确保至少保留操作者。
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext('onetree.admin_membership'))")
    )
    current = session.exec(
        select(User)
        .where(User.uid == actor.uid)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one_or_none()
    if (
        current is None
        or not current.is_active
        or current.role != "admin"
        or current.auth_version != actor.auth_version
    ):
        raise HTTPException(status_code=403, detail="管理员权限已变更，请重新登录")


def update_account(
    session: Session,
    uid: str,
    payload: AdminAccountUpdateRequest,
    current_user: User,
) -> UserRead:
    _lock_admin_mutation(session, current_user)
    user = session.exec(
        select(User).where(User.uid == uid).with_for_update()
    ).one_or_none()
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="账号不存在",
        )

    if canonical_identifier(payload.identifier) != user.identifier:
        try:
            validate_account_identifier(payload.identifier)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    existing = find_user(session, payload.identifier)
    if existing and existing.uid != uid:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="账号已存在",
        )

    _ensure_not_self_lockout(user, current_user, payload.role, payload.is_active)

    user.username = payload.username
    user.identifier = canonical_identifier(payload.identifier)
    user.identifier_display = payload.identifier
    user.role = payload.role
    user.school = payload.school
    user.major = payload.major
    user.class_name = payload.class_name
    user.is_active = payload.is_active
    user.updated_at = datetime.now(timezone.utc)
    if payload.password and not verify_password(payload.password, user.password_hash):
        user.password_hash = hash_password(payload.password)
        user.auth_version += 1

    session.add(user)
    session.commit()
    session.refresh(user)
    return to_user_read(user)


def reset_account_password(
    session: Session, uid: str, password: str, current_user: User
) -> UserRead:
    _lock_admin_mutation(session, current_user)
    user = session.exec(
        select(User)
        .where(User.uid == uid)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one_or_none()
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="账号不存在")
    if not verify_password(password, user.password_hash):
        user.password_hash = hash_password(password)
        user.auth_version += 1
    user.updated_at = datetime.now(timezone.utc)
    session.add(user)
    session.commit()
    session.refresh(user)
    return to_user_read(user)


def delete_account(session: Session, uid: str, current_user: User) -> None:
    _lock_admin_mutation(session, current_user)
    user = session.get(User, uid)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="账号不存在",
        )
    if user.uid == current_user.uid:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="不能删除当前登录管理员",
        )
    _delete_accounts(session, [user])


def batch_accounts(
    session: Session, payload: AdminAccountBatchRequest, current_user: User
) -> list[UserRead]:
    _lock_admin_mutation(session, current_user)
    user_query = select(User).where(User.uid.in_(payload.uids))
    user_query = (
        user_query.order_by(User.uid)
        .with_for_update(key_share=payload.action == "delete")
        .execution_options(populate_existing=True)
    )
    users = session.exec(user_query).all()
    found_uids = {user.uid for user in users}
    missing_uids = [uid for uid in payload.uids if uid not in found_uids]
    if missing_uids:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"账号不存在: {', '.join(missing_uids)}",
        )

    if payload.action == "delete":
        for user in users:
            if user.uid == current_user.uid:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="不能删除当前登录管理员",
                )
        _delete_accounts(session, users)
        return list_accounts(session)

    now = datetime.now(timezone.utc)
    for user in users:
        next_role = (
            payload.role if payload.action == "set_role" and payload.role else user.role
        )
        next_active = user.is_active
        if payload.action == "activate":
            next_active = True
        elif payload.action == "deactivate":
            next_active = False
        _ensure_not_self_lockout(user, current_user, next_role, next_active)
        user.role = next_role
        user.is_active = next_active
        user.updated_at = now
        session.add(user)
    session.commit()
    return list_accounts(session)


def import_accounts(
    session: Session, csv_text: str, current_user: User
) -> AdminAccountImportResponse:
    # strict：否则未闭合的引号会把后续整行（含明文密码）吞进一个单元格。
    reader = csv.DictReader(io.StringIO(csv_text), strict=True)
    try:
        fieldnames = reader.fieldnames
        rows = [(reader.line_num, row) for row in reader]
    except csv.Error:
        return _rejected_import(
            reader.reader.line_num,
            "CSV 解析失败（单个字段过长、引号未闭合或格式错误、换行符不受支持），"
            "未导入任何行",
        )
    if fieldnames != CSV_FIELDS:
        return _rejected_import(
            1,
            "CSV 表头必须为 "
            "username,identifier,password,role,is_active,school,major,class_name",
        )

    _lock_admin_mutation(session, current_user)
    created = 0
    updated = 0
    failures: list[AdminAccountImportFailure] = []
    # Duplicate identifiers within the same CSV are rejected after the first
    # succeeded row so a repeated row never silently turns into an update.
    seen_identifiers: set[str] = set()
    for row_number, row in rows:
        identifier = canonical_identifier(row.get("identifier") or "")
        try:
            outcome = _import_account_row(
                session=session,
                row=row,
                identifier=identifier,
                current_user=current_user,
                seen_identifiers=seen_identifiers,
            )
            if outcome == "created":
                created += 1
            else:
                updated += 1
        except SQLAlchemyError as exc:
            failures.append(
                AdminAccountImportFailure(
                    row=row_number,
                    identifier=identifier or None,
                    reason=f"数据库写入失败: {exc.__class__.__name__}",
                )
            )
        except ValueError as exc:
            failures.append(
                AdminAccountImportFailure(
                    row=row_number,
                    identifier=identifier or None,
                    reason=str(exc),
                )
            )

    session.commit()
    return AdminAccountImportResponse(
        created=created,
        updated=updated,
        failed=len(failures),
        failures=failures,
    )


def _rejected_import(row: int, reason: str) -> AdminAccountImportResponse:
    return AdminAccountImportResponse(
        created=0,
        updated=0,
        failed=1,
        failures=[AdminAccountImportFailure(row=row, reason=reason)],
    )


def _import_account_row(
    session: Session,
    row: dict[str, str],
    identifier: str,
    current_user: User,
    seen_identifiers: set[str],
) -> str:
    values = {
        "username": _required(row, "username"),
        "identifier": (row.get("identifier") or "").strip(),
        "password": row.get("password") or None,
        "role": _parse_role(row.get("role")),
        "is_active": _parse_bool(row.get("is_active")),
        "school": _required(row, "school"),
        "major": _required(row, "major"),
        "class_name": _required(row, "class_name"),
    }
    if not identifier:
        raise ValueError("identifier 不能为空")
    if identifier == values["class_name"]:
        raise ValueError("班级不能填写登录标识")
    if identifier in seen_identifiers:
        raise ValueError("CSV 中 identifier 重复")

    existing = session.exec(
        select(User)
        .where(User.identifier == identifier)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).first()
    payload = _validated_import_account(values, is_update=existing is not None)

    if existing:
        try:
            _ensure_not_self_lockout(
                existing, current_user, payload.role, payload.is_active
            )
        except HTTPException as exc:
            raise ValueError(exc.detail) from exc
        next_password_hash = (
            hash_password(payload.password)
            if payload.password
            and not verify_password(payload.password, existing.password_hash)
            else None
        )
        try:
            with session.begin_nested():
                existing.username = payload.username
                existing.identifier_display = payload.identifier
                existing.role = payload.role
                existing.is_active = payload.is_active
                existing.school = payload.school
                existing.major = payload.major
                existing.class_name = payload.class_name
                existing.updated_at = datetime.now(timezone.utc)
                if next_password_hash is not None:
                    existing.password_hash = next_password_hash
                    existing.auth_version += 1
                session.add(existing)
                session.flush()
        except Exception:
            session.expire(existing)
            raise
        seen_identifiers.add(identifier)
        return "updated"

    password_hash = hash_password(payload.password)
    with session.begin_nested():
        account = User(
            uid=str(uuid4()),
            username=payload.username,
            identifier=canonical_identifier(payload.identifier),
            identifier_display=payload.identifier,
            role=payload.role,
            school=payload.school,
            major=payload.major,
            class_name=payload.class_name,
            provider="password",
            password_hash=password_hash,
            is_active=payload.is_active,
        )
        session.add(account)
        session.flush()
    seen_identifiers.add(identifier)
    return "created"


def _validated_import_account(
    values: dict[str, object], *, is_update: bool
) -> AdminAccountCreateRequest | AdminAccountUpdateRequest:
    if not is_update and not values["password"]:
        raise ValueError("新账号 password 不能为空")
    try:
        request_model = (
            AdminAccountUpdateRequest if is_update else AdminAccountCreateRequest
        )
        return request_model.model_validate(values)
    except ValidationError as exc:
        raise ValueError(
            "；".join(_validation_reason(error) for error in exc.errors())
        ) from exc


def _validation_reason(error: ErrorDetails) -> str:
    # 长度错误的默认提示不带列名，管理员无法定位要改哪一格。
    if error["type"] == "string_too_short":
        return f"{error['loc'][0]} 至少 {error['ctx']['min_length']} 个字符"
    if error["type"] == "string_too_long":
        return f"{error['loc'][0]} 最多 {error['ctx']['max_length']} 个字符"
    return error["msg"].removeprefix("Value error, ")


def export_accounts(session: Session) -> str:
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=CSV_FIELDS)
    writer.writeheader()
    users = session.exec(select(User).order_by(User.created_at.desc())).all()
    for user in users:
        writer.writerow(
            {
                "username": user.username,
                "identifier": user.display_identifier,
                "password": "",
                "role": user.role,
                "is_active": "true" if user.is_active else "false",
                "school": user.school,
                "major": user.major,
                "class_name": user.class_name,
            }
        )
    return output.getvalue()


def _delete_accounts(session: Session, users: list[User]) -> None:
    uids = [user.uid for user in users]
    # Serialise learning writes, but allow FK key-share checks while a publication
    # holds a gap lock. Upgrade to DELETE only after all gap updates finish.
    session.exec(
        select(User.uid)
        .where(User.uid.in_(uids))
        .order_by(User.uid)
        .with_for_update(key_share=True)
    ).all()
    _ensure_no_owned_programs(session, uids)
    try:
        for uid in uids:
            delete_user_learning_data(session, uid)
        session.flush()
        for user in users:
            session.delete(user)
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        if not isinstance(exc.orig, ForeignKeyViolation):
            raise
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="账号仍有关联数据，无法删除",
        ) from exc


def _ensure_no_owned_programs(session: Session, uids: list[str]) -> None:
    if not uids:
        return
    programs = session.exec(
        select(CultivationProgram)
        .where(CultivationProgram.admin_uid.in_(uids))
        .order_by(
            CultivationProgram.school,
            CultivationProgram.major,
            CultivationProgram.class_name,
        )
    ).all()
    if not programs:
        return
    cohorts = "、".join(
        f"{program.school} / {program.major} / {program.class_name}"
        for program in programs
    )
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=(
            f"账号仍关联人培方案（{cohorts}），"
            "请先在数据管理中删除对应人培方案后再删除账号"
        ),
    )


def delete_user_learning_data(session: Session, uid: str) -> None:
    # Delete ChapterQuizAttempt first (depends on ChapterQuiz via FK), then flush
    rows = session.exec(
        select(ChapterQuizAttempt).where(ChapterQuizAttempt.user_uid == uid)
    ).all()
    for row in rows:
        session.delete(row)
    session.flush()
    for model in (
        ChapterQuiz,
        ChapterProgress,
        ChapterWeakness,
        CourseResourceQuality,
        ConversationSession,
        UserCourseKnowledgeOutline,
        UserYearLearningPath,
        UserProfile,
    ):
        rows = session.exec(select(model).where(model.user_uid == uid)).all()
        for row in rows:
            session.delete(row)
    removed_follows = session.exec(
        delete(KnowledgeGapFollow)
        .where(KnowledgeGapFollow.user_uid == uid)
        .returning(KnowledgeGapFollow.gap_id)
    ).scalars()
    for gap_id, count in sorted(Counter(removed_follows).items()):
        session.exec(
            update(KnowledgeGap)
            .where(KnowledgeGap.gap_id == gap_id)
            .values(follow_count=KnowledgeGap.follow_count - count)
        )
    session.exec(delete(KnowledgeGapNotice).where(KnowledgeGapNotice.user_uid == uid))


def _ensure_not_self_lockout(
    user: User, current_user: User, role: str, is_active: bool
) -> None:
    if user.uid != current_user.uid:
        return
    if role != "admin":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="不能移除当前登录管理员权限",
        )
    if not is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="不能停用当前登录管理员",
        )


def _required(row: dict[str, str], key: str) -> str:
    value = (row.get(key) or "").strip()
    if not value:
        raise ValueError(f"{key} 不能为空")
    return value


def _parse_role(value: str | None) -> str:
    role = (value or "").strip()
    if role not in VALID_ROLES:
        raise ValueError("role 必须是 student 或 admin")
    return role


def _parse_bool(value: str | None) -> bool:
    normalized = (value or "").strip().lower()
    if normalized in {"true", "1", "yes", "y", "启用"}:
        return True
    if normalized in {"false", "0", "no", "n", "停用"}:
        return False
    raise ValueError("is_active 必须是 true 或 false")
