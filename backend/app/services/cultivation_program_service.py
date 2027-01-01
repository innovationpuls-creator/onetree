from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from app.models import CultivationProgram, User
from app.schemas import (
    CultivationProgramRead,
    CultivationProgramSaveRequest,
    ProgramVersion,
)


def to_program_read(
    program: CultivationProgram, admin: User | None, *, include_draft: bool = False
) -> CultivationProgramRead:
    return CultivationProgramRead(
        program_id=program.program_id,
        admin_uid=program.admin_uid,
        admin_name=admin.username if admin else "",
        admin_identifier=admin.display_identifier if admin else "",
        school=program.school,
        major=program.major,
        class_name=program.class_name,
        courses=[
            course
            for course in (
                program.draft_courses
                if include_draft and program.draft_courses is not None
                else program.courses
            )
            if isinstance(course, dict)
        ],
        published_at=program.published_at,
        updated_at=program.updated_at,
    )


def get_program_for_admin(
    session: Session, admin: User, program_id: str | None = None
) -> CultivationProgramRead | None:
    _require_program_manager(admin)
    query = select(CultivationProgram).where(CultivationProgram.admin_uid == admin.uid)
    if program_id is not None:
        query = query.where(CultivationProgram.program_id == program_id)
    program = session.exec(
        query.order_by(
            CultivationProgram.updated_at.desc(), CultivationProgram.program_id
        ).limit(1)
    ).first()
    if program is None:
        return None
    return to_program_read(program, admin, include_draft=True)


def _check_version(
    program: CultivationProgram | None, expected: ProgramVersion | None
) -> None:
    # No version means create only. A replacement in the same cohort has a new ID.
    if program is None and expected is None:
        return
    if (
        program is not None
        and expected is not None
        and program.program_id == expected.program_id
    ):
        timestamp = expected.updated_at
        if timestamp.tzinfo is not None:
            timestamp = timestamp.astimezone(timezone.utc).replace(tzinfo=None)
        if timestamp == program.updated_at:
            return
    raise HTTPException(status_code=409, detail="培养方案已变更或删除，请刷新后重试")


def save_program_for_admin(
    session: Session,
    admin: User,
    payload: CultivationProgramSaveRequest,
    *,
    publish: bool = False,
) -> CultivationProgramRead:
    _require_program_manager(admin)
    program_school, program_major, program_class_name = _resolve_cohort(
        admin, payload.school, payload.major, payload.class_name
    )
    courses = payload.courses
    program = session.exec(
        select(CultivationProgram)
        .where(
            CultivationProgram.school == program_school,
            CultivationProgram.major == program_major,
            CultivationProgram.class_name == program_class_name,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    ).first()
    if program is not None and program.admin_uid != admin.uid:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="该学校、专业、班级已有已发布人培方案",
        )
    _check_version(program, payload.expected_version)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    if program is None:
        program = CultivationProgram(
            program_id=str(uuid4()),
            admin_uid=admin.uid,
            school=program_school,
            major=program_major,
            class_name=program_class_name,
            courses=courses,
            created_at=now,
            updated_at=now,
        )
    else:
        # PostgreSQL stores UTC timestamps at microsecond precision.
        now = max(now, program.updated_at + timedelta(microseconds=1))
        if program.published_at is None or publish:
            program.courses = courses
        else:
            program.draft_courses = courses
        program.updated_at = now
    if publish:
        program.courses = courses
        program.draft_courses = None
        program.published_at = now
    session.add(program)
    try:
        session.flush()
        # Snapshot while locked so the response cannot pick up a later writer's version.
        result = to_program_read(program, admin, include_draft=True)
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        if (
            getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
            != "uq_cultivation_program_cohort"
        ):
            raise
        raise HTTPException(
            status_code=409, detail="该班级的培养方案已创建，请刷新后重试"
        ) from exc
    return result


def get_matched_program_for_student(
    session: Session, student: User
) -> CultivationProgramRead | None:
    if (
        not student.school.strip()
        or not student.major.strip()
        or not student.class_name.strip()
    ):
        return None
    program = session.exec(
        select(CultivationProgram).where(
            CultivationProgram.school == student.school.strip(),
            CultivationProgram.major == student.major.strip(),
            CultivationProgram.class_name == student.class_name.strip(),
            CultivationProgram.published_at.is_not(None),
        )
    ).first()
    if program is None:
        return None
    admin = session.get(User, program.admin_uid)
    return to_program_read(program, admin)


def delete_program(
    session: Session, program_id: str, expected_updated_at: datetime
) -> None:
    program = session.get(
        CultivationProgram, program_id, with_for_update=True, populate_existing=True
    )
    if program is None:
        raise HTTPException(status_code=409, detail="培养方案已删除，请刷新列表")
    _check_version(
        program, ProgramVersion(program_id=program_id, updated_at=expected_updated_at)
    )
    session.delete(program)
    session.commit()


def _require_program_manager(user: User) -> None:
    if user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="需要管理端权限"
        )


def _resolve_cohort(
    user: User,
    school: str | None,
    major: str | None,
    class_name: str | None,
) -> tuple[str, str, str]:
    resolved_school = (school if school is not None else user.school).strip()
    resolved_major = (major if major is not None else user.major).strip()
    resolved_class_name = (
        class_name if class_name is not None else user.class_name
    ).strip()
    if not resolved_school or not resolved_major or not resolved_class_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="学校、专业、班级不能为空"
        )
    return resolved_school, resolved_major, resolved_class_name
