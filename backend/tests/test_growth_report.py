from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, create_engine, select

from app.main import create_app
from app.models import (
    ChapterProgress,
    ChapterQuiz,
    ChapterQuizAttempt,
    ChapterWeakness,
    KnowledgeGap,
    Textbook,
    TextbookSectionContent,
    UserCourseKnowledgeOutline,
    UserYearLearningPath,
)
from app.report_schemas import EvidenceRequest, ReportNarrative
from app.services.forest_ai_service import report_evidence, report_validate
from app.services.growth_report_context import (
    build_report_context,
    read_report_evidence,
)
from app.services.growth_report_service import (
    _validate_numbers,
    validate_narrative,
)
from tests.postgres import postgresql_test_url
from tests.test_canopy_api import _outline, _path, _register


class ModelDouble:
    def __init__(self, outputs):
        self.outputs = iter(outputs)
        self.prompts = []

    def with_structured_output(self, schema):
        return self

    async def ainvoke(self, messages):
        self.prompts.append(messages)
        value = next(self.outputs)
        if isinstance(value, Exception):
            raise value
        return value


@pytest.fixture
def report_db(tmp_path: Path):
    url = postgresql_test_url(tmp_path, "growth-report")
    client = TestClient(create_app(database_url=url))
    token, uid = _register(client, "report@example.com")
    _, other = _register(client, "other-report@example.com")
    engine = create_engine(url)
    with Session(engine) as session:
        session.add(
            UserYearLearningPath(user_uid=uid, grade_year="year_1", path_data=_path())
        )
        session.add(
            UserCourseKnowledgeOutline(
                user_uid=uid,
                course_id="year_1_course_1",
                grade_year="year_1",
                course_name="编程基础",
                outline_data=_outline("year_1_course_1", "year_1", "编程基础"),
            )
        )
        for owner, quiz_id in ((uid, "quiz-own"), (other, "quiz-secret")):
            session.add(
                ChapterQuiz(
                    quiz_id=quiz_id,
                    questions=[{"question_id": "q1", "prompt": "检查循环边界"}],
                    user_uid=owner,
                    course_node_id="year_1_course_1",
                    chapter_id="1",
                )
            )
        session.commit()
        now = datetime.now(timezone.utc)
        for index, score in enumerate((40, 85)):
            session.add(
                ChapterQuizAttempt(
                    attempt_id=f"own-{index}",
                    quiz_id="quiz-own",
                    user_uid=uid,
                    score=score,
                    passed=score > 70,
                    created_at=now + timedelta(seconds=index),
                    answers={"q1": {"text": "循环", "data_url": "SECRET_IMAGE_BYTES"}},
                    grading_result={
                        "summary": "循环边界需要检查",
                        "question_results": [
                            {
                                "question_id": "q1",
                                "feedback": "识别了循环条件",
                                "score": score,
                            }
                        ],
                    },
                )
            )
        session.add(
            ChapterQuizAttempt(
                attempt_id="secret",
                quiz_id="quiz-secret",
                user_uid=other,
                score=99,
                answers={"secret": "PRIVATE"},
            )
        )
        session.add(
            ChapterProgress(
                user_uid=uid,
                course_node_id="year_1_course_1",
                chapter_id="1",
                state="passed",
                best_score=85,
            )
        )
        session.add(
            ChapterWeakness(
                weakness_id="weak",
                user_uid=uid,
                course_node_id="year_1_course_1",
                chapter_id="1",
                knowledge_point_id="loop",
                knowledge_point_name="循环",
                consumed=True,
            )
        )
        session.commit()
        yield session, uid, client, token
    engine.dispose()


def narrative():
    return {
        "overview": "你已开始通过测验检验学习成果。",
        "strengths": [
            {
                "title": "完成章节测验",
                "body": "已有通过测验的记录。",
                "evidence_ids": ["quiz:quiz-own"],
            }
        ],
        "improvements": [],
        "actions": [
            {
                "title": "复习循环",
                "body": "回到课程检查循环边界。",
                "check": "写出边界条件并完成练习。",
                "course_id": "year_1_course_1",
                "evidence_ids": ["path:year_1_course_1"],
            }
        ],
    }


def test_context_statistics_isolation_and_consumed_meaning(report_db):
    session, uid, _, _ = report_db
    context = build_report_context(session, uid)
    assert context.stats.model_dump() == {
        "passed_chapters": 1,
        "tested_chapters": 1,
        "attempts": 2,
    }
    assert "quiz:quiz-secret" not in context.evidence
    assert "weakness:weak" in context.evidence
    assert "不代表已经解决" in context.evidence["weakness:weak"].detail
    detail = read_report_evidence(
        session,
        uid,
        context,
        EvidenceRequest(tool="read_quiz", evidence_id="quiz:quiz-own"),
    )
    assert "SECRET_IMAGE_BYTES" not in detail and "PRIVATE" not in detail
    assert "循环边界" in detail
    with pytest.raises(ValueError):
        read_report_evidence(
            session,
            uid,
            context,
            EvidenceRequest(tool="read_quiz", evidence_id="quiz:quiz-secret"),
        )
    with pytest.raises(ValueError):
        read_report_evidence(
            session,
            uid,
            context,
            EvidenceRequest(tool="read_textbook", evidence_id="quiz:quiz-own"),
        )


def test_textbook_tool_is_published_bound_and_read_only(report_db):
    session, uid, _, _ = report_db
    outline = session.get(UserCourseKnowledgeOutline, (uid, "year_1_course_1"))
    data = dict(outline.outline_data)
    data["sections"] = [
        dict(
            data["sections"][0],
            source_textbook_id="book",
            source_section_ids=["section"],
            source_textbook_title="测试教材",
        )
    ]
    outline.outline_data = data
    session.add(outline)
    session.add(Textbook(textbook_id="book", source_id="source", title="测试教材"))
    session.add(
        TextbookSectionContent(
            section_content_id="content",
            textbook_id="book",
            section_id="section",
            title="循环",
            content_zh="循环的定义",
        )
    )
    session.commit()
    context = build_report_context(session, uid)
    request = EvidenceRequest(
        tool="read_textbook", evidence_id="textbook:year_1_course_1:1"
    )
    assert "未发布" in read_report_evidence(session, uid, context, request)
    book = session.get(Textbook, "book")
    book.student_availability_status = "published"
    session.add(book)
    session.commit()
    assert "循环的定义" in read_report_evidence(session, uid, context, request)
    evidence_id = "textbook:year_1_course_1:1"
    read = report_evidence(session, uid, "read_textbook", evidence_id)
    assert read["ok"] is True
    draft = narrative()
    draft["actions"][0]["evidence_ids"] = [evidence_id]
    verified = report_validate(
        session, uid, draft, {evidence_id: read["text"], **_quiz_details(session, uid)}
    )
    assert verified["ok"] is True
    assert "循环的定义" in next(
        item["detail"]
        for item in verified["report"]["evidence"]
        if item["id"] == evidence_id
    )
    book.student_availability_status = "unpublished"
    session.add(book)
    session.commit()
    assert report_evidence(session, uid, "read_textbook", evidence_id)["ok"] is False
    assert (
        report_validate(
            session,
            uid,
            draft,
            {evidence_id: read["text"], **_quiz_details(session, uid)},
        )["ok"]
        is False
    )
    assert not session.new and not session.dirty
    assert not session.exec(select(KnowledgeGap)).all()


@pytest.mark.parametrize("change", ["reference", "course", "strength"])
def test_rejects_invalid_report_links(report_db, change):
    session, uid, _, _ = report_db
    output = narrative()
    if change == "reference":
        output["actions"][0]["evidence_ids"] = ["quiz:quiz-secret"]
    elif change == "course":
        output["actions"][0]["course_id"] = "unknown-course"
    else:
        output["strengths"][0]["evidence_ids"] = ["path:year_1_course_1"]
    with pytest.raises(ValueError):
        validate_narrative(
            ReportNarrative.model_validate(output),
            build_report_context(session, uid),
            set(),
        )


def test_numeric_check_distinguishes_observations_from_proposed_exercises():
    output = narrative()
    output["actions"][0]["check"] = "完成5道练习，测试输入0和1。"
    _validate_numbers(ReportNarrative.model_validate(output), '{"attempts": 2}')
    output["overview"] = "你已完成999次测验。"
    with pytest.raises(ValueError, match="999"):
        _validate_numbers(ReportNarrative.model_validate(output), '{"attempts": 2}')


def _quiz_details(session, uid):
    return {
        "quiz:quiz-own": report_evidence(session, uid, "read_quiz", "quiz:quiz-own")[
            "text"
        ]
    }


def test_report_validate_accepts_a_grounded_narrative(report_db):
    session, uid, _, _ = report_db
    result = report_validate(session, uid, narrative(), _quiz_details(session, uid))
    assert result["ok"] is True
    assert result["report"]["stats"]["attempts"] == 2
    invalid = narrative()
    invalid["overview"] = "最近测验得了 40 分"
    assert not report_validate(session, uid, invalid, _quiz_details(session, uid))["ok"]
    assert len(result["report"]["evidence"]) == 2


def test_report_validate_explains_bad_references(report_db):
    session, uid, _, _ = report_db
    invalid = narrative()
    invalid["strengths"][0]["evidence_ids"] = ["]quiz:quiz-own"]
    result = report_validate(session, uid, invalid, _quiz_details(session, uid))
    assert result["ok"] is False
    assert "允许的证据 ID" in result["issue"]
    unknown = narrative()
    unknown["actions"][0]["course_id"] = "unknown-course"
    assert (
        report_validate(session, uid, unknown, _quiz_details(session, uid))["ok"]
        is False
    )


def test_report_validate_without_attempts_rejects_strengths(report_db):
    session, _, client, _ = report_db
    _, uid = _register(client, "empty-report@example.com")
    empty = {
        "overview": "尚无学习记录，学习表现待测验验证。",
        "strengths": [],
        "improvements": [],
        "actions": [],
    }
    assert report_validate(session, uid, empty, {})["ok"] is True
    empty["overview"] = "最近测验得了 88 分"
    assert report_validate(session, uid, empty, {})["ok"] is False
    assert report_validate(session, uid, narrative(), {})["ok"] is False


def test_report_evidence_is_limited_to_the_catalog(report_db):
    session, uid, _, _ = report_db
    ok = report_evidence(session, uid, "read_quiz", "quiz:quiz-own")
    assert ok["ok"] is True and "循环边界" in ok["text"]
    assert report_evidence(session, uid, "read_quiz", "quiz:quiz-secret")["ok"] is False


def test_report_long_questions_and_changed_versions(report_db):
    import json

    from app.services.forest_progress_service import quiz_version

    session, uid, _, _ = report_db
    quiz = session.get(ChapterQuiz, "quiz-own")
    quiz.questions = [{"question_id": "q1", "prompt": "长题" * 3000}]
    old = session.get(ChapterQuizAttempt, "own-0")
    old.quiz_version = "obsolete"
    old.answers = {"q1": "不应匹配"}
    newest = session.get(ChapterQuizAttempt, "own-1")
    newest.quiz_version = quiz_version(quiz.questions)
    newest.answers = {"q1": "最新作答" + "很长" * 2000}
    newest.grading_result = {
        "summary": "独立反馈",
        "question_results": [
            {"question_id": "q1", "score": 85, "feedback": "判分依据"}
        ],
    }
    session.commit()
    detail = report_evidence(session, uid, "read_quiz", "quiz:quiz-own")["text"]
    assert "最新作答" in detail and "判分依据" in detail and "不应匹配" not in detail
    parsed = json.loads(detail)
    assert parsed["questions"][0]["prompt"]["truncated"]
    assert parsed["attempts"][1]["score"] == 40
    assert not parsed["attempts"][1]["current_version"]


def test_strength_needs_matching_answer_and_graded_feedback(report_db):
    session, uid, _, _ = report_db
    assert not report_validate(session, uid, narrative(), {})["ok"]
    for i in range(2):
        attempt = session.get(ChapterQuizAttempt, f"own-{i}")
        attempt.grading_result = {
            "question_results": [
                {"question_id": "other", "feedback": "ok", "score": 30}
            ]
        }
    session.commit()
    details = _quiz_details(session, uid)
    assert not report_validate(session, uid, narrative(), details)["ok"]
    draft = narrative()
    draft["strengths"] = []
    assert report_validate(session, uid, draft, details)["ok"]


def test_numeric_claims_stay_with_one_quiz_and_one_attempt(report_db):
    session, uid, _, _ = report_db
    session.add(
        ChapterQuiz(
            quiz_id="another",
            user_uid=uid,
            course_node_id="year_1_course_1",
            chapter_id="2",
        )
    )
    session.commit()
    session.add(
        ChapterQuizAttempt(
            attempt_id="new",
            quiz_id="another",
            user_uid=uid,
            score=40,
            created_at=datetime.now(timezone.utc) + timedelta(minutes=1),
        )
    )
    session.commit()
    details = _quiz_details(session, uid)
    draft = narrative()
    draft["overview"] = "最近测验成绩为 85"
    assert not report_validate(session, uid, draft, details)["ok"]
    draft["overview"] = "累计作答 3 次，最近测验得了 40 分。"
    draft["strengths"][0]["body"] = "首次 40 分，最近得分 85。"
    draft["actions"][0]["check"] = "完成 5 次练习，目标达到 95 分。"
    assert report_validate(session, uid, draft, details)["ok"]
    draft["actions"][0]["body"] = "上次测验考了 85 分。"
    assert not report_validate(session, uid, draft, details)["ok"]
    draft["actions"] = []
    draft["strengths"][0]["evidence_ids"].append("quiz:another")
    assert not report_validate(session, uid, draft, details)["ok"]
    draft["strengths"][0]["evidence_ids"] = ["quiz:quiz-own"]
    draft["strengths"][0]["body"] = "最近得分 40，首次得分 85。"
    assert not report_validate(session, uid, draft, details)["ok"]


def test_report_preview_is_valid_and_continuations_are_revalidated(report_db):
    import json

    from app.services.forest_progress_service import quiz_version

    session, uid, _, _ = report_db
    quiz = session.get(ChapterQuiz, "quiz-own")
    body = '内容"\\\n' * 1800
    quiz.questions = [{"question_id": f"q{i}", "prompt": body} for i in range(3)]
    for i in range(3):
        row = session.get(ChapterQuizAttempt, f"own-{i}")
        if row is None:
            row = ChapterQuizAttempt(
                attempt_id="own-2", quiz_id=quiz.quiz_id, user_uid=uid, score=80
            )
            session.add(row)
        row.quiz_version = quiz_version(quiz.questions)
        row.answers = {q["question_id"]: body for q in quiz.questions}
        row.grading_result = {
            "summary": body,
            "question_results": [
                {"question_id": q["question_id"], "feedback": body, "score": 10}
                for q in quiz.questions
            ],
        }
    session.commit()
    details = _quiz_details(session, uid)
    raw = details["quiz:quiz-own"]
    assert len(raw) <= 7500
    preview = json.loads(raw)
    assert len(preview["attempts"]) == 3
    for record in preview["attempts"]:
        assert len(record["feedback"]) == len(record["answers"]) == 3
    start = preview["attempts"][0]["answers"]["q2"]
    more = report_evidence(
        session, uid, "read_quiz", "quiz:quiz-own", start["next_cursor"]
    )
    part = json.loads(more["text"])
    assert start["text"] + part["text"] == body[: part["next_offset"]]
    assert not report_evidence(
        session, uid, "read_quiz", "quiz:quiz-own", "p0.99999999"
    )["ok"]
    assert not report_evidence(
        session, uid, "read_quiz", "quiz:quiz-secret", start["next_cursor"]
    )["ok"]
    assert not report_validate(
        session, uid, narrative(), {more["detail_id"]: more["text"]}
    )["ok"]
    details[more["detail_id"]] = more["text"]
    assert report_validate(session, uid, narrative(), details)["ok"]
    details[more["detail_id"]] += "tampered"
    assert not report_validate(session, uid, narrative(), details)["ok"]
