"""Internal helpers for the TS gateway's section resource pipeline (M7).

The model writes the Markdown document and the HTML animation, and the video agent
searches for videos. Gating, the chapter lock, prompts built from the textbook
evidence pack, every quality check, video verification, the deterministic animation
fallback, the placeholder composition and the per-section atomic persistence stay
here and are exposed through narrow internal endpoints.
"""

from __future__ import annotations

import copy
import json
import logging
from datetime import datetime, timedelta, timezone

from sqlmodel import Session, select

from app.models import ChapterGenerationLease, ChapterWeakness, UserProfile
from app.orchestration.agents.course_resources import animation as animation_mod
from app.orchestration.agents.course_resources import bilibili as bilibili_mod
from app.orchestration.agents.course_resources import common as common_mod
from app.orchestration.agents.course_resources import compose as compose_mod
from app.orchestration.agents.course_resources import main as resource_main
from app.orchestration.agents.course_resources import markdown as markdown_mod
from app.orchestration.agents.course_resources import video as video_mod
from app.orchestration.agents.course_resources.markdown_prompts import (
    markdown_system_prompt,
)
from app.orchestration.agents.prompts import SECTION_HTML_ANIMATION_AGENT_SYSTEM_PROMPT
from app.orchestration.contracts import QualityResult, quality_passed
from app.orchestration.recovery import (
    finish_section_regeneration,
    regenerating_section_ids,
    section_regeneration,
    start_section_regeneration,
    update_section_phase_checkpoint,
)
from app.orchestration.source_mode import section_source_issue
from app.services.course_generation_status_service import (
    BUSY_MESSAGE,
    LEASE_LOST_MESSAGE,
    LEASE_TTL_SECONDS,
    ChapterLeaseLostError,
    CourseGenerationStatus,
    assert_course_generation_lease,
    finish_course_generation,
    get_course_generation_status,
    renew_course_generation,
    start_course_generation,
)
from app.services.course_knowledge_service import (
    get_user_course_knowledge_outline,
    upsert_user_course_knowledge_outline,
)
from app.services.forest_progress_service import weak_point_section_refs
from app.services.forest_service import (
    chapter_generation_is_available,
    first_generatable_chapter_id,
)
from app.services.knowledge_base_service import require_student_visible_textbooks
from app.services.leaf_service import is_current_leaf_course
from app.services.learning_path_service import (
    get_all_year_learning_paths,
    get_latest_grade_year,
)
from app.services.student_lock import lock_student

logger = logging.getLogger(__name__)

PHASES = ("markdown", "video", "animation", "compose")
_STORE_KEYS = {
    "markdown": "section_markdowns",
    "video": "section_video_links",
    "animation": "section_html_animations",
}
_clean = common_mod._clean_text


class ResourceRequestError(ValueError):
    """The request cannot be served; the message is safe to show the student."""


def _load(session: Session, user_uid: str, course_id: str) -> dict:
    outline = get_user_course_knowledge_outline(session, user_uid, course_id)
    if not isinstance(outline, dict):
        raise ResourceRequestError("请先生成课程大纲。")
    return outline


def _state(session: Session, user_uid: str, outline: dict) -> dict:
    row = session.get(UserProfile, user_uid)
    return {
        "user_id": user_uid,
        "profile": row.profile_data
        if row is not None and isinstance(row.profile_data, dict)
        else None,
        "year_learning_paths": get_all_year_learning_paths(session, user_uid),
        "latest_grade_year": get_latest_grade_year(session, user_uid),
        "course_knowledge": outline,
    }


def _section(outline: dict, section_id: str) -> dict:
    section = common_mod._section_by_id(outline, section_id)
    if section is None or int(section.get("depth", 1)) <= 1:
        raise ResourceRequestError("指定小节无法定位。")
    return section


def _source_checked_section(outline: dict, section_id: str) -> dict:
    """写正文的小节必须来源完整：教材课丢了绑定时如实报错，不当成无教材课。"""
    section = _section(outline, section_id)
    _require_section_sources([section])
    return section


def _require_section_sources(sections: list[dict]) -> None:
    for section in sections:
        if issue := section_source_issue(section):
            raise ResourceRequestError(
                f"小节「{_clean(section.get('title'))}」{issue}，请重新生成课程大纲。"
            )


def _checkpoint_status(outline: dict, section_id: str) -> dict[str, str]:
    stored = outline.get("section_resource_checkpoints")
    stored = stored.get(section_id) if isinstance(stored, dict) else None
    return {
        phase: str((stored or {}).get(phase, {}).get("status", ""))
        for phase in PHASES
        if isinstance(stored, dict) and isinstance(stored.get(phase), dict)
    }


def _working_outline(outline: dict, section_id: str) -> dict:
    """生成这一节时看到的大纲：重新生成中只有新一版的正文、视频和动画，没有旧版的。"""
    record = section_regeneration(outline, section_id)
    if record is None:
        return outline
    working = dict(outline)
    for key in _STORE_KEYS.values():
        stored = outline.get(key)
        bucket = dict(stored) if isinstance(stored, dict) else {}
        bucket.pop(section_id, None)
        if key in record:
            bucket[section_id] = record[key]
        working[key] = bucket
    return working


def _record_restarts(
    session: Session,
    user_uid: str,
    outline: dict,
    section_ids: list[str],
    mode: str,
    focus: str,
) -> dict:
    """记下这次运行要从头重做的小节，返回更新后的大纲。

    全新的重新生成是整章；续跑只有旧数据里没留下记录的小节，其余按检查点接着做。
    """
    restart = section_ids
    if mode != "regenerate":
        unfinished = regenerating_section_ids(outline)
        restart = [
            sid
            for sid in section_ids
            if sid in unfinished and section_regeneration(outline, sid) is None
        ]
    if not restart:
        return outline
    outline = copy.deepcopy(outline)
    for sid in restart:
        start_section_regeneration(outline, sid, focus)
    upsert_user_course_knowledge_outline(session, user_uid, outline)
    return outline


def _focus_question(
    outline: dict,
    chapter_id: str,
    section_ids: list[str],
    confirm_resume: bool,
    mode: str,
) -> dict | None:
    """`generate` 要先问学生侧重点时的应答；可以直接开始或续跑时为 None。"""
    if mode != "generate":
        return None
    question = {"status": "needs_focus", "chapter_section_id": chapter_id}
    if set(section_ids) & set(regenerating_section_ids(outline)):
        if not confirm_resume:
            return None
        records = (section_regeneration(outline, sid) or {} for sid in section_ids)
        focuses = (_clean(record.get("focus")) for record in records)
        # 旧数据没有记下侧重点时为空。
        return {**question, "unfinished_focus": next(filter(None, focuses), "")}
    # Only a fully generated chapter asks for a focus; a partly failed one resumes.
    composed = outline.get("section_composed_markdowns")
    if isinstance(composed, dict) and all(sid in composed for sid in section_ids):
        return question
    return None


def _section_info(outline: dict, target: dict) -> dict:
    sid = _clean(target.get("section_id"))
    composed = outline.get("section_composed_markdowns")
    markdowns = _working_outline(outline, sid).get("section_markdowns")
    stored = markdowns.get(sid) if isinstance(markdowns, dict) else None
    return {
        "section_id": sid,
        "title": _clean(target.get("title")),
        "checkpoints": _checkpoint_status(outline, sid),
        "has_composed": isinstance(composed, dict) and sid in composed,
        "has_markdown": isinstance(stored, dict),
    }


def _chapter_section_weaknesses(
    session: Session, user_uid: str, course_id: str, chapter_id: str, outline: dict
) -> dict[str, dict[str, str]]:
    """Snapshot pending quiz weaknesses with a known section in this chapter."""
    rows = session.exec(
        select(ChapterWeakness).where(
            ChapterWeakness.user_uid == user_uid,
            ChapterWeakness.course_node_id == course_id,
            ChapterWeakness.chapter_id == chapter_id,
            ChapterWeakness.consumed.is_(False),
        )
    ).all()
    if not rows:
        return {}
    refs = weak_point_section_refs(
        outline,
        chapter_id,
        [
            {
                "knowledge_point_id": row.knowledge_point_id,
                "source_section_id": row.source_section_id,
            }
            for row in rows
        ],
    )
    by_section: dict[str, dict[str, str]] = {}
    for row, ref in zip(rows, refs, strict=True):
        if section_id := ref["section_id"]:
            by_section.setdefault(section_id, {})[row.weakness_id] = (
                row.knowledge_point_name or row.knowledge_point_id
            )
    return by_section


def _utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _lease_expiry() -> datetime:
    return _utc_now() + timedelta(seconds=LEASE_TTL_SECONDS)


def _live_record(
    session: Session, key: tuple[str, str, str], lease_id: str
) -> ChapterGenerationLease | None:
    row = session.get(
        ChapterGenerationLease, key, with_for_update=True, populate_existing=True
    )
    if row and row.lease_id == lease_id and row.expires_at > _utc_now():
        return row
    return None


def _chapter_reference(session, user_uid, course_id, outline, chapter_ref):
    ref = chapter_ref.strip()
    if not ref or ref in {"default", "__default__"}:
        ref = first_generatable_chapter_id(session, user_uid, course_id, outline) or ""
    return ref


def prepare_generation(
    session: Session,
    user_uid: str,
    course_id: str,
    chapter_ref: str,
    mode: str,
    regeneration_focus: str = "",
    *,
    confirm_resume: bool = False,
) -> dict:
    """Gate a chapter generation and, when allowed, take the chapter lock.

    A regeneration is recorded with its focus before any section runs, so a later
    ``generate`` picks up whatever it left unfinished. With ``confirm_resume`` that
    ``generate`` starts nothing and answers `needs_focus` with ``unfinished_focus``,
    so the student can choose between resuming and a new focus.

    Returns a status of `refused` (message), `needs_focus`, `busy` or `ready`.
    """
    lock_student(session, user_uid)
    outline = get_user_course_knowledge_outline(session, user_uid, course_id)
    if not is_current_leaf_course(session, user_uid, course_id):
        return {"status": "refused", "message": "只能为当前课程生成教学内容。"}
    ref = _chapter_reference(session, user_uid, course_id, outline, chapter_ref)
    if not ref or not chapter_generation_is_available(
        session, user_uid, course_id, ref, outline
    ):
        return {"status": "refused", "message": "通过章节测验后会开放下一章内容生成。"}
    if not isinstance(outline, dict):
        return {"status": "refused", "message": "请先生成课程大纲。"}
    try:
        require_student_visible_textbooks(session, outline)
        targets = common_mod._target_sections_for_scope(
            outline, ref, "chapter_sections"
        )
        _require_section_sources(targets)
    except ValueError as exc:
        return {"status": "refused", "message": str(exc)}
    if not targets:
        return {"status": "refused", "message": "这一章没有可生成的小节。"}

    active = session.get(
        ChapterGenerationLease,
        (user_uid, course_id, ref),
        with_for_update=True,
        populate_existing=True,
    )
    if active and active.expires_at > _utc_now():
        return {"status": "busy", "message": BUSY_MESSAGE}
    target_ids = [_clean(t.get("section_id")) for t in targets]
    question = _focus_question(outline, ref, target_ids, confirm_resume, mode)
    weaknesses = (
        _chapter_section_weaknesses(session, user_uid, course_id, ref, outline)
        if question is None
        else {}
    )
    try:
        lease = start_course_generation(
            user_uid, course_id, ref, section_weaknesses=weaknesses, persisted=True
        )
    except ValueError as exc:
        return {"status": "busy", "message": str(exc)}
    if question is not None:
        # 先拿到租约再问：正在运行的重新生成应答“繁忙”，不算没完成。
        finish_course_generation(user_uid, course_id, ref, lease.lease_id)
        return question

    try:
        session.merge(
            ChapterGenerationLease(
                user_uid=user_uid,
                course_id=course_id,
                chapter_id=ref,
                lease_id=lease.lease_id,
                section_weaknesses=weaknesses,
                expires_at=_lease_expiry(),
            )
        )
        outline = _record_restarts(
            session, user_uid, outline, target_ids, mode, regeneration_focus.strip()
        )
        session.commit()
    except Exception:
        session.rollback()
        finish_course_generation(user_uid, course_id, ref, lease.lease_id)
        raise
    return {
        "status": "ready",
        "course_id": course_id,
        "course_name": _clean(outline.get("course_name")),
        "chapter_section_id": ref,
        "lease_id": lease.lease_id,
        "sections": [_section_info(outline, target) for target in targets],
    }


def markdown_prompt(
    session: Session,
    user_uid: str,
    course_id: str,
    section_id: str,
    issue: str,
    regeneration_focus: str,
) -> dict:
    outline = _load(session, user_uid, course_id)
    section = _source_checked_section(outline, section_id)
    record = section_regeneration(outline, section_id) or {}
    focus = regeneration_focus.strip() or _clean(record.get("focus"))
    query = markdown_mod._markdown_expansion_input(
        _state(session, user_uid, outline),
        outline,
        section,
        issue or "请生成完整 Markdown 教学文档。",
        "",
        "完整文档",
    )
    chapter_id = common_mod._root_section_id_for_section(outline, section)
    generation = get_course_generation_status(
        user_uid, course_id, chapter_id=chapter_id, session=session
    )
    weaknesses = generation.section_weaknesses.get(section_id) if generation else None
    if weaknesses:
        names = list(dict.fromkeys(weaknesses.values()))
        query += "\n\n请在本节讲解和练习中重点覆盖这些测验薄弱知识点：" + json.dumps(
            names, ensure_ascii=False
        )
    if focus:
        query += f"\n\n学生希望下一版重点侧重：{focus}"
    return {
        "system_prompt": markdown_system_prompt(section),
        "query": query,
    }


def validate_markdown(
    session: Session,
    user_uid: str,
    course_id: str,
    section_id: str,
    raw_output: str,
    *,
    video_briefs: list[dict] | None = None,
    animation_briefs: list[dict] | None = None,
) -> dict:
    outline = _load(session, user_uid, course_id)
    section = _source_checked_section(outline, section_id)
    headings = common_mod._REQUIRED_MARKDOWN_HEADING_TITLES

    def bodies_of(data: dict) -> dict[str, str]:
        return {
            heading: markdown_mod._markdown_section_body(
                _clean(data.get("markdown")), heading
            )
            for heading in headings
        }

    data = markdown_mod._markdown_data_from_full_document(raw_output, section)
    submitted_briefs = video_briefs is not None or animation_briefs is not None
    if submitted_briefs:
        data["video_briefs"] = video_briefs or []
        data["animation_briefs"] = animation_briefs or []
    data = markdown_mod._normalize_markdown_resources(data, section)
    # Judge what the model actually wrote before composing, so it can repair itself.
    written = _clean(data.get("markdown"))
    raw_issues = [
        issue
        for heading in headings
        if (
            issue := markdown_mod._markdown_section_body_issue(
                heading, markdown_mod._markdown_section_body(written, heading)
            )
        )
    ]
    if submitted_briefs:
        # 规划不完整时，归一化会悄悄换成按标题拼的模板规划，动画和视频检索都会变成
        # 空话：在那之前把问题交还给模型修正。
        raw_issues += markdown_mod._submitted_brief_issues(
            video_briefs or [], animation_briefs or []
        )
    if raw_issues:
        return {"ok": False, "issue": "；".join(raw_issues)}
    data = markdown_mod._compose_llm_section_markdown(data, section, bodies_of(data))
    data = markdown_mod._normalize_markdown_resources(data, section)
    issue = markdown_mod._markdown_quality_issue(
        _clean(data.get("markdown")),
        section,
        data.get("video_briefs"),
        data.get("animation_briefs"),
    )
    if issue:
        return {"ok": False, "issue": issue}
    cleaned, reason = common_mod._extract_recommendation_reason(
        _clean(data.get("markdown"))
    )
    video_briefs = data.get("video_briefs")
    animation_briefs = data.get("animation_briefs")
    return {
        "ok": True,
        "value": {
            "user_id": user_uid,
            "section_id": section_id,
            "parent_section_id": section.get("parent_section_id"),
            "title": _clean(section.get("title")) or _clean(data.get("title")),
            "markdown": cleaned,
            "video_briefs": video_briefs if isinstance(video_briefs, list) else [],
            "animation_briefs": animation_briefs
            if isinstance(animation_briefs, list)
            else [],
            "recommendation_reason": reason,
            "generated_at": common_mod._now_iso(),
        },
    }


def video_context(
    session: Session, user_uid: str, course_id: str, section_id: str
) -> dict:
    """Section + video briefs for the gateway's video agent (it searches by itself)."""
    outline = _working_outline(_load(session, user_uid, course_id), section_id)
    section = _section(outline, section_id)
    stored = (outline.get("section_markdowns") or {}).get(section_id)
    briefs = stored.get("video_briefs") if isinstance(stored, dict) else None
    return video_mod._video_context(briefs, section, outline)


async def verify_video(url: str) -> dict:
    """Is this a real public Bilibili video? Returns metadata for the agent."""
    url = (url or "").strip().removesuffix("/")
    if not bilibili_mod._bilibili_bvid_from_url(url):
        return {
            "ok": False,
            "reason": "不是精确的 Bilibili 视频页地址（需要 /video/BV…）。",
        }
    metadata = await bilibili_mod._verify_bilibili_video_metadata(url)
    if metadata.get("status") != "ok" or not metadata.get("title"):
        return {"ok": False, "reason": metadata.get("reason") or "视频无法校验。"}
    return {
        "ok": True,
        "url": url,
        "title": metadata["title"],
        "text": str(metadata.get("text") or "")[:600],
    }


async def compose_video(
    session: Session,
    user_uid: str,
    course_id: str,
    section_id: str,
    videos: list[dict],
    unavailable_reason: str = "",
) -> dict:
    """Turn the agent's picks into the stored video block, re-verifying every URL.

    ``{"ok": False, "issue": ...}`` lets the agent repair its submission; a finished
    block is ``{"ok": True, "status": "available" | "unavailable", "value": ...}``.
    """
    outline = _working_outline(_load(session, user_uid, course_id), section_id)
    section = _section(outline, section_id)
    stored = (outline.get("section_markdowns") or {}).get(section_id)
    briefs = stored.get("video_briefs") if isinstance(stored, dict) else None
    base = {
        "user_id": user_uid,
        "section_id": section_id,
        "parent_section_id": section.get("parent_section_id"),
        "title": common_mod._section_title(outline, section),
        "query": "",
        "generated_at": common_mod._now_iso(),
    }
    if not videos:
        reason = unavailable_reason.strip() or "视频资源为空或未绑定 brief。"
        return {
            "ok": True,
            "status": "unavailable",
            "value": {
                **base,
                "status": "unavailable",
                "failure_reason": f"未找到合格视频：{reason}",
                "videos": [],
            },
        }
    checked = []
    for video in videos:
        verdict = await verify_video(str(video.get("url") or ""))
        if not verdict["ok"]:
            return {
                "ok": False,
                "issue": f"{video.get('url')}：{verdict['reason']}",
            }
        checked.append(
            {
                "brief_id": video.get("brief_id"),
                "title": verdict["title"],
                "url": verdict["url"],
                "source": "Bilibili",
            }
        )
    normalized = video_mod._normalize_videos(checked, briefs)
    issue = video_mod._native_video_quality_issue(normalized, briefs)
    if issue:
        return {"ok": False, "issue": issue}
    return {
        "ok": True,
        "status": "available",
        "value": {
            **base,
            "status": "available",
            "failure_reason": "",
            "videos": normalized,
        },
    }


def _animation_briefs(outline: dict, section: dict) -> tuple[object, list[dict]]:
    stored = (outline.get("section_markdowns") or {}).get(
        _clean(section.get("section_id"))
    )
    raw = stored.get("animation_briefs") if isinstance(stored, dict) else None
    return raw, markdown_mod._normalize_markdown_animation_briefs(section, raw)


def animation_prompt(
    session: Session,
    user_uid: str,
    course_id: str,
    section_id: str,
    issue: str,
    previous_html: str,
) -> dict:
    outline = _working_outline(_load(session, user_uid, course_id), section_id)
    section = _section(outline, section_id)
    _raw, briefs = _animation_briefs(outline, section)
    if not briefs:
        return {"needed": False}
    state = _state(session, user_uid, outline)
    query = (
        animation_mod._animation_repair_input(
            state, outline, section, issue, previous_html
        )
        if issue
        else animation_mod._animation_input(state, outline, section)
    )
    return {
        "needed": True,
        "system_prompt": SECTION_HTML_ANIMATION_AGENT_SYSTEM_PROMPT,
        "query": query,
    }


def _animation_value(outline: dict, section: dict, animations: list[dict]) -> dict:
    section_id = _clean(section.get("section_id"))
    return {
        "section_id": section_id,
        "parent_section_id": section.get("parent_section_id"),
        "title": common_mod._section_title(outline, section),
        "animations": animations,
        "generated_at": common_mod._now_iso(),
    }


def validate_animations(
    session: Session,
    user_uid: str,
    course_id: str,
    section_id: str,
    raw_animations: list[dict],
    *,
    fallback: bool = False,
) -> dict:
    outline = _working_outline(_load(session, user_uid, course_id), section_id)
    section = _section(outline, section_id)
    raw_briefs, briefs = _animation_briefs(outline, section)
    if not briefs:
        return {"ok": True, "value": _animation_value(outline, section, [])}
    try:
        animations = animation_mod._normalize_animations(
            animation_mod._deterministic_animation_data(briefs, section)
            if fallback
            else raw_animations,
            briefs,
        )
    except Exception as exc:  # noqa: BLE001 - normalisation errors are model-facing issues
        return {"ok": False, "issue": f"动画结构无法解析：{exc}"}
    issue = animation_mod._normalized_animation_quality_issue(
        animations, raw_briefs, section
    )
    if issue or not animations:
        return {"ok": False, "issue": issue or "动画为空。"}
    return {"ok": True, "value": _animation_value(outline, section, animations)}


def _refs(phase: str, outline: dict, section_id: str) -> dict:
    if phase == "markdown":
        return resource_main._section_markdown_output_refs(outline, section_id)
    if phase == "video":
        return resource_main._section_video_output_refs(outline, section_id)
    if phase == "animation":
        return resource_main._section_animation_output_refs(outline, section_id)
    return resource_main._section_compose_output_refs(outline, section_id)


def _store_phase(outline: dict, section_id: str, phase: str, value: dict) -> None:
    """就地写入一个阶段的结果。已有讲解的小节先存成新一版，拼装成功才替换。"""
    composed = outline.get("section_composed_markdowns")
    if (
        phase == "markdown"
        and isinstance(composed, dict)
        and section_id in composed
        and section_regeneration(outline, section_id) is None
    ):
        start_section_regeneration(outline, section_id, "")
    record = section_regeneration(outline, section_id)

    def bucket(key: str) -> tuple[dict, str]:
        if record is not None:
            return record, key
        return outline.setdefault(key, {}), section_id

    target, key = bucket(_STORE_KEYS[phase])
    target[key] = value
    if phase != "markdown":
        return
    # 视频和动画是按正文里的规划做的：正文换了，之前做的都不能再用。
    for stale in ("video", "animation"):
        target, key = bucket(_STORE_KEYS[stale])
        target.pop(key, None)
    checkpoints = (outline.get("section_resource_checkpoints") or {}).get(section_id)
    if isinstance(checkpoints, dict):
        for stale in ("video", "animation", "compose"):
            checkpoints.pop(stale, None)


def _publish_section(outline: dict, section_id: str) -> list[str]:
    """就地拼装这一节，并让正文、视频、动画和拼装结果一起换成同一版。"""
    working = _working_outline(outline, section_id)
    parts = {
        phase: (working.get(key) or {}).get(section_id)
        for phase, key in _STORE_KEYS.items()
    }
    markdown = parts["markdown"]
    if not isinstance(markdown, dict) or not _has_markdown(markdown):
        raise ResourceRequestError("小节正文尚未生成，无法拼装。")
    value = compose_mod._compose_section_content(
        markdown, parts["video"] or {}, parts["animation"] or {}
    )
    for key in _STORE_KEYS.values():
        if key in working:
            outline[key] = working[key]
    outline.setdefault("section_composed_markdowns", {})[section_id] = value
    finish_section_regeneration(outline, section_id)
    errors = outline.get("section_resource_errors")
    if isinstance(errors, dict):
        errors.pop(section_id, None)
    return markdown.get("quiz_weakness_ids", [])


def _has_markdown(value: dict) -> bool:
    text = value.get("markdown")
    return isinstance(text, str) and bool(_clean(text))


def _consume_section_weaknesses(
    session: Session, user_uid: str, course_id: str, chapter_id: str, ids: list[str]
) -> None:
    if not ids:
        return
    rows = session.exec(
        select(ChapterWeakness).where(
            ChapterWeakness.user_uid == user_uid,
            ChapterWeakness.course_node_id == course_id,
            ChapterWeakness.chapter_id == chapter_id,
            ChapterWeakness.consumed.is_(False),
            ChapterWeakness.weakness_id.in_(ids),
        )
    )
    for row in rows:
        row.consumed = True
        session.add(row)


def _complete_section_phase(
    session: Session,
    outline: dict,
    generation: CourseGenerationStatus,
    section_id: str,
    phase: str,
    value: dict | None,
) -> QualityResult | None:
    if phase == "compose":
        ids = _publish_section(outline, section_id)
        _consume_section_weaknesses(
            session,
            generation.user_uid,
            generation.course_node_id,
            generation.chapter_section_id,
            ids,
        )
        return quality_passed()
    if not value:
        raise ResourceRequestError("缺少阶段结果。")
    if phase == "markdown":
        if not _has_markdown(value):
            raise ResourceRequestError("缺少小节正文。")
        # Persist the snapshot alongside this Markdown for a later compose retry.
        ids = list(generation.section_weaknesses.get(section_id, {}))
        value = {**value, "quiz_weakness_ids": ids}
    _store_phase(outline, section_id, phase, value)
    if phase == "video" and (
        value.get("status") != "available"
        or not any(
            _clean(video.get("url"))
            for video in compose_mod._video_by_brief_id(value).values()
        )
    ):
        return None
    if phase == "animation" and not compose_mod._animation_by_brief_id(value):
        return None
    return quality_passed()


def save_section_phase(
    session: Session,
    user_uid: str,
    course_id: str,
    section_id: str,
    phase: str,
    value: dict | None,
    failure: str,
    chapter_id: str,
    lease_id: str,
) -> dict:
    """Atomically merge one section's phase result under the student lock.

    Acquire the student and durable lease locks in the same order as prepare.
    A request may reach a different backend from the one that started the run.
    """
    if phase not in PHASES:
        raise ResourceRequestError("未知的资源阶段。")
    chapter_key = chapter_id.strip()
    key = (user_uid, course_id, chapter_key)
    try:
        lock_student(session, user_uid)
        row = _live_record(session, key, lease_id)
        if row is not None:
            renew_course_generation(
                *key, lease_id, recovered_weaknesses=row.section_weaknesses
            )
        generation = assert_course_generation_lease(*key, lease_id)
        if generation.persisted and row is None:
            raise ChapterLeaseLostError(LEASE_LOST_MESSAGE)
        outline = copy.deepcopy(_load(session, user_uid, course_id))
        section = _section(outline, section_id)
        chapter_root = common_mod._resolve_root_section_for_reference(
            outline, chapter_key
        )
        chapter_root_id = (
            _clean(chapter_root.get("section_id"))
            if isinstance(chapter_root, dict)
            else ""
        )
        if (
            not chapter_root_id
            or common_mod._root_section_id_for_section(outline, section)
            != chapter_root_id
        ):
            raise ResourceRequestError("指定小节不属于该章节。")
        failure = failure.strip()
        failed = bool(failure)
        if failed:
            quality = QualityResult(
                passed=False, severity="recoverable", reason=failure
            )
            outline.setdefault("section_resource_errors", {})[section_id] = {
                "section_id": section_id,
                "phase": phase,
                "message": failure,
                "retryable": True,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
        else:
            quality = _complete_section_phase(
                session, outline, generation, section_id, phase, value
            )
        refs = (
            {}
            if failed
            else _refs(phase, _working_outline(outline, section_id), section_id)
        )
        outline = update_section_phase_checkpoint(
            outline,
            section_id=section_id,
            phase=phase,
            status="failed" if failed else "completed",
            output_refs=refs,
            quality_result=quality.to_dict() if quality is not None else None,
            failure_reason=failure,
        )
        upsert_user_course_knowledge_outline(session, user_uid, outline, commit=False)
        assert_course_generation_lease(*key, lease_id)
        if row is not None and row.expires_at <= _utc_now():
            raise ChapterLeaseLostError(LEASE_LOST_MESSAGE)
        session.commit()
    except Exception:
        session.rollback()
        raise
    return {
        "section_id": section_id,
        "phase": phase,
        "output_refs": refs,
        "title": _clean(section.get("title")),
    }


def finish_generation(
    session: Session,
    user_uid: str,
    course_id: str,
    chapter_id: str,
    succeeded_section_ids: list[str],
    lease_id: str,
) -> dict:
    """Release this run's chapter lease if still owned; score only while owning it."""
    key = (user_uid, course_id, chapter_id)
    lost = {"released": False, "scored": False}
    lock_student(session, user_uid)
    record = _live_record(session, key, lease_id)
    if record is None:
        return lost
    scored = False
    if succeeded_section_ids:
        try:
            with session.begin_nested():
                outline = get_user_course_knowledge_outline(
                    session, user_uid, course_id
                )
                if isinstance(outline, dict):
                    markdown_mod._score_generated_resources(session, user_uid, outline)
                    scored = True
        except Exception:  # Scoring is optional, releasing a valid lease is not.
            logger.warning(
                "Resource scoring failed for %s/%s", user_uid, course_id, exc_info=True
            )
    if record.expires_at <= _utc_now():
        session.rollback()
        return lost
    session.delete(record)
    session.commit()
    finish_course_generation(*key, lease_id)
    return {"released": True, "scored": scored}


def renew_generation(
    session: Session, user_uid: str, course_id: str, chapter_id: str, lease_id: str
) -> dict:
    key = (user_uid, course_id, chapter_id)
    row = _live_record(session, key, lease_id)
    if row is None or not renew_course_generation(
        *key, lease_id, recovered_weaknesses=row.section_weaknesses
    ):
        return {"renewed": False}
    row.expires_at = _lease_expiry()
    session.add(row)
    session.commit()
    return {"renewed": True}
