from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest
from sqlmodel import Session

from app.core.config import DEFAULT_INTERNAL_API_TOKEN
from app.database import DEMO_USER_UID
from app.models import ChapterWeakness, UserCourseKnowledgeOutline
from app.orchestration.agents.course_resources import bilibili as bilibili_mod
from app.services import course_generation_status_service as lock_service
from app.services import resource_service
from app.services.leaf_service import read_leaf_course
from tests.test_internal_outline_api import (  # noqa: F401
    _compose,
    _context,
    _naming,
    ctx,
)

INTERNAL = {"X-Internal-Token": DEFAULT_INTERNAL_API_TOKEN}
BASE = f"/internal/students/{DEMO_USER_UID}"

GOOD_MARKDOWN = """## 学习目标
- 能说明时间复杂度的含义，并能用大 O 记号估算一段循环代码的增长趋势。
- 能区分最好、最坏与平均情况，并结合教材中的例子解释差异。

## 核心概念
时间复杂度描述算法运行时间随输入规模增长的趋势，而不是某台机器上的具体耗时。教材强调先抓主要增长项，再忽略常数系数与低阶项。

## 步骤讲解
| 步骤 | 操作 | 说明 |
| --- | --- | --- |
| 1 | 找出基本操作 | 通常是循环体内最频繁执行的语句 |
| 2 | 统计执行次数 | 写出关于规模 n 的表达式 |
| 3 | 保留主要增长项 | 去掉常数与低阶项得到大 O |

<!-- video:id=video_1 -->

<!-- animation:id=anim_1 -->

## 练习任务
1. 写出单层循环、双层嵌套循环各自的时间复杂度并说明理由。
2. 给定一段二分查找代码，推导它的执行次数与复杂度。

## 检查标准
- [ ] 能用自己的话解释大 O 记号的含义
- [ ] 能正确判断单层与嵌套循环的复杂度
- [ ] 能指出最好与最坏情况的差异
- [ ] 能把教材例子迁移到新的代码片段
"""


@pytest.fixture
def outlined(ctx):  # noqa: F811
    client, engine, path = ctx
    context = _context(client, "__all_current_grade__").json()
    outlines = [
        _compose(client, course, _naming(course)).json()["outline"]
        for course in context["courses"]
    ]
    client.post(
        f"{BASE}/course-outlines/batch",
        headers=INTERNAL,
        json={"path_fingerprints": context["path_fingerprints"], "outlines": outlines},
    ).raise_for_status()
    course = context["courses"][0]
    leaves = [s for s in course["skeleton"] if s["depth"] == 2]
    return client, course["course_node_id"], [s["section_id"] for s in leaves]


@pytest.fixture(autouse=True)
def _clean_locks(monkeypatch):
    real_time = resource_service._utc_now
    monkeypatch.setattr(lock_service, "_test_offset", 0, raising=False)
    monkeypatch.setattr(
        resource_service,
        "_utc_now",
        lambda: real_time() + timedelta(seconds=lock_service._test_offset),
    )
    lock_service._RUNNING.clear()
    yield
    lock_service._RUNNING.clear()


def _prepare(client, course_id, chapter="1", mode="generate"):
    return client.post(
        f"{BASE}/courses/{course_id}/chapters/{chapter}/generation-prepare",
        headers=INTERNAL,
        json={"mode": mode},
    )


def _section_url(course_id, section_id, tail):
    return f"{BASE}/courses/{course_id}/sections/{section_id}/{tail}"


def test_endpoints_require_token(outlined) -> None:
    client, course_id, _ = outlined
    res = client.post(
        f"{BASE}/courses/{course_id}/chapters/1/generation-prepare", json={}
    )
    assert res.status_code == 401


def test_prepare_gates_locks_and_releases(outlined) -> None:
    client, course_id, leaves = outlined
    other = _prepare(client, "year_3_course_2")
    assert other.json() == {
        "status": "refused",
        "message": "只能为当前课程生成教学内容。",
    }

    ready = _prepare(client, course_id).json()
    assert ready["status"] == "ready"
    assert ready["chapter_section_id"] == "1"
    assert [s["section_id"] for s in ready["sections"]] == [
        leaf for leaf in leaves if leaf.startswith("1.")
    ]
    assert all(s["checkpoints"] == {} for s in ready["sections"])

    assert ready["lease_id"]

    # AC-6: a second request is refused while the first holds the chapter lease.
    busy = _prepare(client, course_id).json()
    assert busy == {"status": "busy", "message": lock_service.BUSY_MESSAGE}
    finish = _finish(client, course_id, ready["lease_id"])
    assert finish.json()["released"] is True
    second = _prepare(client, course_id).json()
    assert second["status"] == "ready"
    assert _finish(client, course_id, second["lease_id"]).json()["released"]

    # The default chapter reference resolves to the first generatable chapter.
    assert _prepare(client, course_id, "default").json()["chapter_section_id"] == "1"


def _finish(client, course_id, lease_id, chapter="1", succeeded_section_ids=None):
    return client.post(
        f"{BASE}/courses/{course_id}/chapters/{chapter}/generation-finish",
        headers=INTERNAL,
        json={
            "succeeded_section_ids": succeeded_section_ids or [],
            "lease_id": lease_id,
        },
    )


def _renew(client, course_id, lease_id, chapter="1"):
    return client.post(
        f"{BASE}/courses/{course_id}/chapters/{chapter}/generation-renew",
        headers=INTERNAL,
        json={"lease_id": lease_id},
    )


def _age_leases(seconds: float) -> None:
    lock_service._test_offset += seconds
    for key, status in list(lock_service._RUNNING.items()):
        lock_service._RUNNING[key] = replace(
            status, renewed_at=status.renewed_at - seconds
        )


def test_silent_run_frees_the_chapter_after_the_lease_ttl(outlined) -> None:
    client, course_id, _ = outlined
    assert _prepare(client, course_id).json()["status"] == "ready"
    _age_leases(lock_service.LEASE_TTL_SECONDS - 1)
    assert _prepare(client, course_id).json()["status"] == "busy"
    _age_leases(1)
    assert _prepare(client, course_id).json()["status"] == "ready"


def test_renewal_keeps_a_live_run_locked(outlined) -> None:
    client, course_id, _ = outlined
    lease = _prepare(client, course_id).json()["lease_id"]
    _age_leases(lock_service.LEASE_TTL_SECONDS - 1)
    assert _renew(client, course_id, lease).json() == {"renewed": True}
    _age_leases(lock_service.LEASE_TTL_SECONDS - 1)
    assert _prepare(client, course_id).json()["status"] == "busy"


def test_a_lost_lease_cannot_be_renewed_or_release_the_new_run(outlined) -> None:
    client, course_id, _ = outlined
    old = _prepare(client, course_id).json()["lease_id"]
    _age_leases(lock_service.LEASE_TTL_SECONDS)
    new = _prepare(client, course_id).json()["lease_id"]
    assert new != old

    assert _renew(client, course_id, old).json() == {"renewed": False}
    assert _finish(client, course_id, old).json()["released"] is False
    assert _prepare(client, course_id).json()["status"] == "busy"
    assert _finish(client, course_id, new).json()["released"] is True
    lock_service._RUNNING.clear()
    assert _renew(client, course_id, old).json() == {"renewed": False}


def test_renew_takes_back_a_free_chapter_after_a_backend_restart(outlined) -> None:
    client, course_id, _ = outlined
    lease = _prepare(client, course_id).json()["lease_id"]
    lock_service._RUNNING.clear()  # a restarted backend forgets every lease
    assert _prepare(client, course_id).json()["status"] == "busy"
    assert _renew(client, course_id, lease).json() == {"renewed": True}
    assert _prepare(client, course_id).json()["status"] == "busy"
    assert _finish(client, course_id, lease).json()["released"] is True


def test_expired_lease_is_not_reported_as_running(outlined) -> None:
    _, course_id, _ = outlined
    lock_service.start_course_generation("u", course_id, "1")
    assert lock_service.get_course_generation_status("u", course_id) is not None
    _age_leases(lock_service.LEASE_TTL_SECONDS)
    assert lock_service.get_course_generation_status("u", course_id) is None


def test_markdown_prompt_uses_only_the_chunk_slice(outlined) -> None:
    client, course_id, leaves = outlined
    res = client.post(
        _section_url(course_id, leaves[0], "markdown/prompt"),
        headers=INTERNAL,
        json={"regeneration_focus": "多讲一些例题"},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert "多讲一些例题" in body["query"]
    assert "textbook_evidence_pack" in body["query"]
    assert "学习目标" in body["system_prompt"] + body["query"]
    # A split section (>8000 chars) used to make the evidence pack raise.
    assert "证据包超过" not in body["query"]


def test_markdown_validation_accepts_a_good_document_and_explains_bad_ones(
    outlined,
) -> None:
    client, course_id, leaves = outlined
    url = _section_url(course_id, leaves[0], "markdown/validate")
    bad = client.post(url, headers=INTERNAL, json={"raw_output": "只有一句话。"}).json()
    assert bad["ok"] is False and bad["issue"]
    good = client.post(url, headers=INTERNAL, json={"raw_output": GOOD_MARKDOWN}).json()
    assert good["ok"] is True, good
    value = good["value"]
    for heading in ("学习目标", "核心概念", "步骤讲解", "练习任务", "检查标准"):
        assert f"## {heading}" in value["markdown"]
    assert value["video_briefs"] and value["animation_briefs"]
    assert "<!-- video:id=" in value["markdown"]


def _with_steps(steps: str) -> str:
    head, _, rest = GOOD_MARKDOWN.partition("## 步骤讲解\n")
    tail = rest[rest.index("<!-- video") :]
    return f"{head}## 步骤讲解\n{steps}\n\n{tail}"


def test_steps_may_be_numbered_or_split_by_subheadings_but_not_plain_prose(
    outlined,
) -> None:
    client, course_id, leaves = outlined
    url = _section_url(course_id, leaves[0], "markdown/validate")

    def validate(steps: str) -> dict:
        body = {"raw_output": _with_steps(steps)}
        return client.post(url, headers=INTERNAL, json=body).json()

    subheadings = (
        "### 辨认来源\n看作者。\n\n### 比对记载\n找差异。\n\n### 得出判断\n写结论。"
    )
    accepted = validate(subheadings)
    assert accepted["ok"] is True, accepted
    assert subheadings in accepted["value"]["markdown"]
    assert validate("1. 看作者\n2. 找差异\n3. 写结论")["ok"] is True
    prose = validate("先看作者。\n\n再找差异。\n\n最后写结论。")
    assert prose["ok"] is False and "分步结构" in prose["issue"]


def test_linked_list_rule_is_only_sent_with_a_linked_list_plan(outlined) -> None:
    client, course_id, leaves = outlined
    document = client.post(
        _section_url(course_id, leaves[0], "markdown/validate"),
        headers=INTERNAL,
        json={"raw_output": GOOD_MARKDOWN},
    ).json()["value"]

    def prompt(simulation_type: str) -> str:
        brief = {**_ANIMATION_BRIEF, "simulation_type": simulation_type}
        value = {**document, "animation_briefs": [brief]}
        _save_leased(client, course_id, leaves[0], "markdown", value).raise_for_status()
        body = client.post(
            _section_url(course_id, leaves[0], "animation/prompt"),
            headers=INTERNAL,
            json={"issue": "缺少连线", "previous_html": "<p></p>"},
        ).json()
        return body["system_prompt"] + body["query"]

    assert "链表" not in prompt("timeline")
    assert "链表必须画出 head" in prompt("data_structure_linked_list")


_VIDEO_BRIEF = {
    "video_id": "video_1",
    "title": "栈和队列讲解",
    "target_markdown_heading": "核心概念",
    "target_paragraph_summary": "解释后进先出与先进先出",
    "purpose": "看懂两种接口的区别",
    "search_terms": ["栈和队列的区别", "后进先出", "先进先出"],
}
_ANIMATION_BRIEF = {
    "animation_id": "anim_1",
    "title": "入栈与出栈",
    "concept": "栈只在顶部进出",
    "target_markdown_heading": "步骤讲解",
    "target_paragraph_summary": "依次压入 3、5 再弹出",
    "simulation_type": "data_structure_stack",
    "visual_model": {
        "entities": [
            {"id": "top", "kind": "pointer", "label": "栈顶"},
            {"id": "n3", "kind": "value", "label": "3"},
        ],
        "relations": [{"from": "top", "to": "n3", "kind": "points_to"}],
    },
    "timeline": [
        {"step": 1, "action": "push", "target": "n3", "caption": "压入 3"},
        {"step": 2, "action": "pop", "target": "n3", "caption": "弹出 3"},
    ],
    "layout": "竖直的栈",
    "interaction": "点击单步",
    "success_check": ["DOM 中包含 栈顶"],
}


def test_markdown_validation_keeps_the_models_own_video_and_animation_plan(
    outlined,
) -> None:
    client, course_id, leaves = outlined
    url = _section_url(course_id, leaves[0], "markdown/validate")
    body = {
        "raw_output": GOOD_MARKDOWN,
        "video_briefs": [_VIDEO_BRIEF],
        "animation_briefs": [_ANIMATION_BRIEF],
    }
    good = client.post(url, headers=INTERNAL, json=body).json()
    assert good["ok"] is True, good
    [animation] = good["value"]["animation_briefs"]
    assert animation["simulation_type"] == "data_structure_stack"
    assert "输入材料" not in str(animation)
    assert good["value"]["video_briefs"][0]["search_terms"][0] == "栈和队列的区别"


def test_markdown_validation_sends_an_incomplete_plan_back_instead_of_a_template(
    outlined,
) -> None:
    client, course_id, leaves = outlined
    url = _section_url(course_id, leaves[0], "markdown/validate")
    thin = {**_ANIMATION_BRIEF, "timeline": [], "visual_model": {"entities": []}}
    bad = client.post(
        url,
        headers=INTERNAL,
        json={
            "raw_output": GOOD_MARKDOWN,
            "video_briefs": [],
            "animation_briefs": [thin],
        },
    ).json()
    assert bad["ok"] is False
    assert "video_briefs" in bad["issue"]
    assert "timeline" in bad["issue"] and "visual_model.entities" in bad["issue"]


def _save(
    client,
    course_id,
    section_id,
    phase,
    value=None,
    failure="",
    *,
    chapter_id="1",
    lease_id,
):
    return client.put(
        _section_url(course_id, section_id, "resources"),
        headers=INTERNAL,
        json={
            "chapter_id": chapter_id,
            "lease_id": lease_id,
            "phase": phase,
            "value": value,
            "failure": failure,
        },
    )


def _save_leased(
    client, course_id, section_id, phase, value=None, failure="", *, chapter_id="1"
):
    lease = lock_service.start_course_generation(DEMO_USER_UID, course_id, chapter_id)
    try:
        return _save(
            client,
            course_id,
            section_id,
            phase,
            value,
            failure,
            chapter_id=chapter_id,
            lease_id=lease.lease_id,
        )
    finally:
        lock_service.finish_course_generation(
            DEMO_USER_UID, course_id, chapter_id, lease.lease_id
        )


def test_section_resources_merge_per_section_and_compose(outlined, ctx) -> None:  # noqa: F811
    client, course_id, leaves = outlined
    first, second = leaves[0], leaves[1]
    docs = {}
    for sid in (first, second):
        docs[sid] = client.post(
            _section_url(course_id, sid, "markdown/validate"),
            headers=INTERNAL,
            json={"raw_output": GOOD_MARKDOWN},
        ).json()["value"]
    lease = _prepare(client, course_id).json()["lease_id"]
    assert (
        _save(
            client, course_id, first, "markdown", docs[first], lease_id=lease
        ).status_code
        == 200
    )
    assert (
        _save(
            client, course_id, second, "markdown", docs[second], lease_id=lease
        ).status_code
        == 200
    )

    # video: nothing found -> graceful degradation, saved as "unavailable" (AC-4).
    found = client.post(
        _section_url(course_id, first, "video/compose"),
        headers=INTERNAL,
        json={"videos": [], "unavailable_reason": "搜索没有结果"},
    ).json()
    assert "搜索没有结果" in found["value"]["failure_reason"]
    assert found["status"] == "unavailable"
    assert (
        _save(
            client, course_id, first, "video", found["value"], lease_id=lease
        ).status_code
        == 200
    )

    prompt = client.post(
        _section_url(course_id, first, "animation/prompt"), headers=INTERNAL, json={}
    ).json()
    assert prompt["needed"] is True and prompt["query"]
    fallback = client.post(
        _section_url(course_id, first, "animation/validate"),
        headers=INTERNAL,
        json={"fallback": True},
    ).json()
    assert fallback["ok"] is True, fallback
    assert fallback["value"]["animations"][0]["html"]
    assert (
        _save(
            client, course_id, first, "animation", fallback["value"], lease_id=lease
        ).status_code
        == 200
    )

    composed = _save(client, course_id, first, "compose", lease_id=lease)
    assert composed.status_code == 200, composed.text
    _finish(client, course_id, lease).raise_for_status()

    # Only one of two sections is composed: a plain generate resumes (takes the lock).
    resumed = client.post(
        f"{BASE}/courses/{course_id}/chapters/1/generation-prepare",
        headers=INTERNAL,
        json={"mode": "generate"},
    ).json()
    assert resumed["status"] == "ready"
    resumed_lease = resumed["lease_id"]
    _save(
        client, course_id, second, "video", found["value"], lease_id=resumed_lease
    ).raise_for_status()
    _save(
        client,
        course_id,
        second,
        "animation",
        fallback["value"],
        lease_id=resumed_lease,
    ).raise_for_status()
    _save(
        client, course_id, second, "compose", lease_id=resumed_lease
    ).raise_for_status()
    _finish(client, course_id, resumed_lease).raise_for_status()
    checkpoints = _outline_snapshot(ctx[1], course_id)["section_resource_checkpoints"]
    assert checkpoints[first]["video"]["status"] == "completed"
    assert checkpoints[first]["video"]["quality_result"] == {}
    for phase in ("markdown", "animation", "compose"):
        assert checkpoints[first][phase]["quality_result"]["passed"] is True
    detail = client.post(
        f"{BASE}/courses/{course_id}/chapters/1/generation-prepare",
        headers=INTERNAL,
        json={"mode": "generate"},
    ).json()
    # The whole chapter is composed => regenerate needs a focus; no lock is taken.
    assert detail["status"] == "needs_focus"
    with Session(ctx[1]) as session:
        progress = read_leaf_course(session, DEMO_USER_UID, course_id).section_progress
    for sid in (first, second):
        assert set(progress[sid].model_dump().values()) == {"completed"}
    # A fresh regeneration has nothing to reuse, but the old text is still there.
    by_id = {
        s["section_id"]: s
        for s in _prepare(client, course_id, mode="regenerate").json()["sections"]
    }
    assert by_id[first]["checkpoints"] == {} == by_id[second]["checkpoints"]
    assert by_id[first]["has_composed"] and by_id[second]["has_composed"]


def test_failed_phase_records_a_retryable_error_and_keeps_other_phases(
    outlined,
) -> None:
    client, course_id, leaves = outlined
    sid = leaves[0]
    doc = client.post(
        _section_url(course_id, sid, "markdown/validate"),
        headers=INTERNAL,
        json={"raw_output": GOOD_MARKDOWN},
    ).json()["value"]
    _save_leased(client, course_id, sid, "markdown", doc).raise_for_status()
    _save_leased(
        client, course_id, sid, "animation", failure="HTML 动画未生成。"
    ).raise_for_status()
    prepared = _prepare(client, course_id).json()
    sections = prepared["sections"]
    checkpoints = next(s for s in sections if s["section_id"] == sid)["checkpoints"]
    assert checkpoints == {"markdown": "completed", "animation": "failed"}
    # compose without a markdown/animation prerequisite is refused cleanly.
    refused = _save(
        client, course_id, leaves[1], "compose", lease_id=prepared["lease_id"]
    )
    assert refused.status_code == 422


def test_video_found_is_saved_as_available_and_composed(outlined, monkeypatch) -> None:
    """AC-4 (found path): a verified Bilibili hit becomes an `available` video block."""

    async def fake_verify(_url):
        return {"status": "ok", "title": "时间复杂度入门讲解", "text": "讲解"}

    monkeypatch.setattr(bilibili_mod, "_verify_bilibili_video_metadata", fake_verify)

    client, course_id, leaves = outlined
    sid = leaves[0]
    doc = client.post(
        _section_url(course_id, sid, "markdown/validate"),
        headers=INTERNAL,
        json={"raw_output": GOOD_MARKDOWN},
    ).json()["value"]
    _save_leased(client, course_id, sid, "markdown", doc).raise_for_status()
    context = client.post(
        _section_url(course_id, sid, "video/context"), headers=INTERNAL
    ).json()
    brief_id = context["video_briefs"][0]["video_id"]
    bad = client.post(
        _section_url(course_id, sid, "video/compose"),
        headers=INTERNAL,
        json={"videos": [{"brief_id": brief_id, "url": "https://example.com/x"}]},
    ).json()
    assert bad["ok"] is False and "Bilibili" in bad["issue"]
    found = client.post(
        _section_url(course_id, sid, "video/compose"),
        headers=INTERNAL,
        json={
            "videos": [
                {
                    "brief_id": brief_id,
                    "url": "https://www.bilibili.com/video/BV1xx411c7mD",
                }
            ]
        },
    ).json()
    assert found["status"] == "available", found
    assert found["value"]["videos"][0]["url"].startswith("https://www.bilibili.com/")
    _save_leased(client, course_id, sid, "video", found["value"]).raise_for_status()
    anim = client.post(
        _section_url(course_id, sid, "animation/validate"),
        headers=INTERNAL,
        json={"fallback": True},
    ).json()["value"]
    _save_leased(client, course_id, sid, "animation", anim).raise_for_status()
    assert _save_leased(client, course_id, sid, "compose").status_code == 200


def test_missing_markdown_and_empty_media_do_not_record_a_quality_pass(
    outlined,
    ctx,  # noqa: F811
) -> None:
    client, course_id, leaves = outlined
    sid = leaves[0]
    lease = _prepare(client, course_id).json()["lease_id"]
    for value in (None, {}, {"markdown": "  "}):
        res = _save(client, course_id, sid, "markdown", value, lease_id=lease)
        assert res.status_code == 422, res.text
    assert "section_resource_checkpoints" not in _outline_snapshot(ctx[1], course_id)
    assert _save(client, course_id, sid, "compose", lease_id=lease).status_code == 422

    for phase, value in (
        ("animation", {"animations": []}),
        ("animation", {"animations": [{"brief_id": "anim_1", "html": ""}]}),
        ("video", {"status": "available", "videos": []}),
        ("video", {"status": "available", "videos": [{"brief_id": "video_1"}]}),
    ):
        _save(client, course_id, sid, phase, value, lease_id=lease).raise_for_status()
        checkpoint = _outline_snapshot(ctx[1], course_id)[
            "section_resource_checkpoints"
        ][sid][phase]
        assert checkpoint["quality_result"] == {}


@pytest.mark.parametrize("phase", ["markdown", "video", "animation", "compose"])
def test_failed_phase_serializes_a_failed_quality_result(
    outlined,
    ctx,  # noqa: F811
    phase,
) -> None:
    client, course_id, leaves = outlined
    sid = leaves[0]
    lease = _prepare(client, course_id).json()["lease_id"]
    reason = "资源生成没有结果。"
    _save(
        client, course_id, sid, phase, failure=reason, lease_id=lease
    ).raise_for_status()
    checkpoint = _outline_snapshot(ctx[1], course_id)["section_resource_checkpoints"][
        sid
    ][phase]
    assert checkpoint["status"] == "failed"
    assert checkpoint["output_refs"] == {}
    assert checkpoint["failure_reason"] == reason
    assert checkpoint["quality_result"] == {
        "passed": False,
        "reason": reason,
        "severity": "recoverable",
        "checks": [],
    }

    if phase == "markdown":
        doc = client.post(
            _section_url(course_id, sid, "markdown/validate"),
            headers=INTERNAL,
            json={"raw_output": GOOD_MARKDOWN},
        ).json()["value"]
        _save(
            client, course_id, sid, "markdown", doc, lease_id=lease
        ).raise_for_status()
        checkpoint = _outline_snapshot(ctx[1], course_id)[
            "section_resource_checkpoints"
        ][sid]["markdown"]
        assert checkpoint["status"] == "completed"
        assert "failure_reason" not in checkpoint
        assert checkpoint["quality_result"]["passed"] is True


def test_unpublished_source_textbook_blocks_generation(outlined, ctx) -> None:  # noqa: F811
    """The resource gate mirrors the outline gate: an unpublished source book
    refuses generation instead of writing content from it."""
    from sqlmodel import Session

    from app.models import Textbook

    client, course_id, _ = outlined
    _, engine, _ = ctx
    with Session(engine) as session:
        for index in range(1, 6):
            book = session.get(Textbook, f"textbook-{index}")
            book.student_availability_status = "archived"
            session.add(book)
        session.commit()
    refused = _prepare(client, course_id).json()
    assert refused["status"] == "refused"
    assert refused["message"] == "教材未发布。"


def _outline_snapshot(engine, course_id: str) -> dict:
    import copy

    from app.models import UserCourseKnowledgeOutline

    with Session(engine) as session:
        row = session.get(UserCourseKnowledgeOutline, (DEMO_USER_UID, course_id))
        return copy.deepcopy(row.outline_data)


def test_stale_expired_or_missing_lease_blocks_writes_without_mutating_outline(
    outlined,
    ctx,  # noqa: F811
) -> None:
    client, course_id, leaves = outlined
    engine = ctx[1]
    sid = leaves[0]
    doc = client.post(
        _section_url(course_id, sid, "markdown/validate"),
        headers=INTERNAL,
        json={"raw_output": GOOD_MARKDOWN},
    ).json()["value"]
    anim = client.post(
        _section_url(course_id, sid, "animation/validate"),
        headers=INTERNAL,
        json={"fallback": True},
    ).json()["value"]

    # Seed baseline outline content under a valid lease.
    lease_1 = _prepare(client, course_id).json()["lease_id"]
    _save(client, course_id, sid, "markdown", doc, lease_id=lease_1).raise_for_status()
    _save(
        client, course_id, sid, "animation", anim, lease_id=lease_1
    ).raise_for_status()
    _save(client, course_id, sid, "compose", lease_id=lease_1).raise_for_status()
    baseline = _outline_snapshot(engine, course_id)

    # Omitting required JSON keys is rejected by payload validation (422).
    assert (
        client.put(
            _section_url(course_id, sid, "resources"),
            headers=INTERNAL,
            json={"phase": "markdown", "value": doc},
        ).status_code
        == 422
    )
    assert (
        client.put(
            _section_url(course_id, sid, "resources"),
            headers=INTERNAL,
            json={"lease_id": lease_1, "phase": "markdown", "value": doc},
        ).status_code
        == 422
    )
    assert (
        client.put(
            _section_url(course_id, sid, "resources"),
            headers=INTERNAL,
            json={"chapter_id": "1", "phase": "markdown", "value": doc},
        ).status_code
        == 422
    )
    # Empty or mismatched lease ids return 409 and touch nothing.
    for bad_lease in ("", "wrong-lease"):
        res = _save(client, course_id, sid, "markdown", doc, lease_id=bad_lease)
        assert res.status_code == 409
    # Cross-chapter lease cannot write a section belonging to chapter 1.
    ch2_lease = lock_service.start_course_generation(DEMO_USER_UID, course_id, "2")
    try:
        cross = _save(
            client,
            course_id,
            sid,
            "markdown",
            doc,
            chapter_id="2",
            lease_id=ch2_lease.lease_id,
        )
        assert cross.status_code == 422
    finally:
        lock_service.finish_course_generation(
            DEMO_USER_UID, course_id, "2", ch2_lease.lease_id
        )
    assert _outline_snapshot(engine, course_id) == baseline

    # Expired lease (no replacement run yet) returns 409 for content and errors.
    _age_leases(lock_service.LEASE_TTL_SECONDS)
    expired_doc = {**doc, "markdown": doc["markdown"] + "\n\nstale edit"}
    assert (
        _save(
            client, course_id, sid, "markdown", expired_doc, lease_id=lease_1
        ).status_code
        == 409
    )
    assert (
        _save(
            client, course_id, sid, "markdown", failure="stale error", lease_id=lease_1
        ).status_code
        == 409
    )
    assert _outline_snapshot(engine, course_id) == baseline

    # Run 2 takes lease_2; Run 1's stale writes stay blocked while Run 2 succeeds.
    lease_2 = _prepare(client, course_id, mode="regenerate").json()["lease_id"]
    assert lease_2 != lease_1
    after_prepare = _outline_snapshot(engine, course_id)
    for args in (
        {"phase": "markdown", "value": expired_doc},
        {"phase": "compose"},
        {"phase": "animation", "failure": "stale error"},
    ):
        assert (
            _save(client, course_id, sid, lease_id=lease_1, **args).status_code == 409
        )
    assert _outline_snapshot(engine, course_id) == after_prepare

    fresh_doc = {**doc, "markdown": doc["markdown"] + "\n\nfresh edit"}
    assert (
        _save(
            client, course_id, sid, "markdown", fresh_doc, lease_id=lease_2
        ).status_code
        == 200
    )
    updated = _outline_snapshot(engine, course_id)
    assert "fresh edit" in str(updated)
    assert "stale edit" not in str(updated)


def test_save_section_phase_rolls_back_when_lease_is_lost_before_commit(
    outlined,
    ctx,  # noqa: F811
    monkeypatch,
) -> None:
    from app.services import resource_service

    client, course_id, leaves = outlined
    engine = ctx[1]
    sid = leaves[0]
    doc = client.post(
        _section_url(course_id, sid, "markdown/validate"),
        headers=INTERNAL,
        json={"raw_output": GOOD_MARKDOWN},
    ).json()["value"]
    lease_1 = _prepare(client, course_id).json()["lease_id"]
    baseline = _outline_snapshot(engine, course_id)

    real_upsert = resource_service.upsert_user_course_knowledge_outline
    lease_2_holder: list[str] = []

    def upsert_then_steal(*args, **kwargs):
        result = real_upsert(*args, **kwargs)
        _age_leases(lock_service.LEASE_TTL_SECONDS)
        lease_2_holder.append(
            lock_service.start_course_generation(DEMO_USER_UID, course_id, "1").lease_id
        )
        return result

    monkeypatch.setattr(
        resource_service, "upsert_user_course_knowledge_outline", upsert_then_steal
    )
    res = _save(client, course_id, sid, "markdown", doc, lease_id=lease_1)
    assert res.status_code == 409
    assert _outline_snapshot(engine, course_id) == baseline
    assert lease_2_holder
    assert (
        lock_service.has_active_course_generation_lease(
            DEMO_USER_UID, course_id, "1", lease_2_holder[0]
        )
        is True
    )


def _add_weakness(
    session: Session,
    course_id: str,
    weakness_id: str,
    point: str,
    *,
    chapter_id="1",
    source_section_id=None,
) -> None:
    session.add(
        ChapterWeakness(
            weakness_id=weakness_id,
            user_uid=DEMO_USER_UID,
            course_node_id=course_id,
            chapter_id=chapter_id,
            source_section_id=source_section_id,
            knowledge_point_id=point,
            knowledge_point_name=f"测验记录 {weakness_id}",
        )
    )


def test_resource_publication_consumes_only_the_weaknesses_used_by_that_section(
    outlined,
    ctx,  # noqa: F811
    monkeypatch,
) -> None:
    from app.orchestration.agents.course_resources import markdown as markdown_mod

    monkeypatch.setattr(markdown_mod, "_score_generated_resources", lambda *_: None)
    client, course_id, leaves = outlined
    engine = ctx[1]
    first, second = [sid for sid in leaves if sid.startswith("1.")]
    with Session(engine) as session:
        outline_row = session.get(
            UserCourseKnowledgeOutline, (DEMO_USER_UID, course_id)
        )
        outline = _outline_snapshot(engine, course_id)
        for section in outline["sections"]:
            sid = section["section_id"]
            if sid in (first, second):
                section["key_knowledge_points"] = [f"point-{sid}", "shared"]
        outline_row.outline_data = outline
        _add_weakness(session, course_id, "first", f"point-{first}")
        _add_weakness(session, course_id, "second", "shared", source_section_id=second)
        _add_weakness(session, course_id, "ambiguous", "shared")
        _add_weakness(session, course_id, "unknown", "unmapped")
        _add_weakness(
            session, course_id, "other-chapter", f"point-{first}", chapter_id="2"
        )
        _add_weakness(session, "another-course", "other-course", f"point-{first}")
        session.commit()

    def consumed(ids: list[str]) -> set[str]:
        with Session(engine) as session:
            return {wid for wid in ids if session.get(ChapterWeakness, wid).consumed}

    lease = _prepare(client, course_id).json()["lease_id"]
    lock_service._RUNNING.clear()
    assert _renew(client, course_id, lease).json() == {"renewed": True}
    with Session(engine) as session:
        _add_weakness(session, course_id, "new-first", f"point-{first}")
        _add_weakness(
            session, course_id, "new-second", "shared", source_section_id=second
        )
        session.commit()

    ids = [
        "first",
        "second",
        "ambiguous",
        "unknown",
        "other-chapter",
        "other-course",
        "new-first",
        "new-second",
    ]
    for sid, used in ((first, "first"), (second, "second")):
        # Prompt and save may each hit a new backend before its first renewal.
        lock_service._RUNNING.clear()
        prompt = client.post(
            _section_url(course_id, sid, "markdown/prompt"), headers=INTERNAL, json={}
        )
        prompt.raise_for_status()
        context = prompt.json()["query"]
        assert {wid for wid in ids if f"测验记录 {wid}" in context} == {used}
        validated = client.post(
            _section_url(course_id, sid, "markdown/validate"),
            headers=INTERNAL,
            json={"raw_output": GOOD_MARKDOWN},
        )
        validated.raise_for_status()
        _save(
            client,
            course_id,
            sid,
            "markdown",
            validated.json()["value"],
            lease_id=lease,
        ).raise_for_status()

    assert consumed(ids) == set()
    _save(
        client, course_id, second, "animation", failure="动画生成失败。", lease_id=lease
    ).raise_for_status()
    _save(client, course_id, first, "compose", lease_id=lease).raise_for_status()
    assert consumed(ids) == {"first"}
    _finish(client, course_id, lease, succeeded_section_ids=[first]).raise_for_status()
    assert consumed(ids) == {"first"}

    retry = _prepare(client, course_id).json()
    assert (
        next(s for s in retry["sections"] if s["section_id"] == second)["checkpoints"][
            "markdown"
        ]
        == "completed"
    )
    _save(
        client, course_id, second, "compose", lease_id=retry["lease_id"]
    ).raise_for_status()
    assert consumed(ids) == {"first", "second"}


def test_finish_generation_with_lost_or_expired_lease_skips_scoring_and_weaknesses(
    outlined,
    ctx,  # noqa: F811
    monkeypatch,
) -> None:
    from app.models import ChapterWeakness
    from app.orchestration.agents.course_resources import markdown as markdown_mod

    client, course_id, leaves = outlined
    engine = ctx[1]
    scored_calls: list[str] = []
    monkeypatch.setattr(
        markdown_mod,
        "_score_generated_resources",
        lambda _session, uid, _outline: scored_calls.append(uid),
    )

    with Session(engine) as session:
        weakness = ChapterWeakness(
            weakness_id="wk-1",
            user_uid=DEMO_USER_UID,
            course_node_id=course_id,
            chapter_id="1",
            knowledge_point_id="kp_1",
            knowledge_point_name="复杂度",
            severity=3,
            consumed=False,
        )
        session.add(weakness)
        session.commit()
        weakness_id = weakness.weakness_id

    def is_consumed() -> bool:
        with Session(engine) as session:
            return session.get(ChapterWeakness, weakness_id).consumed

    lease_1 = _prepare(client, course_id).json()["lease_id"]
    _age_leases(lock_service.LEASE_TTL_SECONDS)

    # Expired lease (no Run 2 yet): must not score, consume, or claim release.
    expired_finish = _finish(
        client, course_id, lease_1, succeeded_section_ids=[leaves[0]]
    )
    assert expired_finish.json() == {"released": False, "scored": False}
    assert scored_calls == []
    assert is_consumed() is False

    # Superseded lease: must not score, consume weaknesses, or release Run 2's lease.
    lease_2 = _prepare(client, course_id).json()["lease_id"]
    stale_finish = _finish(
        client, course_id, lease_1, succeeded_section_ids=[leaves[0]]
    )
    assert stale_finish.json() == {"released": False, "scored": False}
    assert scored_calls == []
    assert is_consumed() is False
    assert _prepare(client, course_id).json()["status"] == "busy"

    # A claimed success can trigger scoring but cannot consume any weakness.
    valid_finish = _finish(
        client, course_id, lease_2, succeeded_section_ids=[leaves[0]]
    )
    assert valid_finish.json() == {"released": True, "scored": True}
    assert scored_calls == [DEMO_USER_UID]
    assert is_consumed() is False
    assert _prepare(client, course_id).json()["status"] == "ready"


def test_finish_generation_skips_weakness_consumption_if_lease_lost_during_scoring(
    outlined,
    ctx,  # noqa: F811
    monkeypatch,
) -> None:
    from app.models import ChapterWeakness
    from app.orchestration.agents.course_resources import markdown as markdown_mod

    client, course_id, leaves = outlined
    engine = ctx[1]
    with Session(engine) as session:
        weakness = ChapterWeakness(
            weakness_id="wk-1",
            user_uid=DEMO_USER_UID,
            course_node_id=course_id,
            chapter_id="1",
            knowledge_point_id="kp_1",
            knowledge_point_name="复杂度",
            severity=3,
            consumed=False,
        )
        session.add(weakness)
        session.commit()
        weakness_id = weakness.weakness_id

    lease_1 = _prepare(client, course_id).json()["lease_id"]
    lease_2_holder: list[str] = []

    def score_then_steal(_session, _uid, _outline):
        _age_leases(lock_service.LEASE_TTL_SECONDS)
        lease_2_holder.append(
            lock_service.start_course_generation(DEMO_USER_UID, course_id, "1").lease_id
        )

    monkeypatch.setattr(markdown_mod, "_score_generated_resources", score_then_steal)
    res = _finish(client, course_id, lease_1, succeeded_section_ids=[leaves[0]])
    assert res.json() == {"released": False, "scored": False}
    with Session(engine) as session:
        assert session.get(ChapterWeakness, weakness_id).consumed is False
    assert lease_2_holder
    assert (
        lock_service.has_active_course_generation_lease(
            DEMO_USER_UID, course_id, "1", lease_2_holder[0]
        )
        is True
    )


def test_lease_helpers_reject_missing_empty_and_expired_leases() -> None:
    assert (
        lock_service.has_active_course_generation_lease("u", "c", "1", "missing")
        is False
    )
    lease = lock_service.start_course_generation("u", "c", "1")
    assert lock_service.has_active_course_generation_lease("u", "c", "1", "") is False
    assert (
        lock_service.has_active_course_generation_lease("u", "c", "1", lease.lease_id)
        is True
    )
    with pytest.raises(lock_service.ChapterLeaseLostError):
        lock_service.assert_course_generation_lease("u", "c", "1", "other")
    _age_leases(lock_service.LEASE_TTL_SECONDS)
    assert (
        lock_service.has_active_course_generation_lease("u", "c", "1", lease.lease_id)
        is False
    )
    with pytest.raises(lock_service.ChapterLeaseLostError):
        lock_service.assert_course_generation_lease("u", "c", "1", lease.lease_id)
    assert lock_service.finish_course_generation("u", "c", "1", lease.lease_id) is False


def test_persisted_generation_can_move_between_processes_without_stale_scoring(
    outlined,
    ctx,  # noqa: F811
    monkeypatch,
):
    from app.orchestration.agents.course_resources import markdown as markdown_mod
    from app.services.leaf_service import read_leaf_course

    client, course_id, leaves = outlined
    first = _prepare(client, course_id).json()["lease_id"]
    first_process = lock_service._RUNNING.copy()
    lock_service._RUNNING.clear()
    with Session(ctx[1]) as session:
        assert (
            lock_service.get_course_generation_status(
                DEMO_USER_UID, course_id, session=session
            ).lease_id
            == first
        )
        assert (
            read_leaf_course(session, DEMO_USER_UID, course_id).generation_status
            is not None
        )
    _save(
        client, course_id, leaves[0], "markdown", failure="test", lease_id=first
    ).raise_for_status()
    lock_service._RUNNING.clear()
    assert _finish(client, course_id, first).json()["released"]
    lock_service._RUNNING.update(first_process)
    next_run = _prepare(client, course_id).json()
    assert next_run["status"] == "ready"
    second = next_run["lease_id"]
    lock_service._RUNNING.update(first_process)
    scores = []
    monkeypatch.setattr(
        markdown_mod, "_score_generated_resources", lambda *_: scores.append(1)
    )
    assert _finish(client, course_id, first, succeeded_section_ids=leaves).json() == {
        "released": False,
        "scored": False,
    }
    assert scores == []
    assert _renew(client, course_id, second).json()["renewed"]
    assert _finish(client, course_id, second, succeeded_section_ids=leaves).json() == {
        "released": True,
        "scored": True,
    }
    assert scores == [1]
