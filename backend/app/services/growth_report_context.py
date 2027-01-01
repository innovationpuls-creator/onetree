"""User-scoped, read-only evidence catalog for growth reports."""

import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timezone

from pydantic import JsonValue
from sqlalchemy import func
from sqlmodel import Session, select

from app.models import (
    ChapterProgress,
    ChapterQuiz,
    ChapterQuizAttempt,
    ChapterWeakness,
    Textbook,
    TextbookSectionContent,
    UserCourseKnowledgeOutline,
    UserProfile,
)
from app.report_schemas import EvidenceRequest, ReportEvidence, ReportStats
from app.services.learning_path_service import (
    get_all_year_learning_paths,
    get_grade_courses,
)

CATALOG_LIMIT = 30
DETAIL_CHARS = 5000


def compact(value: object, limit: int | None = DETAIL_CHARS) -> str:
    """Bound untrusted educational content; never include image data URLs."""

    def clean(item: object) -> object:
        if isinstance(item, dict):
            return {k: clean(v) for k, v in item.items() if k != "data_url"}
        if isinstance(item, list):
            return [clean(v) for v in item[:30]]
        if isinstance(item, str):
            return (
                "[图片内容已省略]"
                if item.startswith("data:")
                else (
                    item
                    if limit is None or len(item) <= 2000
                    else item[:1980] + "…[内容截取]"
                )
            )
        return item

    result = json.dumps(clean(value), ensure_ascii=False, default=str)
    return (
        result
        if limit is None or len(result) <= limit
        else result[:limit] + "…[内容截取]"
    )


@dataclass
class ReportContext:
    stats: ReportStats
    profile: str
    generated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    evidence: dict[str, ReportEvidence] = field(default_factory=dict)
    tools: dict[str, tuple[str, object]] = field(default_factory=dict)
    courses: set[str] = field(default_factory=set)
    quiz_scores: dict[str, tuple[int, int]] = field(default_factory=dict)
    quiz_attempts: dict[str, int] = field(default_factory=dict)
    graded_quizzes: set[str] = field(default_factory=set)
    unavailable: set[str] = field(default_factory=set)
    prerequisites: dict[str, object] = field(default_factory=dict)
    coverage: str = ""

    def add(self, item: ReportEvidence, tool: str = "", payload: object = None) -> None:
        self.evidence[item.id] = item
        if tool:
            self.tools[item.id] = (tool, payload)

    def summary(self) -> str:
        return json.dumps(
            {
                "stats": self.stats.model_dump(),
                "profile": self.profile,
                "coverage": self.coverage,
                "evidence": [item.model_dump() for item in self.evidence.values()],
                "tools": [
                    {"evidence_id": key, "tool": tool}
                    for key, (tool, _) in self.tools.items()
                ],
                "course_ids": sorted(self.courses),
                "prerequisites": self.prerequisites,
            },
            ensure_ascii=False,
        )


def _add_paths(context: ReportContext, session: Session, uid: str) -> None:
    paths = get_all_year_learning_paths(session, uid)
    for grade, path in paths.items():
        for course in get_grade_courses(path, grade)[:CATALOG_LIMIT]:
            course_id = course.get("course_node_id")
            if not isinstance(course_id, str) or not course_id:
                continue
            context.courses.add(course_id)
            context.prerequisites[course_id] = course.get("prerequisite_node_ids", [])
            context.add(
                ReportEvidence(
                    id=f"path:{course_id}",
                    kind="path",
                    course_id=course_id,
                    title=str(course.get("course_or_chapter_theme", course_id))[:200],
                    detail=("课程目标：" + str(course.get("course_goal", "未填写")))[
                        :600
                    ],
                )
            )


def _owned_attempts(uid: str):
    return (
        select(ChapterQuizAttempt)
        .join(ChapterQuiz, ChapterQuiz.quiz_id == ChapterQuizAttempt.quiz_id)
        .where(ChapterQuizAttempt.user_uid == uid, ChapterQuiz.user_uid == uid)
    )


def _add_quizzes(context: ReportContext, session: Session, uid: str) -> None:
    first_order = (ChapterQuizAttempt.created_at, ChapterQuizAttempt.attempt_id)
    partition = ChapterQuizAttempt.quiz_id
    ranked = (
        _owned_attempts(uid)
        .with_only_columns(
            ChapterQuizAttempt.quiz_id,
            ChapterQuizAttempt.score,
            ChapterQuizAttempt.created_at,
            ChapterQuizAttempt.attempt_id,
            func.count().over(partition_by=partition).label("attempt_count"),
            func.first_value(ChapterQuizAttempt.score)
            .over(partition_by=partition, order_by=first_order)
            .label("first_score"),
            func.row_number()
            .over(
                partition_by=partition,
                order_by=tuple(column.desc() for column in first_order),
            )
            .label("latest_rank"),
        )
        .subquery()
    )
    rows = session.exec(
        select(
            ChapterQuiz,
            ranked.c.attempt_count,
            ranked.c.first_score,
            ranked.c.score,
            ranked.c.created_at,
        )
        .join(ranked, ranked.c.quiz_id == ChapterQuiz.quiz_id)
        .where(ranked.c.latest_rank == 1)
        .order_by(ranked.c.created_at.desc(), ranked.c.attempt_id.desc())
        .limit(CATALOG_LIMIT)
    ).all()
    for quiz, count, first_score, latest_score, created_at in rows:
        context.quiz_attempts[f"quiz:{quiz.quiz_id}"] = count
        context.quiz_scores[f"quiz:{quiz.quiz_id}"] = (first_score, latest_score)
        course = context.evidence.get(f"path:{quiz.course_node_id}")
        title = course.title if course else quiz.course_node_id
        context.add(
            ReportEvidence(
                id=f"quiz:{quiz.quiz_id}",
                kind="quiz",
                course_id=quiz.course_node_id
                if quiz.course_node_id in context.courses
                else None,
                title=f"{title} · 章节 {quiz.chapter_id}",
                detail=(
                    f"作答 {count} 次；首次 {first_score} 分，最近 {latest_score} 分；"
                    f"最近作答 {created_at.isoformat()}。"
                    "同一章节的题目可能重新生成，分数变化仅描述记录，不等同能力增长。"
                ),
            ),
            "read_quiz",
            quiz,
        )


def _add_sections(
    context: ReportContext, outlines: Iterable[UserCourseKnowledgeOutline]
) -> None:
    remaining = CATALOG_LIMIT
    for outline in outlines:
        if remaining <= 0:
            break
        sections = outline.outline_data.get("sections", [])
        if not isinstance(sections, list):
            continue
        for section in sections:
            if not isinstance(section, dict) or remaining <= 0:
                continue
            section_id = section.get("section_id")
            if not isinstance(section_id, str):
                continue
            remaining -= 1
            course_id = (
                outline.course_id if outline.course_id in context.courses else None
            )
            ref = f"chapter:{outline.course_id}:{section_id}"
            context.add(
                ReportEvidence(
                    id=ref,
                    kind="chapter",
                    course_id=course_id,
                    title=f"{outline.course_name} · {section.get('title', section_id)}"[
                        :300
                    ],
                    detail=("章节说明：" + str(section.get("description", "未填写")))[
                        :500
                    ],
                ),
                "read_chapter",
                (outline, section),
            )
            if section.get("source_textbook_id") and section.get("source_section_ids"):
                context.add(
                    ReportEvidence(
                        id=f"textbook:{outline.course_id}:{section_id}",
                        kind="textbook",
                        course_id=course_id,
                        title=str(section.get("source_textbook_title", "教材依据"))[
                            :200
                        ],
                        detail="课程绑定教材；需读取工具确认当前已发布且存在可用正文。",
                    ),
                    "read_textbook",
                    section,
                )


def build_report_context(session: Session, uid: str) -> ReportContext:
    profile = session.get(UserProfile, uid)
    confirmed = profile.profile_data.get("confirmed_info", {}) if profile else {}
    if not isinstance(confirmed, dict):
        confirmed = {}
    attempts_count = session.exec(
        select(func.count()).select_from(_owned_attempts(uid).subquery())
    ).one()
    tested = (
        _owned_attempts(uid)
        .with_only_columns(ChapterQuiz.course_node_id, ChapterQuiz.chapter_id)
        .distinct()
        .subquery()
    )
    tested_count = session.exec(select(func.count()).select_from(tested)).one()
    passed_count = session.exec(
        select(func.count())
        .select_from(ChapterProgress)
        .where(ChapterProgress.user_uid == uid, ChapterProgress.state == "passed")
    ).one()
    context = ReportContext(
        stats=ReportStats(
            passed_chapters=passed_count,
            attempts=attempts_count,
            tested_chapters=tested_count,
        ),
        profile=compact(
            {
                key: confirmed.get(key)
                for key in (
                    "current_grade",
                    "major",
                    "learning_method_preference",
                )
            },
            1500,
        ),
    )
    _add_paths(context, session, uid)
    _add_quizzes(context, session, uid)
    outlines = session.exec(
        select(UserCourseKnowledgeOutline)
        .where(UserCourseKnowledgeOutline.user_uid == uid)
        .order_by(UserCourseKnowledgeOutline.updated_at.desc())
        .execution_options(yield_per=10)
    )
    try:
        _add_sections(context, outlines)
    finally:
        outlines.close()
    _add_weaknesses(context, session, uid)
    context.coverage = (
        "统计覆盖截至生成时的全部通关与作答记录；详细分析目录最多收录最近 30 份测验、"
        "30 个课程小节和 30 条薄弱点，按需读取最多 6 项详情。"
        "课程路径代表学习安排，教材和资源不代表已掌握。"
    )
    if not attempts_count:
        context.coverage += (
            "尚无测验作答记录，本报告仅回顾目标与路径，学习表现待测验验证。"
        )
    return context


def _add_weaknesses(context: ReportContext, session: Session, uid: str) -> None:
    rows = session.exec(
        select(ChapterWeakness)
        .where(
            ChapterWeakness.user_uid == uid,
        )
        .order_by(ChapterWeakness.created_at.desc())
        .limit(CATALOG_LIMIT)
    ).all()
    for row in rows:
        context.add(
            ReportEvidence(
                id=f"weakness:{row.weakness_id}",
                kind="weakness",
                title=row.knowledge_point_name or row.knowledge_point_id,
                course_id=row.course_node_id
                if row.course_node_id in context.courses
                else None,
                detail=f"章节 {row.chapter_id}；记录时间 {row.created_at.isoformat()}；"
                f"严重程度 {row.severity}。这是历史薄弱点记录，不代表目前仍未掌握；"
                "资源生成是否消费该记录不代表已经解决。",
            )
        )


QUIZ_DETAIL_CHARS = 7500


def _quiz_detail(
    quiz: ChapterQuiz, attempts: list[ChapterQuizAttempt], cursor: str | None
) -> tuple[str, bool]:
    """Keep each answer and its matching feedback in a parseable preview."""
    from app.services.forest_progress_service import attempt_is_for_current_questions

    fields: dict[str, tuple[dict, str, int]] = {}

    def field(name: str, value: object, size: int) -> dict:
        view: dict = {}
        raw = (
            value
            if isinstance(value, str) and not value.startswith("data:")
            else compact(value, None)
        )
        fields[name] = (view, raw, size)
        return view

    questions = [q for q in quiz.questions[:3] if q.get("question_id")]
    records = []
    graded = False
    for i, row in enumerate(attempts):
        matches = attempt_is_for_current_questions(row, quiz)
        record: dict = {
            "score": row.score,
            "created_at": row.created_at,
            "current_version": matches,
        }
        records.append(record)
        if not matches:
            continue
        grading = row.grading_result or {}
        record["summary"] = field(f"s{i}", grading.get("summary", ""), 180)
        record["answers"] = {}
        record["feedback"] = []
        grades = {
            g.get("question_id"): g
            for g in grading.get("question_results") or []
            if isinstance(g, dict) and isinstance(g.get("question_id"), str)
        }
        for j, q in enumerate(questions):
            qid = q["question_id"]
            answer = (row.answers or {}).get(qid)
            record["answers"][qid] = field(f"a{i}q{j}", answer, 165)
            if qid not in grades:
                continue
            grade = grades[qid]
            score, feedback = grade.get("score"), grade.get("feedback", "")
            record["feedback"].append(
                {
                    "question_id": qid,
                    "score": score,
                    "feedback": field(f"g{i}q{j}", feedback, 140),
                }
            )
            if (
                answer
                and q.get("prompt")
                and type(score) in (float, int)
                and score > 0
                and isinstance(feedback, str)
                and feedback.strip()
            ):
                graded = True
    preview = {
        "attempts": records,
        "questions": [
            {"id": q["question_id"], "prompt": field(f"p{j}", q.get("prompt", ""), 300)}
            for j, q in enumerate(questions)
        ]
        if any(r["current_version"] for r in records)
        else [],
        "note": "仅 current_version 为真时匹配题目。用 next_cursor 续读。",
    }

    return _render_quiz_detail(preview, fields, cursor), graded and cursor is None


def _render_quiz_detail(
    preview: dict, fields: dict[str, tuple[dict, str, int]], cursor: str | None
) -> str:
    def encode(value: dict) -> str:
        return json.dumps(value, default=str, ensure_ascii=False, separators=(",", ":"))

    def excerpt(key: str, raw: str, start: int, size: int) -> dict:
        end = start + size
        more = end < len(raw)
        return {
            "text": raw[start:end],
            "truncated": more,
            "next_offset": end if more else None,
            "next_cursor": f"{key}.{end}" if more else None,
        }

    if cursor is not None:
        key, _, offset = cursor.partition(".")
        if key not in fields or not offset.isascii() or not offset.isdecimal():
            raise ValueError("无效的测验续读位置")
        raw = fields[key][1]
        if not 0 < int(offset) < len(raw):
            raise ValueError("测验续读位置已失效")
        # 1000 code points also fit if all are JSON-escaped control characters.
        return encode(excerpt(key, raw, int(offset), 1000))

    for divisor in (1, 2, 4, 8, 16):
        for key, (view, raw, limit) in fields.items():
            view.update(excerpt(key, raw, 0, limit // divisor))
        result = encode(preview)
        if len(result) <= QUIZ_DETAIL_CHARS:
            return result
    raise ValueError("测验标识过长，无法提供完整证据结构")


def read_report_evidence(
    session: Session, uid: str, context: ReportContext, request: EvidenceRequest
) -> str:
    tool, payload = context.tools.get(request.evidence_id, ("", None))
    if not tool or tool != request.tool:
        raise ValueError("报告工具请求超出本次证据范围")
    if tool == "read_quiz" and isinstance(payload, ChapterQuiz):
        rows = session.exec(
            select(ChapterQuizAttempt)
            .where(
                ChapterQuizAttempt.user_uid == uid,
                ChapterQuizAttempt.quiz_id == payload.quiz_id,
            )
            .order_by(
                ChapterQuizAttempt.created_at.desc(),
                ChapterQuizAttempt.attempt_id.desc(),
            )
            .limit(3)
        ).all()
        text, graded = _quiz_detail(payload, list(rows), request.cursor)
        if graded:
            context.graded_quizzes.add(request.evidence_id)
        return text
    if request.cursor is not None:
        raise ValueError("只有测验详情支持续读")
    if tool == "read_chapter" and isinstance(payload, tuple):
        outline, section = payload
        section_id = section["section_id"]
        from app.services.course_knowledge_service import published_section

        source, resource = published_section(outline.outline_data, section_id)
        return compact(
            {
                "section": section,
                "source": source,
                "resource": resource,
            }
        )
    if tool == "read_textbook" and isinstance(payload, dict):
        content = _read_textbook(session, payload)
        if content is None:
            context.unavailable.add(request.evidence_id)
            return "教材未发布或正文不可用，无可引用正文。"
        context.evidence[request.evidence_id].detail = content[:1200]
        return content
    raise ValueError("报告工具数据不可用")


def _read_textbook(session: Session, section: dict[str, JsonValue]) -> str | None:
    textbook = session.get(Textbook, section["source_textbook_id"])
    if textbook is None or textbook.student_availability_status != "published":
        return None
    ids = section["source_section_ids"]
    if not isinstance(ids, list) or not all(isinstance(value, str) for value in ids):
        return None
    rows = session.exec(
        select(TextbookSectionContent)
        .where(
            TextbookSectionContent.textbook_id == textbook.textbook_id,
            TextbookSectionContent.section_id.in_(ids[:7]),
        )
        .order_by(TextbookSectionContent.order_index)
    ).all()
    sections = [
        f"{row.title}\n{row.content_zh or row.content_original}"
        for row in rows
        if (row.content_zh or row.content_original).strip()
    ]
    if not sections:
        return None
    return (textbook.title + "\n" + "\n\n".join(sections))[:DETAIL_CHARS]
