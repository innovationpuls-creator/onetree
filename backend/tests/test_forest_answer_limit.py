from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import forest
from app.services import forest_submission_service


@pytest.mark.parametrize("suffix", ["/attempts", "/attempts/stream"])
@pytest.mark.parametrize("question_type", ["code", "short_answer"])
def test_written_answer_limit_is_checked_before_grading(
    monkeypatch: pytest.MonkeyPatch, suffix: str, question_type: str
) -> None:
    questions = [
        {"question_id": "image", "type": "image_upload"},
        {"question_id": "written", "type": question_type},
    ]
    uid = "student"
    session = Mock()
    session.get.return_value = SimpleNamespace(user_uid=uid, questions=questions)

    def get_current_user():
        return SimpleNamespace(uid=uid)

    def session_dependency():
        yield session

    async def run_db(_factory, operation, *args):
        return operation(session, *args)

    grading = AsyncMock(return_value={})
    attempt = {
        "attempt_id": "attempt",
        "quiz_id": "quiz",
        "score": 71,
        "passed": True,
        "answers": {},
        "grading_result": {},
        "created_at": "2026-01-01T00:00:00Z",
    }
    persist = Mock(return_value={"attempt": attempt})
    monkeypatch.setattr(forest, "create_get_current_user", lambda _: get_current_user)
    monkeypatch.setattr(forest, "run_db", run_db)
    monkeypatch.setattr(forest, "grade_quiz_answers", grading)
    monkeypatch.setattr(forest, "persist_submission", persist)
    monkeypatch.setattr(forest_submission_service, "validate_quiz_context", Mock())
    app = FastAPI()
    app.include_router(forest.create_forest_router(session_dependency))

    # Starts with indentation and ends with a newline. Each emoji uses two UTF-16 units.
    boundary = "  " + "😀" * 3996 + "结论=正确\n"
    answers = {
        "written": boundary,
        "image": {"data_url": "data:image/png;base64,iVBORw0KGgoA" + "A" * 9000},
    }
    path = f"/api/forest/quizzes/quiz{suffix}"

    with TestClient(app) as client:
        response = client.post(
            path, json={"answers": {**answers, "written": boundary + " "}}
        )
        assert response.status_code == 422
        assert response.json()["detail"].startswith("第 2 题答案长度为 8001 字符")
        grading.assert_not_awaited()
        persist.assert_not_called()

        response = client.post(path, json={"answers": answers})
        assert response.status_code == 200
        if suffix.endswith("/stream"):
            assert "event: done" in response.text
        grading.assert_awaited_once_with(uid, questions, answers)
        persist.assert_called_once()


@pytest.mark.parametrize(
    "answers",
    [
        {"stray": "A"},
        {"text": 12},
        {"choice": "B"},
        {"image": {"data_url": "bad"}},
        {"text": {"text": "x"}},
    ],
)
def test_rejects_malformed_answers(answers):
    from fastapi import HTTPException

    questions = [
        {
            "question_id": "choice",
            "type": "single_choice",
            "options": [{"option_id": "A", "text": "甲"}],
        },
        {"question_id": "text", "type": "short_answer"},
        {"question_id": "image", "type": "image_upload"},
    ]
    with pytest.raises(HTTPException) as error:
        forest_submission_service._validate_answer_shape(questions, answers)
    assert error.value.status_code == 422
