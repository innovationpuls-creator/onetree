"""Bounded evidence selection followed by validated report generation."""

import re
import unicodedata

from app.report_schemas import GrowthReport, ReportNarrative
from app.services.growth_report_context import ReportContext


def validate_narrative(
    report: ReportNarrative, context: ReportContext, selected: set[str]
) -> None:
    _validate_observed_scores(report, context)
    for item in [*report.strengths, *report.improvements, *report.actions]:
        for ref in item.evidence_ids:
            _validate_reference(ref, context, selected)
    for item in report.strengths:
        if not context.graded_quizzes.intersection(selected, item.evidence_ids):
            raise ValueError(
                "优势须先读取对应的测验，且有当前题目的作答、正分与逐题反馈"
            )
    if context.stats.attempts == 0 and report.strengths:
        raise ValueError("无测验记录时不能评价已表现出的优势")
    for action in report.actions:
        if action.course_id is not None and action.course_id not in context.courses:
            raise ValueError("报告建议指向未知课程")


_SCORE = re.compile(
    r"(?:(?:得分|考了|得了|成绩|分数|考取|拿到|获得)(?:为|是)?\s*[:=]?\s*"
    r"(?P<marked>\d+(?:\.\d+)?)(?![\d.]|\s*(?:次|道|个|分钟))"
    r"|(?<![\d.])(?P<points>\d+(?:\.\d+)?)\s*分(?!钟|之|析|配|组))"
)
_ATTEMPTS = re.compile(
    r"(?:测验|考试|作答|答题|提交|参加|完成了?)\s*(?:共|已|了)?\s*(\d+)\s*次"
    r"(?:测验|作答|考试|提交|答题)?"
)


def _check_score(
    prose: str, match: re.Match, scores: tuple[int, int] | None, overview: bool
) -> None:
    if scores is None:
        raise ValueError("成绩须对应唯一的测验证据")
    prefix = re.split(r"[，,。;；！？]", prose[: match.start()])[-1]
    position = re.findall("首次|第一次|最近|最新|上次|最后", prefix)
    if position and position[-1] in {"首次", "第一次"}:
        if overview:
            raise ValueError("首次分数须在引用该测验的条目中陈述")
        allowed = (scores[0],)
    elif overview or position:
        allowed = (scores[1],)
    else:
        allowed = scores
    if float(match["marked"] or match["points"]) not in allowed:
        raise ValueError("分数与测验记录不一致")


def _validate_observed_scores(report: ReportNarrative, context: ReportContext) -> None:
    def check(
        prose: str, refs: list[str] | None = None, *, proposal: bool = False
    ) -> None:
        prose = unicodedata.normalize("NFKC", prose)
        overview = refs is None
        # The catalog is ordered by latest submission. An insight must bind
        # numerical claims to one cited quiz, never a union of other scores.
        ids = (
            list(context.quiz_scores)[:1]
            if overview
            else list(dict.fromkeys(r for r in refs if r in context.quiz_scores))
        )
        key = ids[0] if len(ids) == 1 else None
        scores = context.quiz_scores.get(key) if key else None
        count = (
            context.stats.attempts
            if overview
            else context.quiz_attempts.get(key)
            if key
            else None
        )
        for clause in re.split("[。！？;；\\n]", prose):
            if proposal and not re.search(
                "已|最近|上次|首次|曾经|考了|得了|过往|此前|历史|原来|本次", clause
            ):
                continue
            for match in _SCORE.finditer(clause):
                _check_score(clause, match, scores, overview)
            for match in _ATTEMPTS.finditer(clause):
                if int(match[1]) != count:
                    raise ValueError("作答次数与测验记录不一致")
            if context.stats.attempts == 0 and re.search(
                r"(?:已|曾|成功)通过(?:了)?(?:章节)?测验", clause
            ):
                raise ValueError("没有可供引用的测验成绩")

    check(report.overview)
    for item in [*report.strengths, *report.improvements]:
        check(item.title + "。" + item.body, item.evidence_ids)
    for action in report.actions:
        check(
            "。".join([action.title, action.body, action.check]),
            action.evidence_ids,
            proposal=True,
        )


def _validate_reference(ref: str, context: ReportContext, selected: set[str]) -> None:
    evidence = context.evidence.get(ref)
    if evidence is None:
        raise ValueError(f"不存在的证据 ID：{ref}；只能逐字使用目录 id 的值")
    if ref in context.unavailable:
        raise ValueError("报告引用了不可用的教材")
    if evidence.kind == "textbook" and ref not in selected:
        raise ValueError("报告引用了未读取的教材")


def _validate_numbers(report: ReportNarrative, facts: str) -> None:
    """Reject new numeric literals; relationships still require cited evidence."""
    pattern = r"\d+(?:\.\d+)?"
    allowed = set(re.findall(pattern, facts))
    prose = [report.overview]
    for item in [*report.strengths, *report.improvements]:
        prose.extend([item.title, item.body])
    unsupported = set(re.findall(pattern, " ".join(prose))) - allowed
    if unsupported:
        raise ValueError(f"事实分析出现无来源数值：{sorted(unsupported)}")


def generate_report_from_narrative(
    context: ReportContext, narrative: ReportNarrative
) -> GrowthReport:
    """Attach stats/coverage and only the evidence the prose actually cites."""
    used = {
        ref
        for item in [*narrative.strengths, *narrative.improvements, *narrative.actions]
        for ref in item.evidence_ids
    }
    return GrowthReport(
        **narrative.model_dump(),
        generated_at=context.generated_at,
        stats=context.stats,
        coverage=context.coverage,
        evidence=[item for key, item in context.evidence.items() if key in used],
    )
