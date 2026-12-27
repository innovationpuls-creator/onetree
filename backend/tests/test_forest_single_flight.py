"""同一提交同时到达时只批改一次。

请求都走 HTTP 接口，并像 uvicorn 一样跑在同一个事件循环里；先后顺序用事件控制，
不靠 sleep（超时只在用例本该失败时用来收场）。
"""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Callable, Coroutine, Iterator
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx
import pytest
from fastapi import HTTPException
from sqlmodel import Session, select

from app.api import forest
from app.models import ChapterQuizAttempt
from app.services.ai_gateway_client import AiGatewayError
from app.services.forest_service import generate_or_read_quiz
from tests.test_forest_api import _auth_headers, _seed_forest_data
from tests.test_forest_stream_contract import _frames
from tests.test_forest_submission_recovery import GRADE, QUESTIONS, setup_quiz
from tests.test_forest_submission_recovery import submit as submit_without_http

CONFLICT = {"detail": "本次提交标识已绑定其他答案，请重新确认测验"}
MODE_PAIRS = [
    ("plain", "plain"),
    ("stream", "stream"),
    ("plain", "stream"),
    ("stream", "plain"),
]


class Grader:
    """模型替身：记录每次调用，停在闸门前等测试放行。"""

    def __init__(self, *failures: Exception):
        self.calls: list[str] = []
        self.failures = list(failures)
        self.called = asyncio.Semaphore(0)
        self.release = asyncio.Event()

    async def __call__(self, uid: str, questions: list, answers: dict) -> dict:
        self.calls.append(uid)
        number = len(self.calls)
        self.called.release()
        await self.release.wait()
        if self.failures:
            raise self.failures.pop(0)
        # 每次调用给不同分数：拿到同一个分数就说明结果确实是共用的。
        return {**GRADE, "score": 80 + number}


class Arrivals:
    """记下每个请求拿到的批改任务，用来确认后到的请求已经进来。"""

    def __init__(self) -> None:
        self.entered = asyncio.Semaphore(0)
        self.flights: list = []
        self._join = forest._join_grading

    async def __call__(self, *args):
        self.entered.release()
        flight = await self._join(*args)
        self.flights.append(flight)
        return flight

    async def wait(self, count: int) -> None:
        for _ in range(count):
            await self.entered.acquire()


@contextmanager
def stubbed(*failures: Exception) -> Iterator[tuple[Grader, Arrivals]]:
    grader, arrivals = Grader(*failures), Arrivals()
    with (
        patch.object(forest, "grade_quiz_answers", grader),
        patch.object(forest, "_join_grading", arrivals),
    ):
        yield grader, arrivals


def run(scenario: Callable[[], Coroutine]) -> None:
    asyncio.run(asyncio.wait_for(scenario(), 30))
    assert forest._IN_FLIGHT == {}


def http_client(app) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://testserver",
    )


def attempts_path(quiz_id: str, mode: str) -> str:
    suffix = "/stream" if mode == "stream" else ""
    return f"/api/forest/quizzes/{quiz_id}/attempts{suffix}"


def submit(http, mode: str, uid: str, quiz_id: str, payload) -> asyncio.Task:
    return asyncio.create_task(
        http.post(
            attempts_path(quiz_id, mode),
            json=payload.model_dump(mode="json"),
            headers=_auth_headers(uid),
        )
    )


def attempt_of(mode: str, response: httpx.Response) -> dict:
    assert response.status_code == 200, response.text
    if mode == "plain":
        return response.json()
    frames = _frames(response.text)
    assert [f["data"].get("phase", f["event"]) for f in frames] == [
        "grading",
        "analyzing",
        "done",
    ]
    return frames[-1]["data"]["attempt"]


def stored(engine) -> list[ChapterQuizAttempt]:
    with Session(engine) as session:
        return list(session.exec(select(ChapterQuizAttempt)).all())


@pytest.mark.parametrize(("first_mode", "second_mode"), MODE_PAIRS)
def test_concurrent_identical_submissions_grade_once(
    tmp_path: Path, first_mode: str, second_mode: str
) -> None:
    engine, client, uid, quiz, payload = setup_quiz(tmp_path)

    async def scenario() -> None:
        with stubbed() as (grader, arrivals):
            async with http_client(client.app) as http:
                first = submit(http, first_mode, uid, quiz.quiz_id, payload)
                await grader.called.acquire()
                second = submit(http, second_mode, uid, quiz.quiz_id, payload)
                await arrivals.wait(2)
                grader.release.set()
                responses = await asyncio.gather(first, second)

        assert grader.calls == [uid]
        assert arrivals.flights[0] is arrivals.flights[1]
        first_attempt = attempt_of(first_mode, responses[0])
        assert attempt_of(second_mode, responses[1]) == first_attempt
        assert first_attempt["score"] == 81
        assert [a.attempt_id for a in stored(engine)] == [first_attempt["attempt_id"]]
        if first_mode == second_mode == "stream":
            assert responses[0].text == responses[1].text

    run(scenario)


@pytest.mark.parametrize("second_mode", ["plain", "stream"])
def test_request_arriving_while_the_grade_is_being_saved_does_not_regrade(
    tmp_path: Path, second_mode: str
) -> None:
    engine, client, uid, quiz, payload = setup_quiz(tmp_path)
    saving, finish = threading.Event(), threading.Event()
    persist = forest.persist_submission

    def held_persist(*args):
        saving.set()
        assert finish.wait(10)
        return persist(*args)

    async def scenario() -> None:
        with stubbed() as (grader, arrivals):
            grader.release.set()
            async with http_client(client.app) as http:
                first = submit(http, "stream", uid, quiz.quiz_id, payload)
                assert await asyncio.to_thread(saving.wait, 10)
                assert stored(engine) == []  # 分数已出，记录还没写进去
                second = submit(http, second_mode, uid, quiz.quiz_id, payload)
                await arrivals.wait(2)
                finish.set()
                responses = await asyncio.gather(first, second)

        assert grader.calls == [uid]
        assert attempt_of("stream", responses[0]) == attempt_of(
            second_mode, responses[1]
        )
        assert len(stored(engine)) == 1

    with patch.object(forest, "persist_submission", held_persist):
        run(scenario)


@pytest.mark.parametrize(("first_mode", "second_mode"), MODE_PAIRS)
def test_same_id_with_other_answers_conflicts_instead_of_sharing_the_score(
    tmp_path: Path, first_mode: str, second_mode: str
) -> None:
    engine, client, uid, quiz, payload = setup_quiz(tmp_path)
    other = payload.model_copy(update={"answers": {"q1": "B"}})

    async def scenario() -> None:
        with stubbed() as (grader, arrivals):
            async with http_client(client.app) as http:
                first = submit(http, first_mode, uid, quiz.quiz_id, payload)
                await grader.called.acquire()
                second = submit(http, second_mode, uid, quiz.quiz_id, other)
                await arrivals.wait(2)
                grader.release.set()
                accepted, rejected = await asyncio.gather(first, second)

        assert rejected.status_code == 409
        assert rejected.json() == CONFLICT
        assert attempt_of(first_mode, accepted)["answers"] == {"q1": "A"}
        assert grader.calls == [uid]
        assert [a.answers for a in stored(engine)] == [{"q1": "A"}]

    run(scenario)


@pytest.mark.parametrize(("first_mode", "second_mode"), MODE_PAIRS)
def test_one_id_sent_to_two_quizzes_grades_once_and_conflicts(
    tmp_path: Path, first_mode: str, second_mode: str
) -> None:
    engine, client, uid, quiz, payload = setup_quiz(tmp_path)
    # 先通过第一章，让两份测验都能提交。
    submit_without_http(
        engine,
        uid,
        quiz,
        payload.model_copy(update={"client_submission_id": uuid4()}),
    )
    with Session(engine) as session:
        other_quiz = generate_or_read_quiz(
            session, uid, "year_3_course_2", "2", QUESTIONS, regenerate=False
        )
    assert other_quiz.quiz_id != quiz.quiz_id
    assert other_quiz.quiz_version == quiz.quiz_version  # 只有测验编号不同

    async def scenario() -> None:
        with stubbed() as (grader, arrivals):
            async with http_client(client.app) as http:
                first = submit(http, first_mode, uid, quiz.quiz_id, payload)
                await grader.called.acquire()
                second = submit(http, second_mode, uid, other_quiz.quiz_id, payload)
                await arrivals.wait(2)
                grader.release.set()
                accepted, rejected = await asyncio.gather(first, second)

        assert rejected.status_code == 409, rejected.text
        assert rejected.json() == CONFLICT
        assert attempt_of(first_mode, accepted)["quiz_id"] == quiz.quiz_id
        assert grader.calls == [uid]
        assert [a.quiz_id for a in stored(engine)] == [quiz.quiz_id, quiz.quiz_id]

    run(scenario)


def test_other_answers_are_graded_on_their_own_if_the_first_grading_fails(
    tmp_path: Path,
) -> None:
    """失败的批改什么都没存，标识还没有绑定答案，与先后提交的结果一致。"""
    engine, client, uid, quiz, payload = setup_quiz(tmp_path)
    other = payload.model_copy(update={"answers": {"q1": "B"}})

    async def scenario() -> None:
        with stubbed(AiGatewayError(429, "模型额度不足")) as (grader, arrivals):
            async with http_client(client.app) as http:
                first = submit(http, "plain", uid, quiz.quiz_id, payload)
                await grader.called.acquire()
                second = submit(http, "plain", uid, quiz.quiz_id, other)
                await arrivals.wait(2)
                grader.release.set()
                failed, graded = await asyncio.gather(first, second)

        assert failed.status_code == 429
        assert attempt_of("plain", graded)["answers"] == {"q1": "B"}
        assert grader.calls == [uid, uid]
        assert [a.answers for a in stored(engine)] == [{"q1": "B"}]

    run(scenario)


@pytest.mark.parametrize(("first_mode", "second_mode"), MODE_PAIRS)
@pytest.mark.parametrize(
    ("failure", "status", "body", "logged"),
    [
        (
            AiGatewayError(429, "模型额度不足", "rate_limited"),
            429,
            {"detail": "模型额度不足", "error_code": "rate_limited"},
            0,
        ),
        (RuntimeError("boom"), 500, None, 1),
    ],
    ids=["gateway", "unexpected"],
)
def test_failed_grading_reaches_every_waiter_and_can_be_retried(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    first_mode: str,
    second_mode: str,
    failure: Exception,
    status: int,
    body: dict | None,
    logged: int,
) -> None:
    engine, client, uid, quiz, payload = setup_quiz(tmp_path)

    def check(mode: str, response: httpx.Response) -> None:
        if mode == "plain":
            assert response.status_code == status
            if body:
                assert response.json() == body
            return
        frames = _frames(response.text)
        assert [f["data"].get("phase", f["event"]) for f in frames] == [
            "grading",
            "error",
        ]
        expected = (
            {
                "message": body["detail"],
                "status_code": status,
                "error_code": body["error_code"],
            }
            if body
            else {"message": forest.GRADING_FAILED, "status_code": status}
        )
        assert frames[-1]["data"] == expected

    async def scenario() -> None:
        with stubbed(failure) as (grader, arrivals):
            async with http_client(client.app) as http:
                first = submit(http, first_mode, uid, quiz.quiz_id, payload)
                await grader.called.acquire()
                second = submit(http, second_mode, uid, quiz.quiz_id, payload)
                await arrivals.wait(2)
                grader.release.set()
                responses = await asyncio.gather(first, second)
                assert grader.calls == [uid]
                assert stored(engine) == []
                assert forest._IN_FLIGHT == {}
                retry = await submit(http, first_mode, uid, quiz.quiz_id, payload)

        check(first_mode, responses[0])
        check(second_mode, responses[1])
        assert attempt_of(first_mode, retry)["score"] == 82
        assert grader.calls == [uid, uid]
        assert len(stored(engine)) == 1
        messages = [record.getMessage() for record in caplog.records]
        assert messages.count("forest grading failed") == logged

    run(scenario)


def test_failed_save_reaches_every_waiter_and_can_be_retried(tmp_path: Path) -> None:
    engine, client, uid, quiz, payload = setup_quiz(tmp_path)
    persist = forest.persist_submission
    failures = [HTTPException(status_code=409, detail="题目已更新")]

    def failing_persist(*args):
        if failures:
            raise failures.pop()
        return persist(*args)

    async def scenario() -> None:
        with stubbed() as (grader, arrivals):
            async with http_client(client.app) as http:
                first = submit(http, "stream", uid, quiz.quiz_id, payload)
                await grader.called.acquire()
                second = submit(http, "plain", uid, quiz.quiz_id, payload)
                await arrivals.wait(2)
                grader.release.set()
                streamed, plain = await asyncio.gather(first, second)
                retry = await submit(http, "stream", uid, quiz.quiz_id, payload)

        frames = _frames(streamed.text)
        assert [f["data"].get("phase", f["event"]) for f in frames] == [
            "grading",
            "analyzing",
            "error",
        ]
        assert frames[-1]["data"] == {"message": "题目已更新", "status_code": 409}
        assert (plain.status_code, plain.json()) == (409, {"detail": "题目已更新"})
        assert attempt_of("stream", retry)["score"] == 82
        assert grader.calls == [uid, uid]
        assert len(stored(engine)) == 1

    with patch.object(forest, "persist_submission", failing_persist):
        run(scenario)


async def settle() -> None:
    """让事件循环跑完已就绪的回调。期间没有网络参与，工作线程也被挡住，结果确定。"""
    for _ in range(100):
        await asyncio.sleep(0)


async def stream_then_disconnect(
    app, quiz_id: str, uid: str, payload, phase: str
) -> list[str]:
    """像 uvicorn 一样直接调用应用：收到 phase 帧、服务端停下来等结果后断开。

    httpx 的 ASGI 传输要等响应结束才返回，模拟不了中途断开。返回断开前收到的阶段。
    """
    path = attempts_path(quiz_id, "stream")
    headers = {**_auth_headers(uid), "content-type": "application/json"}
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
        "client": ("127.0.0.1", 1),
        "server": ("testserver", 80),
    }
    body = json.dumps(payload.model_dump(mode="json")).encode()
    incoming = [{"type": "http.request", "body": body, "more_body": False}]
    received = bytearray()
    seen = asyncio.Event()

    async def receive() -> dict:
        if incoming:
            return incoming.pop()
        await seen.wait()
        await settle()
        return {"type": "http.disconnect"}

    async def send(message: dict) -> None:
        received.extend(message.get("body", b""))
        if f'"phase": "{phase}"'.encode() in received:
            seen.set()

    await app(scope, receive, send)
    return [f["data"].get("phase", f["event"]) for f in _frames(received.decode())]


def recovery_path(quiz_id: str, payload) -> str:
    return f"/api/forest/quizzes/{quiz_id}/submissions/{payload.client_submission_id}"


@pytest.mark.parametrize("retry_while_grading", [False, True])
def test_disconnected_stream_still_saves_the_grade(
    tmp_path: Path, retry_while_grading: bool
) -> None:
    engine, client, uid, quiz, payload = setup_quiz(tmp_path)

    async def scenario() -> None:
        with stubbed() as (grader, arrivals):
            async with http_client(client.app) as http:
                phases = await stream_then_disconnect(
                    client.app, quiz.quiz_id, uid, payload, "grading"
                )
                # 请求已经结束，批改还没有。
                assert phases == ["grading"]
                task = arrivals.flights[0].task
                assert not task.done()

                if retry_while_grading:
                    retry = submit(http, "stream", uid, quiz.quiz_id, payload)
                    await arrivals.wait(2)
                    grader.release.set()
                    attempt_of("stream", await retry)
                else:
                    grader.release.set()
                    await task  # 没有任何请求在等

                recovered = await http.get(
                    recovery_path(quiz.quiz_id, payload), headers=_auth_headers(uid)
                )
                replay = await submit(http, "plain", uid, quiz.quiz_id, payload)

        assert recovered.status_code == 200, recovered.text
        assert recovered.json()["attempt"] == attempt_of("plain", replay)
        assert recovered.json()["attempt"]["score"] == 81
        assert grader.calls == [uid]
        assert len(stored(engine)) == 1

    run(scenario)


def test_disconnect_while_saving_does_not_affect_other_waiters(tmp_path: Path) -> None:
    engine, client, uid, quiz, payload = setup_quiz(tmp_path)
    finish = threading.Event()
    persist = forest.persist_submission

    def held_persist(*args):
        assert finish.wait(10)
        return persist(*args)

    async def scenario() -> None:
        with stubbed() as (grader, arrivals):
            async with http_client(client.app) as http:
                leaving = asyncio.create_task(
                    stream_then_disconnect(
                        client.app, quiz.quiz_id, uid, payload, "analyzing"
                    )
                )
                await grader.called.acquire()
                staying = submit(http, "plain", uid, quiz.quiz_id, payload)
                await arrivals.wait(2)
                grader.release.set()
                assert await leaving == ["grading", "analyzing"]
                finish.set()
                response = await staying

        assert attempt_of("plain", response)["score"] == 81
        assert grader.calls == [uid]
        assert len(stored(engine)) == 1

    with patch.object(forest, "persist_submission", held_persist):
        run(scenario)


def add_student(engine, uid: str):
    _seed_forest_data(engine.url.render_as_string(hide_password=False), uid)
    with Session(engine) as session:
        return generate_or_read_quiz(
            session, uid, "year_3_course_2", "1", QUESTIONS, regenerate=False
        )


def test_students_sharing_a_submission_id_are_graded_separately(tmp_path: Path) -> None:
    engine, client, uid, quiz, payload = setup_quiz(tmp_path)
    other_uid = "forest-user-2"
    other_quiz = add_student(engine, other_uid)
    assert other_quiz.quiz_version == quiz.quiz_version  # 提交内容逐字相同

    async def scenario() -> None:
        with stubbed() as (grader, _arrivals):
            async with http_client(client.app) as http:
                first = submit(http, "plain", uid, quiz.quiz_id, payload)
                await grader.called.acquire()
                second = submit(http, "stream", other_uid, other_quiz.quiz_id, payload)
                await grader.called.acquire()  # 两次批改同时在进行
                grader.release.set()
                mine, theirs = await asyncio.gather(first, second)

        assert grader.calls == [uid, other_uid]
        assert attempt_of("plain", mine)["score"] == 81
        assert attempt_of("stream", theirs)["score"] == 82
        assert sorted(a.user_uid for a in stored(engine)) == [uid, other_uid]

    run(scenario)


@pytest.mark.parametrize("mode", ["plain", "stream"])
def test_rejected_submission_keeps_its_http_status(tmp_path: Path, mode: str) -> None:
    engine, client, uid, quiz, payload = setup_quiz(tmp_path)
    stale = payload.model_copy(update={"quiz_version": "0" * 64})

    async def scenario() -> None:
        with stubbed() as (grader, _arrivals):
            async with http_client(client.app) as http:
                response = await submit(http, mode, uid, quiz.quiz_id, stale)

        assert response.status_code == 409
        assert response.headers["content-type"] == "application/json"
        assert grader.calls == []
        assert stored(engine) == []

    run(scenario)
