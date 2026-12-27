"""Isolated real-API browser fixture; only model grading is deterministic."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import Response
from sqlalchemy.engine import make_url
from sqlmodel import Session, create_engine, delete

from app.core.security import hash_password
from app.main import create_app
from app.models import (
    ChapterProgress,
    ChapterQuizAttempt,
    User,
    UserCourseKnowledgeOutline,
    UserCustomModel,
    UserModelPreferences,
    UserModelProvider,
    UserProfile,
)
from app.orchestration.grade_contract import REQUIRED_CONFIRMED_INFO_KEYS
from app.services.forest_service import generate_or_read_quiz
from tests.postgres import postgresql_test_url
from tests.test_forest_api import _seed_forest_data

_fixture_directory = TemporaryDirectory(prefix="onetree-student-e2e-")


def create_student_e2e_app():
    database_url = os.environ.get("ONETREE_STUDENT_E2E_DATABASE_URL", "")
    if not database_url or not (make_url(database_url).database or "").endswith(
        "_test"
    ):
        raise RuntimeError(
            "Set ONETREE_STUDENT_E2E_DATABASE_URL "
            "to a dedicated *_test PostgreSQL database"
        )
    os.environ["DATABASE_URL"] = database_url
    os.environ["TEST_DATABASE_URL"] = database_url
    url = postgresql_test_url(Path(_fixture_directory.name), "student-browser-api")
    app = create_app(database_url=url)
    uid = _seed_forest_data(url)
    with Session(create_engine(url)) as session:
        user = session.get(User, uid)
        user.password_hash = hash_password("student-password")
        session.add(user)
        # 画像完整，萌芽首页才会给出当前课程的下一步，浏览器用例从那里进入学习。
        session.add(
            UserProfile(
                user_uid=uid,
                profile_data={
                    "type": "basic_profile",
                    "stage": "generated",
                    "confirmed_info": {
                        **dict.fromkeys(REQUIRED_CONFIRMED_INFO_KEYS, "未填写"),
                        "current_grade": "大三",
                        "major": "软件工程",
                    },
                    "text": "大三，软件工程专业。",
                },
                profile_text="大三，软件工程专业。",
            )
        )
        # 配置可用的默认模型，避免萌芽首页停在“先配置模型”。
        session.add(
            UserModelProvider(
                id="e2e-provider",
                user_uid=uid,
                provider_id="e2e-relay",
                display_name="E2E Relay",
                is_builtin=False,
                protocol="openai-completions",
                base_url="http://127.0.0.1:8001/unused",
                auth_type="api_key",
                enabled=True,
            )
        )
        session.add(
            UserCustomModel(
                id="e2e-model",
                user_uid=uid,
                provider_id="e2e-relay",
                model_id="e2e-chat",
                display_name="E2E Chat",
                supports_tools=True,
                enabled=True,
            )
        )
        session.add(
            UserModelPreferences(
                user_uid=uid,
                default_model_ref={"provider_id": "e2e-relay", "model_id": "e2e-chat"},
            )
        )
        outline_row = session.get(UserCourseKnowledgeOutline, (uid, "year_3_course_2"))
        outline = dict(outline_row.outline_data)
        base_section_meta = {
            "source_textbook_id": "",
            "source_textbook_title": "",
            "source_section_ids": [],
            "source_section_titles": [],
            "source_content_chars": 0,
        }
        sections = [
            {
                "section_id": "1",
                "parent_section_id": None,
                "depth": 1,
                "title": "第一章：需求拆解",
                "order_index": 1,
                "description": "确认功能边界与验收标准。",
                "key_knowledge_points": ["功能边界", "验收标准"],
                **base_section_meta,
            },
            {
                "section_id": "1.1",
                "parent_section_id": "1",
                "depth": 2,
                "title": "功能边界与验收标准",
                "order_index": 2,
                "description": "确认功能边界与验收标准。",
                "key_knowledge_points": ["功能边界", "验收标准"],
                **base_section_meta,
            },
            {
                "section_id": "1.2",
                "parent_section_id": "1",
                "depth": 2,
                "title": "需求拆分示例",
                "order_index": 3,
                "description": "把业务目标拆解为可验收模块。",
                "key_knowledge_points": ["需求拆分"],
                **base_section_meta,
            },
            {
                "section_id": "2",
                "parent_section_id": None,
                "depth": 1,
                "title": "第二章：工具编排",
                "order_index": 4,
                "description": "编排工具调用。",
                "key_knowledge_points": ["工具编排"],
                **base_section_meta,
            },
            {
                "section_id": "2.1",
                "parent_section_id": "2",
                "depth": 2,
                "title": "工具调用设计",
                "order_index": 5,
                "description": "编排工具调用。",
                "key_knowledge_points": ["工具编排"],
                **base_section_meta,
            },
        ]
        outline["sections"] = sections
        ready_section_ids = {"1", "1.1", "2", "2.1"}
        outline["section_composed_markdowns"] = {
            section["section_id"]: {
                "section_id": section["section_id"],
                "parent_section_id": section["parent_section_id"],
                "title": section["title"],
                "markdown": section["description"],
                "blocks": [{"type": "markdown", "markdown": section["description"]}],
                "generated_at": "2026-10-10T00:00:00Z",
            }
            for section in sections
            if section["section_id"] in ready_section_ids
        }
        outline["section_resource_checkpoints"] = {
            "1.1": {"compose": {"status": "completed"}},
            "2.1": {"compose": {"status": "completed"}},
        }
        outline_row.outline_data = outline
        session.add(outline_row)
        session.commit()
        generate_or_read_quiz(
            session,
            uid,
            "year_3_course_2",
            "1",
            [
                {
                    "question_id": "choice",
                    "type": "single_choice",
                    "prompt": "选择正确答案",
                    "options": [{"option_id": "A", "text": "正确答案"}],
                    "correct_option_id": "A",
                    "points": 100,
                }
            ],
            regenerate=False,
        )

    import app.api.forest as forest_api

    async def grade(*_args, **_kwargs):
        return {"score": 100, "question_results": [], "summary": "通过"}

    forest_api.grade_quiz_answers = grade
    engine = create_engine(url)

    @app.post("/__e2e__/reset", status_code=204)
    def reset_e2e_progress() -> Response:
        # Each viewport test starts with chapter 1 unattempted.
        with Session(engine) as session:
            session.exec(
                delete(ChapterQuizAttempt).where(ChapterQuizAttempt.user_uid == uid)
            )
            session.exec(delete(ChapterProgress).where(ChapterProgress.user_uid == uid))
            session.commit()
        return Response(status_code=204)

    return app
