import csv
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, create_engine, select, text

from app.core.security import PASSWORD_BYTE_LIMIT_MESSAGE
from app.main import create_app
from app.models import (
    ChapterProgress,
    ChapterQuiz,
    ChapterQuizAttempt,
    CourseResourceQuality,
    CultivationProgram,
    KnowledgeGap,
    KnowledgeGapFollow,
    KnowledgeGapNotice,
    User,
    UserCourseKnowledgeOutline,
    UserYearLearningPath,
)
from app.schemas import LoginRequest
from app.services.forest_service import generate_or_read_quiz
from tests.personal_model_fixtures import personal_model_rows
from tests.postgres import postgresql_test_url


def make_client(tmp_path: Path, monkeypatch) -> TestClient:
    monkeypatch.setenv("ADMIN_USERNAME", "admin")
    monkeypatch.setenv("ADMIN_IDENTIFIER", "13297540721")
    monkeypatch.setenv("ADMIN_PASSWORD", "123456")
    database_url = postgresql_test_url(tmp_path, "admin-test")
    return TestClient(create_app(database_url=database_url))


def login_token(client: TestClient, account: str, password: str) -> str:
    response = client.post(
        "/api/auth/login",
        json={"account": account, "password": password},
    )
    assert response.status_code == 200
    return response.json()["access_token"]


def test_admin_can_manage_accounts(tmp_path: Path, monkeypatch) -> None:
    client = make_client(tmp_path, monkeypatch)
    token = login_token(client, "13297540721", "123456")
    headers = {"Authorization": f"Bearer {token}"}

    create_response = client.post(
        "/api/admin/accounts",
        headers=headers,
        json={
            "username": "管理员用户",
            "identifier": "admin-api-test@example.com",
            "password": "admin-password-123",
            "role": "admin",
            "is_active": True,
            "school": "南山大学",
            "major": "软件工程",
            "class_name": "一班",
        },
    )

    assert create_response.status_code == 201
    created = create_response.json()
    assert created["username"] == "管理员用户"
    assert created["role"] == "admin"
    assert created["is_active"] is True

    list_response = client.get("/api/admin/accounts", headers=headers)
    assert list_response.status_code == 200
    assert any(
        account["identifier"] == "admin-api-test@example.com"
        for account in list_response.json()
    )

    update_response = client.put(
        f"/api/admin/accounts/{created['uid']}",
        headers=headers,
        json={
            "username": "教师用户二号",
            "identifier": "teacher-admin-api-2@example.com",
            "password": "teacher-password-456",
            "role": "student",
            "is_active": False,
            "school": "南山大学",
            "major": "软件工程",
            "class_name": "二班",
        },
    )

    assert update_response.status_code == 200
    updated = update_response.json()
    assert updated["username"] == "教师用户二号"
    assert updated["identifier"] == "teacher-admin-api-2@example.com"
    assert updated["role"] == "student"
    assert updated["is_active"] is False

    delete_response = client.delete(
        f"/api/admin/accounts/{created['uid']}", headers=headers
    )
    assert delete_response.status_code == 204

    final_list_response = client.get("/api/admin/accounts", headers=headers)
    assert final_list_response.status_code == 200
    assert all(
        account["uid"] != created["uid"] for account in final_list_response.json()
    )


def test_admin_rejects_class_name_equal_to_identifier(
    tmp_path: Path, monkeypatch
) -> None:
    client = make_client(tmp_path, monkeypatch)
    token = login_token(client, "13297540721", "123456")
    headers = {"Authorization": f"Bearer {token}"}

    response = client.post(
        "/api/admin/accounts",
        headers=headers,
        json={
            "username": "错误班级",
            "identifier": "18771701100",
            "password": "student-password-123",
            "role": "student",
            "is_active": True,
            "school": "wc",
            "major": "计算机",
            "class_name": "18771701100",
        },
    )

    assert response.status_code == 422
    assert "班级不能填写登录标识" in response.text


def test_student_cannot_manage_accounts(tmp_path: Path, monkeypatch) -> None:
    client = make_client(tmp_path, monkeypatch)
    response = client.post(
        "/api/auth/register",
        json={
            "username": "学生用户",
            "identifier": "student-admin-api@example.com",
            "password": "student-password-123",
            "confirm_password": "student-password-123",
            "school": "南山大学",
            "major": "软件工程",
            "class_name": "一班",
        },
    )
    token = response.json()["access_token"]

    accounts_response = client.get(
        "/api/admin/accounts",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert accounts_response.status_code == 403
    assert accounts_response.json()["detail"] == "需要管理员权限"


def test_admin_batch_updates_accounts(tmp_path: Path, monkeypatch) -> None:
    client = make_client(tmp_path, monkeypatch)
    token = login_token(client, "13297540721", "123456")
    headers = {"Authorization": f"Bearer {token}"}
    first = client.post(
        "/api/admin/accounts",
        headers=headers,
        json={
            "username": "批量一号",
            "identifier": "batch-one@example.com",
            "password": "batch-password-123",
            "role": "student",
            "is_active": True,
            "school": "南山大学",
            "major": "软件工程",
            "class_name": "一班",
        },
    ).json()
    second = client.post(
        "/api/admin/accounts",
        headers=headers,
        json={
            "username": "批量二号",
            "identifier": "batch-two@example.com",
            "password": "batch-password-123",
            "role": "student",
            "is_active": True,
            "school": "南山大学",
            "major": "软件工程",
            "class_name": "一班",
        },
    ).json()

    deactivate_response = client.post(
        "/api/admin/accounts/batch",
        headers=headers,
        json={"action": "deactivate", "uids": [first["uid"], second["uid"]]},
    )
    assert deactivate_response.status_code == 200
    assert {
        account["is_active"]
        for account in deactivate_response.json()
        if account["uid"] in {first["uid"], second["uid"]}
    } == {False}

    role_response = client.post(
        "/api/admin/accounts/batch",
        headers=headers,
        json={
            "action": "set_role",
            "role": "admin",
            "uids": [first["uid"], second["uid"]],
        },
    )
    assert role_response.status_code == 200
    assert {
        account["role"]
        for account in role_response.json()
        if account["uid"] in {first["uid"], second["uid"]}
    } == {"admin"}

    delete_response = client.post(
        "/api/admin/accounts/batch",
        headers=headers,
        json={"action": "delete", "uids": [first["uid"], second["uid"]]},
    )
    assert delete_response.status_code == 200
    assert all(
        account["uid"] not in {first["uid"], second["uid"]}
        for account in delete_response.json()
    )


def test_admin_batch_delete_removes_forest_rows(tmp_path: Path, monkeypatch) -> None:
    client = make_client(tmp_path, monkeypatch)
    token = login_token(client, "13297540721", "123456")
    headers = {"Authorization": f"Bearer {token}"}
    created = client.post(
        "/api/admin/accounts",
        headers=headers,
        json={
            "username": "森林学员",
            "identifier": "forest-admin-delete@example.com",
            "password": "forest-password-123",
            "role": "student",
            "is_active": True,
            "school": "南山大学",
            "major": "软件工程",
            "class_name": "一班",
        },
    ).json()
    database_url = postgresql_test_url(tmp_path, "admin-test")
    engine = create_engine(database_url)

    with Session(engine) as session:
        session.add(
            UserYearLearningPath(
                user_uid=created["uid"],
                grade_year="year_3",
                learning_topic="AI",
                path_data={
                    "current_learning_course": {
                        "grade_id": "year_3",
                        "course_node_id": "year_3_course_2",
                    },
                    "grade_plans": {
                        "year_3": {
                            "course_nodes": [
                                {
                                    "course_node_id": "year_3_course_2",
                                    "course_or_chapter_theme": "AI Agent 开发",
                                    "course_goal": "掌握智能体开发",
                                }
                            ]
                        }
                    },
                },
            )
        )
        session.add(
            UserCourseKnowledgeOutline(
                user_uid=created["uid"],
                course_id="year_3_course_2",
                grade_year="year_3",
                course_name="AI Agent 开发",
                outline_data={
                    "course_id": "year_3_course_2",
                    "course_name": "AI Agent 开发",
                    "grade_year": "year_3",
                    "personalization_summary": "",
                    "sections": [
                        {
                            "section_id": "1",
                            "parent_section_id": None,
                            "depth": 1,
                            "title": "第一章",
                            "order_index": 1,
                            "description": "",
                            "key_knowledge_points": [],
                        }
                    ],
                    "learning_sequence": ["第一章"],
                    "total_estimated_hours": "1 小时",
                    "section_composed_markdowns": {},
                },
            )
        )
        session.commit()
        generate_or_read_quiz(
            session,
            created["uid"],
            "year_3_course_2",
            "1",
            [
                {
                    "question_id": "q1",
                    "type": "single_choice",
                    "prompt": "题目",
                    "options": [],
                    "points": 100,
                }
            ],
            regenerate=False,
        )
        quiz = session.exec(
            select(ChapterQuiz).where(ChapterQuiz.user_uid == created["uid"])
        ).one()
        session.add(
            ChapterQuizAttempt(
                attempt_id="attempt-admin-delete",
                quiz_id=quiz.quiz_id,
                user_uid=created["uid"],
                answers={"q1": "A"},
                score=100,
                passed=True,
                grading_result={"score": 100, "passed": True},
            )
        )
        session.add(
            CourseResourceQuality(
                user_uid=created["uid"],
                course_node_id="year_3_course_2",
                accuracy_score=90,
                difficulty_fit_score=88,
                completeness_score=92,
                overall_score=90,
                suggestions=[],
            )
        )
        session.commit()

    delete_response = client.post(
        "/api/admin/accounts/batch",
        headers=headers,
        json={"action": "delete", "uids": [created["uid"]]},
    )

    assert delete_response.status_code == 200
    assert all(account["uid"] != created["uid"] for account in delete_response.json())

    with Session(engine) as session:
        assert session.get(User, created["uid"]) is None
        assert (
            session.exec(
                select(ChapterQuiz).where(ChapterQuiz.user_uid == created["uid"])
            ).all()
            == []
        )
        assert (
            session.exec(
                select(ChapterQuizAttempt).where(
                    ChapterQuizAttempt.user_uid == created["uid"]
                )
            ).all()
            == []
        )
        assert (
            session.exec(
                select(ChapterProgress).where(
                    ChapterProgress.user_uid == created["uid"]
                )
            ).all()
            == []
        )
        assert (
            session.exec(
                select(CourseResourceQuality).where(
                    CourseResourceQuality.user_uid == created["uid"]
                )
            ).all()
            == []
        )


def test_admin_import_updates_existing_and_exports_csv(
    tmp_path: Path, monkeypatch
) -> None:
    client = make_client(tmp_path, monkeypatch)
    token = login_token(client, "13297540721", "123456")
    headers = {"Authorization": f"Bearer {token}"}
    client.post(
        "/api/admin/accounts",
        headers=headers,
        json={
            "username": "旧姓名",
            "identifier": "import-existing@example.com",
            "password": "old-password-123",
            "role": "student",
            "is_active": True,
            "school": "南山大学",
            "major": "软件工程",
            "class_name": "一班",
        },
    )
    csv_text = (
        "username,identifier,password,role,is_active,school,major,class_name\n"
        "新账号,import-new@example.com,new-password-123,admin,true,南山大学,软件工程,一班\n"
        "新姓名,import-existing@example.com,,admin,false,南山大学,软件工程,二班\n"
        "坏账号,bad@example.com,,student,true,南山大学,软件工程,三班\n"
        "错班级,18771701100,student-password-123,student,true,wc,计算机,18771701100\n"
    )

    import_response = client.post(
        "/api/admin/accounts/import",
        headers=headers,
        json={"csv_text": csv_text},
    )

    assert import_response.status_code == 200
    body = import_response.json()
    assert body["created"] == 1
    assert body["updated"] == 1
    assert body["failed"] == 2
    assert body["failures"][0]["identifier"] == "bad@example.com"
    assert body["failures"][1]["identifier"] == "18771701100"
    assert body["failures"][1]["reason"] == "班级不能填写登录标识"

    accounts = client.get("/api/admin/accounts", headers=headers).json()
    new_account = next(
        account
        for account in accounts
        if account["identifier"] == "import-new@example.com"
    )
    updated_account = next(
        account
        for account in accounts
        if account["identifier"] == "import-existing@example.com"
    )
    assert new_account["role"] == "admin"
    assert new_account["school"] == "南山大学"
    assert new_account["major"] == "软件工程"
    assert new_account["class_name"] == "一班"
    assert updated_account["username"] == "新姓名"
    assert updated_account["role"] == "admin"
    assert updated_account["is_active"] is False
    assert updated_account["class_name"] == "二班"

    export_response = client.get("/api/admin/accounts/export", headers=headers)
    assert export_response.status_code == 200
    assert (
        export_response.text.splitlines()[0]
        == "username,identifier,password,role,is_active,school,major,class_name"
    )
    assert "import-new@example.com" in export_response.text


def test_admin_cannot_lock_out_self(tmp_path: Path, monkeypatch) -> None:
    client = make_client(tmp_path, monkeypatch)
    token = login_token(client, "13297540721", "123456")
    headers = {"Authorization": f"Bearer {token}"}
    admin = next(
        account
        for account in client.get("/api/admin/accounts", headers=headers).json()
        if account["identifier"] == "13297540721"
    )

    deactivate_response = client.post(
        "/api/admin/accounts/batch",
        headers=headers,
        json={"action": "deactivate", "uids": [admin["uid"]]},
    )
    assert deactivate_response.status_code == 400
    assert deactivate_response.json()["detail"] == "不能停用当前登录管理员"

    role_response = client.put(
        f"/api/admin/accounts/{admin['uid']}",
        headers=headers,
        json={
            "username": "admin",
            "identifier": "13297540721",
            "role": "student",
            "is_active": True,
            "school": "南山大学",
            "major": "软件工程",
            "class_name": "一班",
        },
    )
    assert role_response.status_code == 400
    assert role_response.json()["detail"] == "不能移除当前登录管理员权限"

    delete_response = client.delete(
        f"/api/admin/accounts/{admin['uid']}", headers=headers
    )
    assert delete_response.status_code == 400
    assert delete_response.json()["detail"] == "不能删除当前登录管理员"


def test_delete_account_blocks_owner_of_cultivation_program(
    tmp_path: Path, monkeypatch
) -> None:
    client = make_client(tmp_path, monkeypatch)
    token = login_token(client, "13297540721", "123456")
    headers = {"Authorization": f"Bearer {token}"}

    owner = client.post(
        "/api/admin/accounts",
        headers=headers,
        json={
            "username": "方案管理员",
            "identifier": "program-owner-delete@example.com",
            "password": "owner-password-123",
            "role": "admin",
            "is_active": True,
            "school": "南山大学",
            "major": "软件工程",
            "class_name": "一班",
        },
    ).json()
    non_owner = client.post(
        "/api/admin/accounts",
        headers=headers,
        json={
            "username": "普通学生",
            "identifier": "non-owner-delete@example.com",
            "password": "student-password-123",
            "role": "student",
            "is_active": True,
            "school": "南山大学",
            "major": "软件工程",
            "class_name": "二班",
        },
    ).json()

    owner_token = login_token(
        client, "program-owner-delete@example.com", "owner-password-123"
    )
    publish_response = client.post(
        "/api/admin/program/publish",
        headers={"Authorization": f"Bearer {owner_token}"},
        json={
            "courses": [
                {
                    "course_node_id": "program_course_1",
                    "course_or_chapter_theme": "数据结构",
                    "course_goal": "掌握基础数据结构",
                }
            ]
        },
    )
    assert publish_response.status_code == 200
    program_id = publish_response.json()["program_id"]

    engine = create_engine(postgresql_test_url(tmp_path, "admin-test"))
    with Session(engine) as session:
        session.add(
            UserYearLearningPath(
                user_uid=owner["uid"],
                grade_year="year_1",
                learning_topic="算法",
                path_data={"grade_year": "year_1"},
            )
        )
        session.commit()

    delete_owner_response = client.delete(
        f"/api/admin/accounts/{owner['uid']}", headers=headers
    )
    assert delete_owner_response.status_code == 409
    detail = delete_owner_response.json()["detail"]
    assert "南山大学 / 软件工程 / 一班" in detail
    assert "在数据管理中删除对应人培方案" in detail

    with Session(engine) as session:
        assert session.get(User, owner["uid"]) is not None
        assert session.get(CultivationProgram, program_id) is not None
        assert (
            session.exec(
                select(UserYearLearningPath).where(
                    UserYearLearningPath.user_uid == owner["uid"]
                )
            ).all()
            != []
        )

    delete_non_owner_response = client.delete(
        f"/api/admin/accounts/{non_owner['uid']}", headers=headers
    )
    assert delete_non_owner_response.status_code == 204
    with Session(engine) as session:
        assert session.get(User, non_owner["uid"]) is None


def test_batch_delete_is_atomic_when_any_account_owns_cultivation_program(
    tmp_path: Path, monkeypatch
) -> None:
    client = make_client(tmp_path, monkeypatch)
    token = login_token(client, "13297540721", "123456")
    headers = {"Authorization": f"Bearer {token}"}

    non_owner = client.post(
        "/api/admin/accounts",
        headers=headers,
        json={
            "username": "待删普通学生",
            "identifier": "batch-non-owner@example.com",
            "password": "student-password-123",
            "role": "student",
            "is_active": True,
            "school": "南山大学",
            "major": "软件工程",
            "class_name": "二班",
        },
    ).json()
    owner = client.post(
        "/api/admin/accounts",
        headers=headers,
        json={
            "username": "批量方案管理员",
            "identifier": "batch-program-owner@example.com",
            "password": "owner-password-123",
            "role": "admin",
            "is_active": True,
            "school": "南山大学",
            "major": "软件工程",
            "class_name": "一班",
        },
    ).json()

    owner_token = login_token(
        client, "batch-program-owner@example.com", "owner-password-123"
    )
    publish_response = client.post(
        "/api/admin/program/publish",
        headers={"Authorization": f"Bearer {owner_token}"},
        json={
            "courses": [
                {
                    "course_node_id": "program_course_batch_1",
                    "course_or_chapter_theme": "操作系统",
                    "course_goal": "理解进程与内存管理",
                }
            ]
        },
    )
    assert publish_response.status_code == 200
    program_id = publish_response.json()["program_id"]

    engine = create_engine(postgresql_test_url(tmp_path, "admin-test"))
    with Session(engine) as session:
        session.add(
            UserYearLearningPath(
                user_uid=non_owner["uid"],
                grade_year="year_1",
                learning_topic="编程基础",
                path_data={"grade_year": "year_1"},
            )
        )
        session.add(
            UserYearLearningPath(
                user_uid=owner["uid"],
                grade_year="year_1",
                learning_topic="操作系统",
                path_data={"grade_year": "year_1"},
            )
        )
        session.commit()

    batch_response = client.post(
        "/api/admin/accounts/batch",
        headers=headers,
        json={"action": "delete", "uids": [non_owner["uid"], owner["uid"]]},
    )
    assert batch_response.status_code == 409
    detail = batch_response.json()["detail"]
    assert "南山大学 / 软件工程 / 一班" in detail
    assert "在数据管理中删除对应人培方案" in detail

    with Session(engine) as session:
        assert session.get(User, non_owner["uid"]) is not None
        assert session.get(User, owner["uid"]) is not None
        assert session.get(CultivationProgram, program_id) is not None
        assert (
            session.exec(
                select(UserYearLearningPath).where(
                    UserYearLearningPath.user_uid == non_owner["uid"]
                )
            ).all()
            != []
        )
        assert (
            session.exec(
                select(UserYearLearningPath).where(
                    UserYearLearningPath.user_uid == owner["uid"]
                )
            ).all()
            != []
        )


@pytest.mark.parametrize(
    "password",
    [
        "汉" * 25,  # 75 UTF-8 bytes
        "a" * 73,  # 73 UTF-8 bytes
        "a" + "汉" * 24,  # 73 UTF-8 bytes
    ],
)
def test_admin_create_and_update_reject_password_over_72_utf8_bytes(
    tmp_path: Path, monkeypatch, password: str
) -> None:
    client = make_client(tmp_path, monkeypatch)
    token = login_token(client, "13297540721", "123456")
    headers = {"Authorization": f"Bearer {token}"}

    create_bad = client.post(
        "/api/admin/accounts",
        headers=headers,
        json={
            "username": "超长创建",
            "identifier": "admin-too-long@example.com",
            "password": password,
            "role": "student",
            "is_active": True,
            "school": "南山大学",
            "major": "软件工程",
            "class_name": "一班",
        },
    )
    assert create_bad.status_code == 422
    assert PASSWORD_BYTE_LIMIT_MESSAGE in create_bad.text

    created = client.post(
        "/api/admin/accounts",
        headers=headers,
        json={
            "username": "正常账号",
            "identifier": "admin-update-target@example.com",
            "password": "initial-password-123",
            "role": "student",
            "is_active": True,
            "school": "南山大学",
            "major": "软件工程",
            "class_name": "一班",
        },
    )
    assert created.status_code == 201
    uid = created.json()["uid"]

    update_bad = client.put(
        f"/api/admin/accounts/{uid}",
        headers=headers,
        json={
            "username": "正常账号",
            "identifier": "admin-update-target@example.com",
            "password": password,
            "role": "student",
            "is_active": True,
            "school": "南山大学",
            "major": "软件工程",
            "class_name": "一班",
        },
    )
    assert update_bad.status_code == 422
    assert PASSWORD_BYTE_LIMIT_MESSAGE in update_bad.text


def test_admin_create_and_update_accept_72_byte_passwords_and_preserve_on_none(
    tmp_path: Path, monkeypatch
) -> None:
    client = make_client(tmp_path, monkeypatch)
    token = login_token(client, "13297540721", "123456")
    headers = {"Authorization": f"Bearer {token}"}
    cjk_72 = "汉" * 24
    mixed_72 = "abc" + "汉" * 23

    created = client.post(
        "/api/admin/accounts",
        headers=headers,
        json={
            "username": "边界学生",
            "identifier": "boundary-admin@example.com",
            "password": cjk_72,
            "role": "student",
            "is_active": True,
            "school": "南山大学",
            "major": "软件工程",
            "class_name": "一班",
        },
    )
    assert created.status_code == 201
    uid = created.json()["uid"]
    login_token(client, "boundary-admin@example.com", cjk_72)

    # Updating with password=None keeps the existing password hash.
    kept = client.put(
        f"/api/admin/accounts/{uid}",
        headers=headers,
        json={
            "username": "边界学生改名",
            "identifier": "boundary-admin@example.com",
            "password": None,
            "role": "student",
            "is_active": True,
            "school": "南山大学",
            "major": "软件工程",
            "class_name": "二班",
        },
    )
    assert kept.status_code == 200
    login_token(client, "boundary-admin@example.com", cjk_72)

    updated = client.put(
        f"/api/admin/accounts/{uid}",
        headers=headers,
        json={
            "username": "边界学生改密",
            "identifier": "boundary-admin@example.com",
            "password": mixed_72,
            "role": "student",
            "is_active": True,
            "school": "南山大学",
            "major": "软件工程",
            "class_name": "二班",
        },
    )
    assert updated.status_code == 200
    login_token(client, "boundary-admin@example.com", mixed_72)


def test_admin_import_failed_update_does_not_mutate_existing_account(
    tmp_path: Path, monkeypatch
) -> None:
    client = make_client(tmp_path, monkeypatch)
    token = login_token(client, "13297540721", "123456")
    headers = {"Authorization": f"Bearer {token}"}
    created = client.post(
        "/api/admin/accounts",
        headers=headers,
        json={
            "username": "原姓名",
            "identifier": "import-existing-fail@example.com",
            "password": "old-password-123",
            "role": "student",
            "is_active": True,
            "school": "南山大学",
            "major": "软件工程",
            "class_name": "一班",
        },
    ).json()

    engine = create_engine(postgresql_test_url(tmp_path, "admin-test"))
    with Session(engine) as session:
        before = session.get(User, created["uid"])
        assert before is not None
        snapshot = (
            before.username,
            before.role,
            before.school,
            before.major,
            before.class_name,
            before.is_active,
            before.password_hash,
            before.updated_at,
        )

    overlong_password = "密" * 25  # 75 UTF-8 bytes, rejected by bcrypt byte limit
    assert len(overlong_password.encode("utf-8")) == 75
    csv_text = (
        "username,identifier,password,role,is_active,school,major,class_name\n"
        "合法新账号,import-valid-alongside-fail@example.com,valid-password-123,student,true,南山大学,软件工程,一班\n"
        f"被篡改姓名,import-existing-fail@example.com,{overlong_password},admin,false,修改学校,修改专业,修改班级\n"
    )

    import_response = client.post(
        "/api/admin/accounts/import",
        headers=headers,
        json={"csv_text": csv_text},
    )

    assert import_response.status_code == 200
    body = import_response.json()
    assert body["created"] == 1
    assert body["updated"] == 0
    assert body["failed"] == 1
    assert len(body["failures"]) == 1
    assert body["failures"][0]["row"] == 3
    assert body["failures"][0]["identifier"] == "import-existing-fail@example.com"
    assert body["failures"][0]["reason"] == PASSWORD_BYTE_LIMIT_MESSAGE

    with Session(engine) as session:
        after = session.get(User, created["uid"])
        assert after is not None
        assert (
            after.username,
            after.role,
            after.school,
            after.major,
            after.class_name,
            after.is_active,
            after.password_hash,
            after.updated_at,
        ) == snapshot

        valid_new = session.exec(
            select(User).where(
                User.identifier == "import-valid-alongside-fail@example.com"
            )
        ).first()
        assert valid_new is not None
        assert valid_new.username == "合法新账号"


def test_admin_import_rejects_duplicate_identifier_in_same_csv(
    tmp_path: Path, monkeypatch
) -> None:
    """Duplicate identifiers in one CSV fail after the first succeeded row."""
    client = make_client(tmp_path, monkeypatch)
    token = login_token(client, "13297540721", "123456")
    headers = {"Authorization": f"Bearer {token}"}
    existing = client.post(
        "/api/admin/accounts",
        headers=headers,
        json={
            "username": "初始姓名",
            "identifier": "dup-existing@example.com",
            "password": "old-password-123",
            "role": "student",
            "is_active": True,
            "school": "南山大学",
            "major": "软件工程",
            "class_name": "一班",
        },
    ).json()

    csv_text = (
        "username,identifier,password,role,is_active,school,major,class_name\n"
        "首次创建,dup-new@example.com,new-password-123,student,true,南山大学,软件工程,一班\n"
        "重复覆盖,dup-new@example.com,other-password-456,admin,false,修改学校,修改专业,二班\n"
        "首次更新,dup-existing@example.com,,student,true,南山大学,软件工程,三班\n"
        "二次更新,dup-existing@example.com,,admin,false,修改学校,修改专业,四班\n"
    )

    import_response = client.post(
        "/api/admin/accounts/import",
        headers=headers,
        json={"csv_text": csv_text},
    )

    assert import_response.status_code == 200
    body = import_response.json()
    assert body["created"] == 1
    assert body["updated"] == 1
    assert body["failed"] == 2
    assert body["failures"] == [
        {
            "row": 3,
            "identifier": "dup-new@example.com",
            "reason": "CSV 中 identifier 重复",
        },
        {
            "row": 5,
            "identifier": "dup-existing@example.com",
            "reason": "CSV 中 identifier 重复",
        },
    ]

    engine = create_engine(postgresql_test_url(tmp_path, "admin-test"))
    with Session(engine) as session:
        dup_new = session.exec(
            select(User).where(User.identifier == "dup-new@example.com")
        ).one()
        assert dup_new.username == "首次创建"
        assert dup_new.role == "student"
        assert dup_new.is_active is True
        assert dup_new.class_name == "一班"

        dup_existing = session.get(User, existing["uid"])
        assert dup_existing is not None
        assert dup_existing.username == "首次更新"
        assert dup_existing.role == "student"
        assert dup_existing.is_active is True
        assert dup_existing.class_name == "三班"


def test_admin_import_savepoint_rolls_back_db_error_row_only(
    tmp_path: Path, monkeypatch
) -> None:
    client = make_client(tmp_path, monkeypatch)
    token = login_token(client, "13297540721", "123456")
    headers = {"Authorization": f"Bearer {token}"}
    created = client.post(
        "/api/admin/accounts",
        headers=headers,
        json={
            "username": "回滚前姓名",
            "identifier": "savepoint-existing@example.com",
            "password": "old-password-123",
            "role": "student",
            "is_active": True,
            "school": "南山大学",
            "major": "软件工程",
            "class_name": "一班",
        },
    ).json()

    engine = create_engine(postgresql_test_url(tmp_path, "admin-test"))
    with Session(engine) as session:
        session.exec(
            text(
                'ALTER TABLE "user" '
                "ADD CONSTRAINT chk_test_no_db_fail CHECK (username <> 'db-fail')"
            )
        )
        session.commit()
        before = session.get(User, created["uid"])
        assert before is not None
        snapshot = (
            before.username,
            before.role,
            before.school,
            before.major,
            before.class_name,
            before.is_active,
            before.password_hash,
            before.updated_at,
        )

    csv_text = (
        "username,identifier,password,role,is_active,school,major,class_name\n"
        "db-fail,savepoint-existing@example.com,,admin,false,修改学校,修改专业,修改班级\n"
        "后续成功,savepoint-after-fail@example.com,valid-password-123,student,true,南山大学,软件工程,二班\n"
    )

    import_response = client.post(
        "/api/admin/accounts/import",
        headers=headers,
        json={"csv_text": csv_text},
    )

    assert import_response.status_code == 200
    body = import_response.json()
    assert body["created"] == 1
    assert body["updated"] == 0
    assert body["failed"] == 1
    assert body["failures"][0]["row"] == 2
    assert body["failures"][0]["identifier"] == "savepoint-existing@example.com"
    assert "数据库写入失败" in body["failures"][0]["reason"]

    with Session(engine) as session:
        after = session.get(User, created["uid"])
        assert after is not None
        assert (
            after.username,
            after.role,
            after.school,
            after.major,
            after.class_name,
            after.is_active,
            after.password_hash,
            after.updated_at,
        ) == snapshot

        after_fail = session.exec(
            select(User).where(User.identifier == "savepoint-after-fail@example.com")
        ).first()
        assert after_fail is not None
        assert after_fail.username == "后续成功"


CSV_HEADER = "username,identifier,password,role,is_active,school,major,class_name\n"


def test_admin_import_creates_only_accounts_that_pass_login_validation(
    tmp_path: Path, monkeypatch
) -> None:
    client = make_client(tmp_path, monkeypatch)
    token = login_token(client, "13297540721", "123456")
    headers = {"Authorization": f"Bearer {token}"}
    valid = {
        "import-valid@example.com": " valid-password-123 ",
        "18771701100": "123456",
    }
    rejected = [
        ("用户", "not-an-account", "abc", "学校", "有效的邮箱或手机号"),
        ("用户", "short@example.com", "abc", "学校", "password 至少 6 个字符"),
        ("长" * 65, "name@example.com", "123456", "学校", "username 最多 64 个字符"),
        ("用户", "a" * 128 + "@a.cn", "123456", "学校", "identifier 最多 128 个字符"),
        ("用户", "school@example.com", "123456", "校" * 129, "school 最多 128 个字符"),
        ("用户", "bytes@example.com", "密" * 25, "学校", PASSWORD_BYTE_LIMIT_MESSAGE),
    ]
    csv_text = CSV_HEADER
    for username, identifier, password, school, _ in rejected:
        csv_text += (
            f"{username},{identifier},{password},student,true,{school},专业,一班\n"
        )
    for identifier, password in valid.items():
        csv_text += f"用户,{identifier},{password},student,true,学校,专业,一班\n"
    engine = create_engine(postgresql_test_url(tmp_path, "admin-test"))
    with Session(engine) as session:
        seeded = set(session.exec(select(User.identifier)).all())

    body = client.post(
        "/api/admin/accounts/import", headers=headers, json={"csv_text": csv_text}
    ).json()

    assert (body["created"], body["updated"], body["failed"]) == (2, 0, len(rejected))
    for failure, (*_, reason) in zip(body["failures"], rejected, strict=True):
        assert reason in failure["reason"]

    with Session(engine) as session:
        created = set(session.exec(select(User.identifier)).all()) - seeded
    assert created == set(valid)
    for identifier in created:
        LoginRequest(account=identifier, password=valid[identifier])
        login_token(client, identifier, valid[identifier])


def test_admin_import_blank_password_keeps_stored_hash(
    tmp_path: Path, monkeypatch
) -> None:
    client = make_client(tmp_path, monkeypatch)
    token = login_token(client, "13297540721", "123456")
    headers = {"Authorization": f"Bearer {token}"}
    created = client.post(
        "/api/admin/accounts",
        headers=headers,
        json={
            "username": "旧姓名",
            "identifier": "keep-hash@example.com",
            "password": "old-password-123",
            "role": "student",
            "school": "学校",
            "major": "专业",
            "class_name": "一班",
        },
    ).json()
    engine = create_engine(postgresql_test_url(tmp_path, "admin-test"))
    with Session(engine) as session:
        password_hash = session.get(User, created["uid"]).password_hash

    body = client.post(
        "/api/admin/accounts/import",
        headers=headers,
        json={
            "csv_text": CSV_HEADER
            + "新姓名,keep-hash@example.com,,student,true,学校,专业,一班\n"
        },
    ).json()

    assert (body["created"], body["updated"], body["failed"]) == (0, 1, 0)
    with Session(engine) as session:
        after = session.get(User, created["uid"])
        assert after.username == "新姓名"
        assert after.password_hash == password_hash
    login_token(client, "keep-hash@example.com", "old-password-123")


def test_admin_import_bad_rows_change_nothing_and_good_rows_commit(
    tmp_path: Path, monkeypatch
) -> None:
    client = make_client(tmp_path, monkeypatch)
    token = login_token(client, "13297540721", "123456")
    headers = {"Authorization": f"Bearer {token}"}
    client.post(
        "/api/admin/accounts",
        headers=headers,
        json={
            "username": "原姓名",
            "identifier": "untouched@example.com",
            "password": "old-password-123",
            "role": "student",
            "school": "学校",
            "major": "专业",
            "class_name": "一班",
        },
    )
    engine = create_engine(postgresql_test_url(tmp_path, "admin-test"))
    with Session(engine) as session:
        before = [user.model_dump() for user in session.exec(select(User)).all()]

    csv_text = CSV_HEADER + (
        "改名,untouched@example.com,abc,admin,false,新学校,新专业,二班\n"
        "管理员,13297540721,,student,true,学校,专业,一班\n"
        "用户,not-an-account,abc,student,true,学校,专业,一班\n"
        "好账号,commit-good@example.com,valid-password-123,student,true,学校,专业,一班\n"
    )
    response = client.post(
        "/api/admin/accounts/import", headers=headers, json={"csv_text": csv_text}
    )

    assert response.status_code == 200
    body = response.json()
    assert (body["created"], body["updated"], body["failed"]) == (1, 0, 3)
    assert [failure["row"] for failure in body["failures"]] == [2, 3, 4]
    assert body["failures"][1]["reason"] == "不能移除当前登录管理员权限"
    with Session(engine) as session:
        after = {user.uid: user for user in session.exec(select(User)).all()}
    assert len(after) == len(before) + 1
    for snapshot in before:
        current = after[snapshot["uid"]].model_dump()
        current.pop("last_login_at")
        snapshot.pop("last_login_at")
        assert current == snapshot


def test_admin_import_rejects_unparseable_file_without_server_error(
    tmp_path: Path, monkeypatch
) -> None:
    client = make_client(tmp_path, monkeypatch)
    token = login_token(client, "13297540721", "123456")
    headers = {"Authorization": f"Bearer {token}"}
    accounts_before = client.get("/api/admin/accounts", headers=headers).json()
    csv_text = CSV_HEADER + (
        "好账号,unparsed@example.com,valid-password-123,student,true,学校,专业,一班\n"
        + "长" * (csv.field_size_limit() + 1)
        + ",long@example.com,valid-password-123,student,true,学校,专业,一班\n"
    )

    response = client.post(
        "/api/admin/accounts/import", headers=headers, json={"csv_text": csv_text}
    )

    assert response.status_code == 200
    body = response.json()
    assert (body["created"], body["updated"], body["failed"]) == (0, 0, 1)
    assert body["failures"][0]["row"] == 3
    assert "CSV 解析失败" in body["failures"][0]["reason"]
    accounts_after = client.get("/api/admin/accounts", headers=headers).json()
    assert accounts_after == accounts_before


def test_admin_import_rejects_unclosed_quote_without_echoing_rows(
    tmp_path: Path, monkeypatch
) -> None:
    client = make_client(tmp_path, monkeypatch)
    token = login_token(client, "13297540721", "123456")
    headers = {"Authorization": f"Bearer {token}"}
    accounts_before = client.get("/api/admin/accounts", headers=headers).json()
    csv_text = CSV_HEADER + (
        'a,q1@example.com,123456,student,true,s,m,"c1\n'
        "b,q2@example.com,secretpw,student,true,s,m,c\n"
    )

    response = client.post(
        "/api/admin/accounts/import", headers=headers, json={"csv_text": csv_text}
    )

    assert response.status_code == 200
    body = response.json()
    assert (body["created"], body["updated"], body["failed"]) == (0, 0, 1)
    assert "CSV 解析失败" in body["failures"][0]["reason"]
    assert body["failures"][0]["identifier"] is None
    assert "secretpw" not in response.text
    assert "example.com" not in response.text
    accounts_after = client.get("/api/admin/accounts", headers=headers).json()
    assert accounts_after == accounts_before


def test_admin_import_accepts_quoted_newlines_and_escaped_quotes(
    tmp_path: Path, monkeypatch
) -> None:
    client = make_client(tmp_path, monkeypatch)
    token = login_token(client, "13297540721", "123456")
    headers = {"Authorization": f"Bearer {token}"}
    csv_text = CSV_HEADER + (
        '"张""三""",quoted@example.com,valid-password-123,student,true,'
        '"南山\n大学",专业,一班\n'
    )

    body = client.post(
        "/api/admin/accounts/import",
        headers=headers,
        json={"csv_text": csv_text.replace("\n", "\r\n")},
    ).json()

    assert (body["created"], body["updated"], body["failed"]) == (1, 0, 0)
    engine = create_engine(postgresql_test_url(tmp_path, "admin-test"))
    with Session(engine) as session:
        account = session.exec(
            select(User).where(User.identifier == "quoted@example.com")
        ).one()
    assert account.username == '张"三"'
    assert account.school == "南山\r\n大学"


def test_admin_import_reports_physical_line_numbers(
    tmp_path: Path, monkeypatch
) -> None:
    client = make_client(tmp_path, monkeypatch)
    token = login_token(client, "13297540721", "123456")
    headers = {"Authorization": f"Bearer {token}"}
    csv_text = CSV_HEADER + (
        "\n"
        "用户,bad-line-3,123456,student,true,学校,专业,一班\n"
        "\n"
        "\n"
        '用户,bad-line-7,123456,student,true,"学\n校",专业,一班\n'
        "用户,bad-line-8,123456,student,true,学校,专业,一班\n"
    )

    body = client.post(
        "/api/admin/accounts/import", headers=headers, json={"csv_text": csv_text}
    ).json()

    assert [(f["row"], f["identifier"]) for f in body["failures"]] == [
        (3, "bad-line-3"),
        (7, "bad-line-7"),
        (8, "bad-line-8"),
    ]


def test_admin_import_savepoint_keeps_later_rows_after_failed_create(
    tmp_path: Path, monkeypatch
) -> None:
    client = make_client(tmp_path, monkeypatch)
    token = login_token(client, "13297540721", "123456")
    headers = {"Authorization": f"Bearer {token}"}
    engine = create_engine(postgresql_test_url(tmp_path, "admin-test"))
    with Session(engine) as session:
        session.exec(
            text(
                'ALTER TABLE "user" '
                "ADD CONSTRAINT chk_test_no_db_fail CHECK (username <> 'db-fail')"
            )
        )
        session.commit()
    csv_text = CSV_HEADER + (
        "先成功,create-before@example.com,valid-password-123,student,true,学校,专业,一班\n"
        "db-fail,create-fail@example.com,valid-password-123,student,true,学校,专业,一班\n"
        "后成功,create-after@example.com,valid-password-123,student,true,学校,专业,一班\n"
    )

    body = client.post(
        "/api/admin/accounts/import", headers=headers, json={"csv_text": csv_text}
    ).json()

    assert (body["created"], body["updated"], body["failed"]) == (2, 0, 1)
    assert body["failures"][0]["row"] == 3
    assert "数据库写入失败" in body["failures"][0]["reason"]
    with Session(engine) as session:
        identifiers = set(session.exec(select(User.identifier)).all())
    assert {"create-before@example.com", "create-after@example.com"} <= identifiers
    assert "create-fail@example.com" not in identifiers


def _seed_accounts(session: Session, *uids: str) -> None:
    session.add_all(
        User(uid=uid, username=uid, identifier=f"{uid}@example.test") for uid in uids
    )
    session.flush()


@pytest.mark.parametrize(
    "row_indices",
    [(0,), (0, 1), (2,), (3,), (0, 1, 2, 3)],
    ids=["provider", "custom-model", "preferences", "usage", "all"],
)
def test_admin_delete_cascades_personal_model_data(
    tmp_path: Path, monkeypatch, row_indices: tuple[int, ...]
) -> None:
    client = make_client(tmp_path, monkeypatch)
    token = login_token(client, "13297540721", "123456")
    engine = create_engine(postgresql_test_url(tmp_path, "admin-test"))
    rows = personal_model_rows("to-delete")
    with Session(engine) as session:
        _seed_accounts(session, "to-delete", "keep")
        session.add_all(rows[index] for index in row_indices)
        session.add_all(personal_model_rows("keep"))
        session.commit()

    response = client.delete(
        "/api/admin/accounts/to-delete", headers={"Authorization": f"Bearer {token}"}
    )

    assert response.status_code == 204
    with Session(engine) as session:
        assert session.get(User, "to-delete") is None
        assert session.get(User, "keep") is not None
        for row in rows:
            assert [record.user_uid for record in session.exec(select(type(row)))] == [
                "keep"
            ]


def test_admin_delete_cleans_knowledge_gap_follow_and_notice(
    tmp_path: Path, monkeypatch
) -> None:
    client = make_client(tmp_path, monkeypatch)
    token = login_token(client, "13297540721", "123456")
    engine = create_engine(postgresql_test_url(tmp_path, "admin-test"))
    with Session(engine) as session:
        _seed_accounts(session, "to-delete", "keep")
        session.add(
            KnowledgeGap(
                gap_id="gap-1",
                normalized_topic="topic",
                follow_count=2,
            )
        )
        session.add_all(
            [
                KnowledgeGapFollow(
                    follow_id="follow-delete", gap_id="gap-1", user_uid="to-delete"
                ),
                KnowledgeGapFollow(
                    follow_id="follow-keep", gap_id="gap-1", user_uid="keep"
                ),
                KnowledgeGapNotice(
                    notice_id="notice-delete",
                    gap_id="gap-1",
                    user_uid="to-delete",
                    title="Knowledge gap resolved",
                    action_payload={
                        "action": "regenerate_learning_path_intake",
                        "learning_topic": "topic",
                        "textbook_id": "book",
                    },
                ),
            ]
        )
        session.commit()

    response = client.delete(
        "/api/admin/accounts/to-delete", headers={"Authorization": f"Bearer {token}"}
    )

    assert response.status_code == 204
    with Session(engine) as session:
        assert session.get(KnowledgeGap, "gap-1").follow_count == 1
        assert session.get(KnowledgeGapFollow, "follow-delete") is None
        assert session.get(KnowledgeGapFollow, "follow-keep") is not None
        assert session.get(KnowledgeGapNotice, "notice-delete") is None


def test_admin_batch_deletes_accounts_with_and_without_model_data(
    tmp_path: Path, monkeypatch
) -> None:
    client = make_client(tmp_path, monkeypatch)
    token = login_token(client, "13297540721", "123456")
    engine = create_engine(postgresql_test_url(tmp_path, "admin-test"))
    rows = personal_model_rows("configured")
    with Session(engine) as session:
        _seed_accounts(session, "configured", "unconfigured")
        session.add_all(rows)
        session.commit()

    response = client.post(
        "/api/admin/accounts/batch",
        headers={"Authorization": f"Bearer {token}"},
        json={"action": "delete", "uids": ["configured", "unconfigured"]},
    )

    assert response.status_code == 200
    with Session(engine) as session:
        assert session.get(User, "configured") is None
        assert session.get(User, "unconfigured") is None
        for row in rows:
            assert session.exec(select(type(row))).first() is None


def test_admin_batch_delete_rolls_back_cascades_on_commit_failure(
    tmp_path: Path, monkeypatch
) -> None:
    client = make_client(tmp_path, monkeypatch)
    token = login_token(client, "13297540721", "123456")
    engine = create_engine(postgresql_test_url(tmp_path, "admin-test"))
    rows = personal_model_rows("configured")
    with Session(engine) as session:
        _seed_accounts(session, "configured", "blocked")
        session.add_all(rows)
        session.add(
            UserYearLearningPath(
                user_uid="configured",
                grade_year="year_1",
                learning_topic="Test topic",
                path_data={"grade_year": "year_1"},
            )
        )
        # The foreign key is checked at commit, after the cascades have run.
        session.exec(
            text(
                'CREATE TABLE retained_data (owner VARCHAR REFERENCES "user" (uid) '
                "DEFERRABLE INITIALLY DEFERRED)"
            )
        )
        session.exec(text("INSERT INTO retained_data (owner) VALUES ('blocked')"))
        session.commit()

    response = client.post(
        "/api/admin/accounts/batch",
        headers={"Authorization": f"Bearer {token}"},
        json={"action": "delete", "uids": ["configured", "blocked"]},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "账号仍有关联数据，无法删除"
    with Session(engine) as session:
        assert session.get(User, "configured") is not None
        assert session.get(User, "blocked") is not None
        assert session.get(UserYearLearningPath, ("configured", "year_1")) is not None
        for row in rows:
            assert session.exec(select(type(row))).one().user_uid == "configured"


def test_password_reset_revokes_old_tokens(tmp_path: Path, monkeypatch) -> None:
    client = make_client(tmp_path, monkeypatch)
    admin = login_token(client, "13297540721", "123456")
    admin_headers = {"Authorization": f"Bearer {admin}"}
    created = client.post(
        "/api/admin/accounts",
        headers=admin_headers,
        json={
            "username": "student",
            "identifier": "reset@example.com",
            "password": "oldpassword",
            "role": "student",
            "is_active": True,
            "school": "学校",
            "major": "专业",
            "class_name": "一班",
        },
    )
    assert created.status_code == 201
    old = login_token(client, "reset@example.com", "oldpassword")
    old_headers = {"Authorization": f"Bearer {old}"}
    assert client.get("/api/auth/me", headers=old_headers).status_code == 200
    reset = client.put(
        f"/api/admin/accounts/{created.json()['uid']}/password",
        headers=admin_headers,
        json={"password": "newpassword"},
    )
    assert reset.status_code == 200
    assert client.get("/api/auth/me", headers=old_headers).status_code == 401
    new = login_token(client, "reset@example.com", "newpassword")
    assert (
        client.get(
            "/api/auth/me", headers={"Authorization": f"Bearer {new}"}
        ).status_code
        == 200
    )


def test_login_racing_password_reset_cannot_issue_current_version_token(
    tmp_path: Path, monkeypatch
) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from app.services import auth_service

    client = make_client(tmp_path, monkeypatch)
    admin_headers = {
        "Authorization": f"Bearer {login_token(client, '13297540721', '123456')}"
    }
    created = client.post(
        "/api/admin/accounts",
        headers=admin_headers,
        json={
            "username": "student",
            "identifier": "race@example.com",
            "password": "oldpassword",
            "role": "student",
            "is_active": True,
            "school": "学校",
            "major": "专业",
            "class_name": "一班",
        },
    ).json()
    verified, proceed = Event(), Event()
    original_verify = auth_service.verify_password

    def wait_after_verify(password, password_hash):
        result = original_verify(password, password_hash)
        if password == "oldpassword":
            verified.set()
            assert proceed.wait(10)
        return result

    monkeypatch.setattr(auth_service, "verify_password", wait_after_verify)
    with ThreadPoolExecutor(max_workers=2) as executor:
        login = executor.submit(
            client.post,
            "/api/auth/login",
            json={"account": "race@example.com", "password": "oldpassword"},
        )
        assert verified.wait(10)
        reset = executor.submit(
            client.put,
            f"/api/admin/accounts/{created['uid']}/password",
            headers=admin_headers,
            json={"password": "newpassword"},
        )
        try:
            assert not reset.done()
        finally:
            proceed.set()
        login_response = login.result(timeout=10)
        assert reset.result(timeout=10).status_code == 200
    assert login_response.status_code == 200
    old_token = login_response.json()["access_token"]
    assert (
        client.get(
            "/api/auth/me", headers={"Authorization": f"Bearer {old_token}"}
        ).status_code
        == 401
    )


def test_admin_membership_is_checked_after_serialization(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from fastapi import HTTPException
    from sqlmodel import SQLModel

    from app.schemas import AdminAccountBatchRequest
    from app.services.admin_account_service import batch_accounts

    engine = create_engine(postgresql_test_url(tmp_path, "admin-race"))
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add_all(
            [
                User(uid=uid, username=uid, identifier=uid, role="admin")
                for uid in ["a", "b"]
            ]
        )
        session.commit()
    ready = Barrier(2)

    def deactivate(uid):
        with Session(engine) as auth:
            actor = auth.get(User, uid)
            auth.expunge(actor)
        ready.wait(timeout=10)
        with Session(engine) as session:
            try:
                batch_accounts(
                    session,
                    AdminAccountBatchRequest(
                        action="deactivate", uids=["b" if uid == "a" else "a"]
                    ),
                    actor,
                )
                return 200
            except HTTPException as exc:
                return exc.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(deactivate, ["a", "b"])) == [200, 403]
    with Session(engine) as session:
        assert (
            len(
                session.exec(
                    select(User).where(User.is_active, User.role == "admin")
                ).all()
            )
            == 1
        )


def test_unicode_phone_is_legacy_login_only():
    from pydantic import ValidationError

    from app.schemas import AdminAccountCreateRequest

    phone = "13８１２３４５６７８"
    assert LoginRequest(account=phone, password="abcdef").account == phone
    with pytest.raises(ValidationError, match="手机号"):
        AdminAccountCreateRequest(
            username="user",
            identifier=phone,
            password="abcdef",
            role="student",
            school="s",
            major="m",
            class_name="c",
        )


def test_legacy_phone_survives_admin_edit_but_cannot_be_assigned(tmp_path, monkeypatch):
    client = make_client(tmp_path, monkeypatch)
    headers = {
        "Authorization": f"Bearer {login_token(client, '13297540721', '123456')}"
    }
    engine = create_engine(postgresql_test_url(tmp_path, "admin-test"))
    phone = "13８１２３４５６７８"
    with Session(engine) as session:
        session.add(User(uid="legacy", username="legacy", identifier=phone))
        session.commit()
    payload = dict(
        username="updated",
        identifier=phone,
        role="student",
        is_active=True,
        school="s",
        major="m",
        class_name="c",
    )
    url = "/api/admin/accounts/legacy"
    assert client.put(url, headers=headers, json=payload).status_code == 200
    payload["identifier"] = "13９１２３４５６７８"
    assert client.put(url, headers=headers, json=payload).status_code == 422


def _wait_for_advisory_lock_waiter(
    session: Session, pid: int, timeout: float = 10.0
) -> None:
    import time

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        waiting = session.execute(
            text(
                "SELECT 1 FROM pg_locks "
                "WHERE locktype = 'advisory' "
                "AND NOT granted "
                "AND pid = :pid "
                "AND database = ("
                "SELECT oid FROM pg_database WHERE datname = current_database()"
                ") LIMIT 1"
            ),
            {"pid": pid},
        ).first()
        if waiting is not None:
            return
        time.sleep(0.01)
    raise AssertionError(
        f"Timed out waiting for pid {pid} on admin mutation advisory lock"
    )


@pytest.mark.parametrize("operation", ["reset_password", "create_account"])
@pytest.mark.parametrize(
    "revocation",
    ["auth_version", "demoted", "deactivated", "deleted"],
)
def test_reset_password_and_create_reject_stale_actor_after_lock(
    tmp_path: Path, monkeypatch, operation: str, revocation: str
) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from app.services import admin_account_service

    client = make_client(tmp_path, monkeypatch)
    engine = create_engine(postgresql_test_url(tmp_path, "admin-test"))
    bootstrap_headers = {
        "Authorization": f"Bearer {login_token(client, '13297540721', '123456')}"
    }
    actor_info = client.post(
        "/api/admin/accounts",
        headers=bootstrap_headers,
        json={
            "username": "acting-admin",
            "identifier": "acting-admin@example.com",
            "password": "actor-password-123",
            "role": "admin",
            "is_active": True,
            "school": "学校",
            "major": "专业",
            "class_name": "一班",
        },
    ).json()
    target_info = client.post(
        "/api/admin/accounts",
        headers=bootstrap_headers,
        json={
            "username": "target-admin",
            "identifier": "target-admin@example.com",
            "password": "target-password-123",
            "role": "admin",
            "is_active": True,
            "school": "学校",
            "major": "专业",
            "class_name": "一班",
        },
    ).json()
    actor_token = login_token(client, "acting-admin@example.com", "actor-password-123")
    actor_headers = {"Authorization": f"Bearer {actor_token}"}
    with Session(engine) as session:
        before_target = session.get(User, target_info["uid"])
        assert before_target is not None
        target_snapshot = (
            before_target.password_hash,
            before_target.auth_version,
            before_target.updated_at,
        )
        initial_identifiers = set(session.exec(select(User.identifier)).all())

    def send_request():
        if operation == "reset_password":
            return client.put(
                f"/api/admin/accounts/{target_info['uid']}/password",
                headers=actor_headers,
                json={"password": "hijacked-password-999"},
            )
        return client.post(
            "/api/admin/accounts",
            headers=actor_headers,
            json={
                "username": "rogue-account",
                "identifier": "rogue-account@example.com",
                "password": "rogue-password-999",
                "role": "student",
                "is_active": True,
                "school": "学校",
                "major": "专业",
                "class_name": "一班",
            },
        )

    entered = Event()
    request_pid: list[int] = []
    original_lock = admin_account_service._lock_admin_mutation

    def track_lock_entry(session: Session, actor: User) -> None:
        if actor.uid == actor_info["uid"]:
            request_pid.append(
                session.execute(text("SELECT pg_backend_pid()")).scalar_one()
            )
            entered.set()
        original_lock(session, actor)

    monkeypatch.setattr(admin_account_service, "_lock_admin_mutation", track_lock_entry)

    with Session(engine) as blocker:
        blocker.execute(
            text("SELECT pg_advisory_xact_lock(hashtext('onetree.admin_membership'))")
        )
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(send_request)
            try:
                assert entered.wait(10), "Request never reached _lock_admin_mutation"
                _wait_for_advisory_lock_waiter(blocker, request_pid[0])
                assert not future.done()
                row = blocker.get(User, actor_info["uid"])
                assert row is not None
                if revocation == "auth_version":
                    row.auth_version += 1
                elif revocation == "demoted":
                    row.role = "student"
                elif revocation == "deactivated":
                    row.is_active = False
                elif revocation == "deleted":
                    blocker.delete(row)
                blocker.commit()
            except Exception:
                blocker.rollback()
                raise
            response = future.result(timeout=10)

    assert response.status_code == 403
    expected_identifiers = (
        initial_identifiers - {"acting-admin@example.com"}
        if revocation == "deleted"
        else initial_identifiers
    )
    with Session(engine) as session:
        after_target = session.get(User, target_info["uid"])
        assert after_target is not None
        assert (
            after_target.password_hash,
            after_target.auth_version,
            after_target.updated_at,
        ) == target_snapshot
        assert set(session.exec(select(User.identifier)).all()) == expected_identifiers


def test_create_account_checks_stale_actor_before_duplicate_check(
    tmp_path: Path, monkeypatch
) -> None:
    from fastapi import HTTPException

    from app.schemas import AdminAccountCreateRequest
    from app.services.admin_account_service import create_account

    client = make_client(tmp_path, monkeypatch)
    engine = create_engine(postgresql_test_url(tmp_path, "admin-test"))
    bootstrap_headers = {
        "Authorization": f"Bearer {login_token(client, '13297540721', '123456')}"
    }
    actor_info = client.post(
        "/api/admin/accounts",
        headers=bootstrap_headers,
        json={
            "username": "acting-admin",
            "identifier": "acting-create-admin@example.com",
            "password": "actor-password-123",
            "role": "admin",
            "is_active": True,
            "school": "学校",
            "major": "专业",
            "class_name": "一班",
        },
    ).json()
    with Session(engine) as session:
        stale_actor = session.get(User, actor_info["uid"])
        assert stale_actor is not None
        session.expunge(stale_actor)
    with Session(engine) as session:
        row = session.get(User, actor_info["uid"])
        assert row is not None
        row.auth_version += 1
        session.add(row)
        session.commit()
    with Session(engine) as session:
        with pytest.raises(HTTPException) as exc_info:
            create_account(
                session,
                AdminAccountCreateRequest(
                    username="duplicate",
                    identifier="13297540721",
                    password="new-password-123",
                    role="student",
                    is_active=True,
                    school="学校",
                    major="专业",
                    class_name="一班",
                ),
                stale_actor,
            )
    assert exc_info.value.status_code == 403


def test_reset_account_password_refreshes_stale_target_row(
    tmp_path: Path, monkeypatch
) -> None:
    from app.services.admin_account_service import reset_account_password

    client = make_client(tmp_path, monkeypatch)
    engine = create_engine(postgresql_test_url(tmp_path, "admin-test"))
    headers = {
        "Authorization": f"Bearer {login_token(client, '13297540721', '123456')}"
    }
    target = client.post(
        "/api/admin/accounts",
        headers=headers,
        json={
            "username": "stale-target",
            "identifier": "stale-target@example.com",
            "password": "initial-password-123",
            "role": "student",
            "is_active": True,
            "school": "学校",
            "major": "专业",
            "class_name": "一班",
        },
    ).json()

    with Session(engine) as session:
        actor = session.exec(select(User).where(User.identifier == "13297540721")).one()
        # Prime the session identity map with the initial password and auth_version.
        cached_target = session.get(User, target["uid"])
        assert cached_target is not None
        initial_version = cached_target.auth_version

        with Session(engine) as concurrent:
            concurrent_actor = concurrent.exec(
                select(User).where(User.identifier == "13297540721")
            ).one()
            reset_account_password(
                concurrent,
                target["uid"],
                "concurrent-password-456",
                concurrent_actor,
            )

        # Without populate_existing=True, this would verify against the cached
        # initial hash and skip re-hashing and bumping auth_version.
        reset_account_password(
            session,
            target["uid"],
            "initial-password-123",
            actor,
        )

    with Session(engine) as session:
        after = session.get(User, target["uid"])
        assert after is not None
        assert after.auth_version == initial_version + 2
    login_token(client, "stale-target@example.com", "initial-password-123")
    failed = client.post(
        "/api/auth/login",
        json={
            "account": "stale-target@example.com",
            "password": "concurrent-password-456",
        },
    )
    assert failed.status_code == 401


def test_admin_csv_and_account_edits_preserve_display_spelling(tmp_path, monkeypatch):
    client = make_client(tmp_path, monkeypatch)
    headers = {
        "Authorization": f"Bearer {login_token(client, '13297540721', '123456')}"
    }
    prefix = "/api/admin/accounts"
    csv_text = (
        "username,identifier,password,role,is_active,school,major,class_name\n"
        "A,A@Example.COM,password-123,student,true,S,M,C\n"
        "B,A@example.com,password-234,admin,true,S,M,C\n"
        "C,138 1234 5678,password-345,student,true,S,M,C\n"
    )
    result = client.post(
        f"{prefix}/import", headers=headers, json={"csv_text": csv_text}
    ).json()
    assert (result["created"], result["failed"]) == (2, 1)
    exported = client.get(f"{prefix}/export", headers=headers).text
    assert "A@Example.COM" in exported and "138 1234 5678" in exported
    assert login_token(client, "A@example.com", "password-123")
    assert login_token(client, "13812345678", "password-345")
    data = dict(
        username="D",
        identifier="D@Example.COM",
        password="abc123",
        role="student",
        school="S",
        major="M",
        class_name="C",
        is_active=True,
    )
    account = client.post(prefix, headers=headers, json=data).json()
    assert account["identifier"] == data["identifier"]
    data["identifier"] = "D@EXAMPLE.com"
    result = client.put(f"{prefix}/{account['uid']}", headers=headers, json=data)
    assert result.status_code == 200, result.text
    assert result.json()["identifier"] == data["identifier"]
    assert login_token(client, "D@example.com", "abc123")
