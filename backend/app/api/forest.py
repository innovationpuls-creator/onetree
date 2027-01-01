from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncGenerator, Callable, Generator
from dataclasses import dataclass
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from sqlmodel import Session

from app.core.quiz_policy import PASSING_SCORE
from app.core.security import create_get_current_user
from app.database import SessionFactory, run_db, session_factory_from_session
from app.models import User
from app.orchestration.agents.quiz import (
    normalize_grading_result,
    validate_generated_quiz,
)
from app.schemas import (
    ForestAttemptRead,
    ForestQuizAttemptCreateRequest,
    ForestQuizGenerateRequest,
    ForestQuizRead,
    ForestQuizSessionReadResponse,
    ForestSubmissionRead,
)
from app.services.ai_gateway_client import (
    AiGatewayError,
    AiGatewayUnavailableError,
    acall_gateway_ai,
)
from app.services.forest_ai_service import quiz_generation_material
from app.services.forest_service import (
    generate_or_read_quiz,
    read_forest_quiz_session,
)
from app.services.forest_submission_service import (
    existing_submission,
    persist_submission,
    prepare_submission,
    read_submission,
)

SessionDependency = Callable[[], Generator[Session, None, None]]


logger = logging.getLogger(__name__)
GRADING_FAILED = "批改没有完成，答案已保存，请稍后重试"


async def _gateway(path: str, body: dict) -> dict:
    """Run one AI job on the student's own model; surface gateway errors faithfully."""
    try:
        return await acall_gateway_ai(path, body)
    except AiGatewayUnavailableError as exc:
        raise HTTPException(
            status_code=503, detail="AI 服务暂时不可用，请稍后重试"
        ) from exc


async def generate_quiz_questions(uid: str, material: dict) -> list[dict]:
    generated = await _gateway(
        "/internal/ai/quiz/generate", {"user_uid": uid, **material}
    )
    sections = material.get("sections", [])
    ready = [section for section in sections if section.get("practice_task")]
    try:
        return validate_generated_quiz(
            generated.get("questions"),
            code_sections=set(material["code_evidence"]),
            allowed_sections={s["section_id"] for s in ready or sections},
            knowledge_points=set(material.get("knowledge_point_ids", [])),
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=502, detail="出题结果不合规，请稍后重试"
        ) from exc


async def grade_quiz_answers(uid: str, questions: list, answers: dict) -> dict:
    result = await _gateway(
        "/internal/ai/quiz/grade",
        {
            "user_uid": uid,
            "questions": questions,
            "answers": answers,
            "passing_score": PASSING_SCORE,
        },
    )
    try:
        return normalize_grading_result(result, questions=questions)
    except ValueError as exc:
        raise HTTPException(
            status_code=502, detail="判题结果不合规，请稍后重试"
        ) from exc


def _sse(event: str, payload: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


@dataclass
class _InFlight:
    """One submission being graded; identical requests for it await the same task."""

    quiz_id: str
    payload: ForestQuizAttemptCreateRequest
    grading_started: asyncio.Future[bool]  # False：没调用模型任务就结束了
    saving_started: asyncio.Future[bool]  # False：没拿到分数任务就结束了
    task: asyncio.Task[dict]


# 同时到达的同一提交只调用一次模型（singleflight）。键是用户 + 提交标识，与保存记录
# 的身份一致（见 submission_attempt_id）。只在单个后端进程内有效：生产是一个 uvicorn
# 进程，章节生成租约也依赖这一点；多进程部署要把“批改中”记进数据库。进程重启后记录
# 消失，重试即接手。挂住的模型调用靠 acall_gateway_ai 的 240 秒超时结束：它限制单次
# 套接字操作，不是总时长，也不含排队等线程的时间。
_IN_FLIGHT: dict[tuple[str, UUID], _InFlight] = {}


async def _join_grading(
    factory: SessionFactory,
    uid: str,
    quiz_id: str,
    payload: ForestQuizAttemptCreateRequest,
) -> _InFlight:
    """Return the running grading of this submission, or start one.

    The task belongs to no request, so a disconnected client cannot stop a paid
    grade from being saved. Await its parts only through ``asyncio.shield``.
    """
    # 不带提交标识的请求各批各的，但同样要登记，任务才有强引用。
    key = (uid, payload.client_submission_id or uuid4())
    while (running := _IN_FLIGHT.get(key)) and not running.task.done():
        if (running.quiz_id, running.payload) == (quiz_id, payload):
            return running
        # 换了测验或答案就不能共用分数：等它结束，再由 existing_submission 判冲突。
        await asyncio.wait({running.task})

    # 从查表到登记之间没有 await，两个请求不会各开一个任务。
    loop = asyncio.get_running_loop()
    grading_started, saving_started = loop.create_future(), loop.create_future()

    async def run() -> dict:
        existing = await run_db(factory, existing_submission, uid, quiz_id, payload)
        if existing:
            return existing
        questions, version = await run_db(
            factory, prepare_submission, uid, quiz_id, payload
        )
        grading_started.set_result(True)
        grading = await grade_quiz_answers(uid, questions, payload.answers)
        saving_started.set_result(True)
        return await run_db(
            factory,
            persist_submission,
            uid,
            quiz_id,
            payload,
            questions,
            version,
            grading,
        )

    def finished(task: asyncio.Task[dict]) -> None:
        if _IN_FLIGHT.get(key) is flight:
            del _IN_FLIGHT[key]
        for stage in (grading_started, saving_started):
            if not stage.done():
                stage.set_result(False)
        # 取一次异常：等待者可能都已断开，所以意料之外的错误要在这里记日志。
        # 普通接口里仍在等待的请求，uvicorn 还会各记一条异常栈。
        error = None if task.cancelled() else task.exception()
        if error and not isinstance(error, (HTTPException, AiGatewayError)):
            logger.error("forest grading failed", exc_info=error)

    flight = _IN_FLIGHT[key] = _InFlight(
        quiz_id, payload, grading_started, saving_started, loop.create_task(run())
    )
    flight.task.add_done_callback(finished)
    return flight


def create_forest_router(session_dependency: SessionDependency) -> APIRouter:  # noqa: C901
    router = APIRouter(prefix="/api/forest", tags=["forest"])
    get_current_user = create_get_current_user(session_dependency)

    @router.get(
        "/courses/{course_node_id}/chapters/{chapter_id}/quiz",
        response_model=ForestQuizSessionReadResponse,
    )
    def get_forest_quiz_session(
        course_node_id: str,
        chapter_id: str,
        current_user: User = Depends(get_current_user),
        session: Session = Depends(session_dependency),
    ) -> ForestQuizSessionReadResponse:
        return read_forest_quiz_session(
            session, current_user.uid, course_node_id, chapter_id
        )

    @router.post(
        "/courses/{course_node_id}/chapters/{chapter_id}/quiz/generate",
        response_model=ForestQuizRead,
    )
    async def generate_forest_quiz(
        course_node_id: str,
        chapter_id: str,
        payload: ForestQuizGenerateRequest,
        current_user: User = Depends(get_current_user),
        session: Session = Depends(session_dependency),
    ) -> ForestQuizRead:
        factory = session_factory_from_session(session)
        quiz_session = await run_db(
            factory,
            read_forest_quiz_session,
            current_user.uid,
            course_node_id,
            chapter_id,
        )
        if quiz_session.progress.state == "locked":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail="章节尚未解锁"
            )
        if (
            quiz_session.quiz is not None
            and quiz_session.quiz.status == "ready"
            and not payload.regenerate
        ):
            return quiz_session.quiz

        material = await run_db(
            factory,
            quiz_generation_material,
            current_user.uid,
            course_node_id,
            quiz_session.chapter,
        )
        questions = await generate_quiz_questions(current_user.uid, material)
        return await run_db(
            factory,
            generate_or_read_quiz,
            current_user.uid,
            course_node_id,
            chapter_id,
            questions,
            regenerate=payload.regenerate,
            expected_chapter=quiz_session.chapter,
            expected_material=material,
        )

    @router.post("/quizzes/{quiz_id}/attempts", response_model=ForestAttemptRead)
    async def create_forest_quiz_attempt(
        quiz_id: str,
        payload: ForestQuizAttemptCreateRequest,
        current_user: User = Depends(get_current_user),
        session: Session = Depends(session_dependency),
    ) -> ForestAttemptRead:
        factory = session_factory_from_session(session)
        flight = await _join_grading(factory, current_user.uid, quiz_id, payload)
        result = await asyncio.shield(flight.task)
        return ForestAttemptRead.model_validate(result["attempt"])

    @router.get(
        "/quizzes/{quiz_id}/submissions/{client_submission_id}",
        response_model=ForestSubmissionRead,
    )
    def recover_submission(
        quiz_id: str,
        client_submission_id: UUID,
        current_user: User = Depends(get_current_user),
        session: Session = Depends(session_dependency),
    ) -> dict:
        return read_submission(session, current_user.uid, quiz_id, client_submission_id)

    @router.post("/quizzes/{quiz_id}/attempts/stream")
    async def submit_quiz_attempt_stream(
        quiz_id: str,
        payload: ForestQuizAttemptCreateRequest,
        current_user: User = Depends(get_current_user),
        session: Session = Depends(session_dependency),
    ) -> StreamingResponse:
        factory = session_factory_from_session(session)
        flight = await _join_grading(factory, current_user.uid, quiz_id, payload)
        # 不需要调用模型（已有结果或校验没通过）时在开流前取结果，错误仍用 HTTP 状态码。
        existing = (
            None
            if await asyncio.shield(flight.grading_started)
            else await asyncio.shield(flight.task)
        )

        async def event_generator() -> AsyncGenerator[str, None]:
            try:
                if existing:
                    yield _sse("done", existing)
                    return
                yield _sse(
                    "status", {"phase": "grading", "message": "正在批改你的答案…"}
                )
                if await asyncio.shield(flight.saving_started):
                    yield _sse(
                        "status", {"phase": "analyzing", "message": "正在分析学习进度…"}
                    )
                yield _sse("done", await asyncio.shield(flight.task))
            except AiGatewayError as exc:
                yield _sse(
                    "error",
                    {
                        "message": exc.detail,
                        "status_code": exc.status,
                        **exc.metadata(),
                    },
                )
            except HTTPException as exc:
                yield _sse(
                    "error",
                    {"message": str(exc.detail), "status_code": exc.status_code},
                )
            except Exception:
                # 内部异常的原文（常是英文、带实现细节）不给学生看（验收 RT-9）。
                # 异常栈已由批改任务记录，这里不重复记。
                yield _sse("error", {"message": GRADING_FAILED, "status_code": 500})

        return StreamingResponse(
            event_generator(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    return router
