"""Immutable quiz submissions, atomic progress writes, and exact-result recovery."""

from uuid import NAMESPACE_URL, UUID, uuid5

from fastapi import HTTPException
from pydantic import ValidationError
from sqlmodel import Session, select

from app.core.quiz_policy import PASSING_SCORE, WRITTEN_ANSWER_MAX_UTF16_UNITS
from app.models import ChapterProgress, ChapterQuiz, ChapterQuizAttempt
from app.schemas import CanopyOverviewResponse, ForestQuizAttemptCreateRequest
from app.services.course_knowledge_service import get_user_course_knowledge_outline
from app.services.forest_progress_service import (
    chapter_summary,
    graded_weak_points,
    next_steps_for_progress,
    quiz_version,
    top_level_sections,
)
from app.services.forest_service import (
    _attempt_to_read,
    _chapter_is_available,
    submit_quiz_attempt,
    weakness_reads,
)
from app.services.leaf_service import read_leaf_course
from app.services.learning_path_service import get_canopy_overview
from app.services.student_lock import lock_student


def submission_attempt_id(uid: str, submission_id: UUID) -> str:
    return (
        f"attempt_{uuid5(NAMESPACE_URL, f'onetree:forest:{uid}:{submission_id}').hex}"
    )


def _snapshot_canopy(session: Session, uid: str, stored: object) -> object:
    """升级前保存的成长概览可能缺现在必填的字段；这时按现有数据重算。"""
    try:
        CanopyOverviewResponse.model_validate(stored)
    except ValidationError:
        return get_canopy_overview(session, uid)
    return stored


def read_submission(
    session: Session, uid: str, quiz_id: str, submission_id: UUID
) -> dict:
    attempt = session.get(ChapterQuizAttempt, submission_attempt_id(uid, submission_id))
    if (
        attempt is None
        or attempt.user_uid != uid
        or attempt.quiz_id != quiz_id
        or attempt.recovery_snapshot is None
    ):
        raise HTTPException(status_code=404, detail="尚未确认本次提交结果")
    snapshot = dict(attempt.recovery_snapshot)
    created_at = snapshot.pop("_attempt_created_at", None)
    snapshot.pop("_weak_points", None)
    snapshot["canopy_overview"] = _snapshot_canopy(
        session, uid, snapshot.get("canopy_overview")
    )
    data = _attempt_to_read(attempt).model_dump(mode="json")
    if created_at:
        data["created_at"] = created_at
    return {"attempt": data, **snapshot}


def existing_submission(
    session: Session, uid: str, quiz_id: str, payload: ForestQuizAttemptCreateRequest
) -> dict | None:
    if payload.client_submission_id is None:
        return None
    attempt = session.get(
        ChapterQuizAttempt,
        submission_attempt_id(uid, payload.client_submission_id),
        populate_existing=True,
    )
    if attempt is None:
        return None
    if (
        attempt.quiz_id != quiz_id
        or attempt.quiz_version != payload.quiz_version
        or attempt.answers != payload.answers
    ):
        raise HTTPException(
            status_code=409, detail="本次提交标识已绑定其他答案，请重新确认测验"
        )
    return read_submission(session, uid, quiz_id, payload.client_submission_id)


def validate_quiz_context(session: Session, uid: str, quiz: ChapterQuiz) -> None:
    leaf = read_leaf_course(session, uid, quiz.course_node_id)
    chapters = top_level_sections(leaf.outline or {})
    if leaf.access_state == "locked" or not any(
        c.get("section_id") == quiz.chapter_id for c in chapters
    ):
        raise HTTPException(status_code=409, detail="课程或章节已更新，请重新进入测验")
    if not _chapter_is_available(
        session, uid, quiz.course_node_id, quiz.chapter_id, chapters
    ):
        raise HTTPException(status_code=403, detail="章节尚未解锁")


def prepare_submission(
    session: Session, uid: str, quiz_id: str, payload: ForestQuizAttemptCreateRequest
) -> tuple[list, str]:
    quiz = session.get(ChapterQuiz, quiz_id, populate_existing=True)
    if quiz is None or quiz.user_uid != uid:
        raise HTTPException(status_code=404, detail="测验已失效，请重新进入章节")
    version = quiz_version(quiz.questions)
    if payload.quiz_version is not None and version != payload.quiz_version:
        raise HTTPException(
            status_code=409, detail="题目已更新，请重新进入测验；原草稿仍保留在本机"
        )
    validate_quiz_context(session, uid, quiz)
    _validate_answer_shape(quiz.questions, payload.answers)
    _validate_written_answer_lengths(quiz.questions, payload.answers)
    return quiz.questions, version


def _validate_answer_shape(questions: list, answers: dict) -> None:
    from app.schemas import _validate_image_attachment

    by_id = {q["question_id"]: q for q in questions}
    if answers.keys() - by_id.keys():
        raise HTTPException(422, "答案中包含未知题号，请重新加载测验")
    for qid, answer in answers.items():
        q = by_id[qid]
        if answer is None or answer == "":
            continue
        if q["type"] == "image_upload" and isinstance(answer, dict):
            if set(answer) - {
                "file_name",
                "mime_type",
                "data_url",
                "description",
                "text",
            } or any(not isinstance(v, str) for v in answer.values()):
                raise HTTPException(422, f"{qid} 图片答案格式错误")
            if data := answer.get("data_url"):
                try:
                    _validate_image_attachment(data)
                except ValueError as exc:
                    raise HTTPException(422, f"{qid} {exc}") from exc
            continue
        if not isinstance(answer, str):
            raise HTTPException(422, f"{qid} 答案应为文本")
        if q["type"] == "single_choice" and not _valid_option(q, answer):
            raise HTTPException(422, f"{qid} 选择的选项无效")


def _valid_option(question: dict, answer: str) -> bool:
    from app.orchestration.agents.quiz import _normalize_options

    options = _normalize_options(question.get("options"))
    return sum(o["option_id"] == answer for o in options) == 1


def _validate_written_answer_lengths(questions: list, answers: dict) -> None:
    limit = WRITTEN_ANSWER_MAX_UTF16_UNITS
    for index, question in enumerate(questions, start=1):
        if question.get("type") not in ("code", "short_answer"):
            continue
        answer = answers.get(question.get("question_id"))
        if isinstance(answer, str):
            units = len(answer.encode("utf-16-le", errors="surrogatepass")) // 2
            if units > limit:
                raise HTTPException(
                    status_code=422,
                    detail=(
                        f"第 {index} 题答案长度为 {units} 字符，"
                        f"超过上限 {limit}。请缩短后重新提交。"
                    ),
                )


def persist_submission(
    session: Session,
    uid: str,
    quiz_id: str,
    payload: ForestQuizAttemptCreateRequest,
    questions: list,
    version: str,
    grading: dict,
) -> dict:
    lock_student(session, uid)
    quiz = session.exec(
        select(ChapterQuiz)
        .where(ChapterQuiz.quiz_id == quiz_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).first()
    result = existing_submission(session, uid, quiz_id, payload)
    if result is not None:
        return result
    if quiz is None or quiz.user_uid != uid:
        raise HTTPException(status_code=404, detail="测验已失效，请重新进入章节")
    if quiz_version(quiz.questions) != version:
        raise HTTPException(status_code=409, detail="题目已更新，请重新进入测验")
    validate_quiz_context(session, uid, quiz)
    attempt_id = (
        submission_attempt_id(uid, payload.client_submission_id)
        if payload.client_submission_id
        else None
    )
    attempt, weaknesses = submit_quiz_attempt(
        session,
        uid,
        quiz_id,
        payload.answers,
        grading,
        questions_snapshot=questions,
        attempt_id=attempt_id,
        version=version,
        commit=False,
    )
    progress = session.get(ChapterProgress, (uid, quiz.course_node_id, quiz.chapter_id))
    assert progress is not None  # submit_quiz_attempt 已写入并 flush 章节进度。
    next_chapter, next_course = next_steps_for_progress(session, progress)
    outline = get_user_course_knowledge_outline(session, uid, quiz.course_node_id)
    names = {w.knowledge_point_id: w.knowledge_point_name for w in weaknesses}
    weak_points = graded_weak_points(questions, grading)
    for point in weak_points:
        point["knowledge_point_name"] = names[point["knowledge_point_id"]]
    snapshot = {
        "weaknesses": weakness_reads(
            session,
            uid,
            quiz.course_node_id,
            quiz.chapter_id,
            weak_points,
            outline=outline,
        ),
        "canopy_overview": get_canopy_overview(session, uid),
        "passing_score": PASSING_SCORE,
        "next_unlocked_chapter_id": next_chapter,
        "next_course_id": next_course,
        "next_chapter": chapter_summary(outline, next_chapter),
    }
    stored = session.get(ChapterQuizAttempt, attempt.attempt_id)
    stored.recovery_snapshot = {
        **snapshot,
        "_weak_points": weak_points,
        "_attempt_created_at": attempt.model_dump(mode="json")["created_at"],
    }
    session.add(stored)
    session.commit()
    return {"attempt": attempt.model_dump(mode="json"), **snapshot}
