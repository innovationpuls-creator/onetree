"""Serialize short writes that change one student's learning state."""

from sqlmodel import Session, select

from app.models import User


def lock_student(session: Session, user_uid: str) -> None:
    # key_share=True emits PostgreSQL FOR NO KEY UPDATE: serializes student
    # writers and User updates/deletes while allowing FK FOR KEY SHARE checks.
    session.exec(
        select(User)
        .where(User.uid == user_uid)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    ).first()
