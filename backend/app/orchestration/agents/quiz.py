from __future__ import annotations

from typing import Any, TypeGuard

from app.core.quiz_policy import PASSING_SCORE, is_passing_score

__all__ = ["PASSING_SCORE", "normalize_grading_result", "normalize_quiz_questions"]
SUPPORTED_QUESTION_TYPES = {"single_choice", "code", "image_upload", "short_answer"}


def _clean_text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _is_strict_int(value: object) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def _option_id(value: object) -> str:
    return value if isinstance(value, str) and value.strip() else ""


def _normalize_options(options_raw: object) -> list[dict[str, str]]:  # noqa: C901
    if not isinstance(options_raw, list):
        return []
    normalized_opts = []
    for idx, opt in enumerate(options_raw):
        if isinstance(opt, dict):
            option_id = _option_id(opt.get("option_id"))
            text = _clean_text(opt.get("text"))
            if not option_id:
                option_id = chr(65 + idx)
            if not text:
                text = (
                    _clean_text(opt.get("option_text"))
                    or _clean_text(opt.get("label"))
                    or ""
                )
            normalized_opts.append({"option_id": option_id, "text": text})
        elif isinstance(opt, str):
            opt_str = opt.strip()
            option_id = ""
            text = opt_str
            if (
                len(opt_str) > 2
                and opt_str[0].isalpha()
                and opt_str[1] in (".", ":", "、", " ")
            ):
                option_id = opt_str[0].upper()
                text = opt_str[2:].strip()
            elif (
                len(opt_str) > 1
                and opt_str[0].isalpha()
                and opt_str[0].isupper()
                and idx < 26
            ):
                expected_letter = chr(65 + idx)
                if opt_str.startswith(expected_letter):
                    option_id = expected_letter
                    text = opt_str[len(expected_letter) :].strip()
                    if text.startswith((".", ":", "、", " ")):
                        text = text[1:].strip()

            if not option_id:
                option_id = chr(65 + idx)
            normalized_opts.append({"option_id": option_id, "text": text})
    return normalized_opts


def _correct_id(item: dict, options: list[dict[str, str]]) -> str:
    answer = _option_id(item.get("correct_option_id"))
    raw = item.get("options")
    if options and isinstance(raw, list):
        explicit = {
            _option_id(opt.get("option_id"))
            for opt in raw
            if isinstance(opt, dict) and opt.get("option_id")
        }
        if answer in explicit or len(explicit) == len(options):
            return answer
    answer = answer.strip()
    if len(answer) > 2 and answer[1] in (".", ":", "、", " "):
        return answer[0].upper()
    return answer.upper()


def normalize_quiz_questions(value: object) -> list[dict[str, Any]]:
    if not isinstance(value, list) or not value:
        raise ValueError("题目不能为空")
    normalized: list[dict[str, Any]] = []
    for index, item in enumerate(value, start=1):
        if not isinstance(item, dict):
            raise ValueError("题目格式不正确")
        question_type = _clean_text(item.get("type"))
        if question_type not in SUPPORTED_QUESTION_TYPES:
            raise ValueError("题目类型不支持")
        question_id = _clean_text(item.get("question_id")) or f"q{index}"
        prompt = _clean_text(item.get("prompt"))
        if not prompt:
            raise ValueError("题干不能为空")
        points = item.get("points")
        if not _is_strict_int(points) or points < 0:
            raise ValueError("题目分值必须是非负整数")

        options = _normalize_options(item.get("options"))
        correct_option_id = _correct_id(item, options)

        kp_ids = item.get("knowledge_point_ids")
        if isinstance(kp_ids, list):
            knowledge_point_ids = [str(kp).strip() for kp in kp_ids if str(kp).strip()]
        else:
            knowledge_point_ids = []

        source_section_id = _clean_text(item.get("source_section_id"))
        normalized.append(
            {
                "question_id": question_id,
                "type": question_type,
                "prompt": prompt,
                "options": options,
                "correct_option_id": correct_option_id,
                "starter_code": _clean_text(item.get("starter_code")),
                "image_prompt": _clean_text(item.get("image_prompt")),
                "points": points,
                "knowledge_point_ids": knowledge_point_ids,
                **(
                    {"source_section_id": source_section_id}
                    if source_section_id
                    else {}
                ),
            }
        )
    return normalized


CODE_EVIDENCE_ERROR = "该小节没有编程内容依据，请把代码题改为 short_answer（文字作答）"


def validate_quiz_code_evidence(questions: list[dict], code_sections: set[str]) -> None:
    for question in questions:
        if (
            question.get("type") == "code"
            and question.get("source_section_id") not in code_sections
        ):
            raise ValueError(CODE_EVIDENCE_ERROR)


def validate_generated_quiz(
    value: object,
    *,
    code_sections: set[str] | None = None,
    allowed_sections: set[str] | None = None,
    knowledge_points: set[str] | None = None,
) -> list[dict[str, Any]]:
    questions = normalize_quiz_questions(value)
    if len(questions) != 3 or sum(q["type"] == "single_choice" for q in questions) != 1:
        raise ValueError("测验必须包含 1 道单选和 2 道非单选题")
    if (
        any(q["points"] <= 0 for q in questions)
        or sum(q["points"] for q in questions) != 100
    ):
        raise ValueError("三题分值须为正整数且之和严格等于 100")
    if len({q["question_id"] for q in questions}) != len(questions):
        raise ValueError("题目 ID 不能重复")
    if any(q["type"] == "code" and not q["starter_code"] for q in questions):
        raise ValueError("代码题必须提供 starter_code")
    validate_quiz_code_evidence(questions, code_sections or set())
    _validate_question_fields(questions, allowed_sections, knowledge_points)
    return questions


def _validate_question_fields(
    questions: list[dict],
    allowed_sections: set[str] | None,
    knowledge_points: set[str] | None,
) -> None:
    for question in questions:
        if question["type"] == "single_choice":
            options = question["options"]
            ids = {option["option_id"] for option in options}
            if (
                len(ids) < 2
                or "" in ids
                or len(ids) != len(options)
                or question["correct_option_id"] not in ids
                or any(not option["text"] for option in options)
            ):
                raise ValueError("单选题的选项或正确答案无效")
        if question["type"] == "image_upload" and not question["image_prompt"]:
            raise ValueError("图片题缺少图片要求")
        if (
            allowed_sections is not None
            and (allowed_sections or question.get("source_section_id"))
            and question.get("source_section_id") not in allowed_sections
        ):
            raise ValueError("出题小节无效")
        if (
            knowledge_points is not None
            and not set(question["knowledge_point_ids"]) <= knowledge_points
        ):
            raise ValueError("知识点不属于本章")


def _expected_question_points(questions: list[dict[str, Any]]) -> dict[str, int]:
    expected: dict[str, int] = {}
    for question in questions:
        if not isinstance(question, dict):
            raise ValueError("题目格式不正确")
        qid = _clean_text(question.get("question_id"))
        points = question.get("points")
        if not qid or qid in expected:
            raise ValueError("题目 ID 无效或重复")
        if not _is_strict_int(points) or points < 0:
            raise ValueError("题目分值必须是非负整数")
        expected[qid] = points
    return expected


def _validate_against_questions(
    question_results: object, score: int, questions: list[dict[str, Any]]
) -> list[Any]:
    expected_points = _expected_question_points(questions)
    if not isinstance(question_results, list):
        raise ValueError("判题明细格式不正确")
    seen: set[str] = set()
    total = 0
    for item in question_results:
        if not isinstance(item, dict):
            raise ValueError("判题明细格式不正确")
        qid = _clean_text(item.get("question_id"))
        if qid not in expected_points or qid in seen:
            raise ValueError("判题明细题目 ID 不匹配")
        seen.add(qid)
        max_points = expected_points[qid]
        item_score = item.get("score")
        if not _is_strict_int(item_score) or not 0 <= item_score <= max_points:
            raise ValueError("单题判题分数无效")
        item_max = item.get("max_score")
        if item_max is not None and (
            not _is_strict_int(item_max) or item_max != max_points
        ):
            raise ValueError("单题满分与题目分值不一致")
        total += item_score
    if seen != set(expected_points):
        raise ValueError("判题明细缺少题目")
    if total != score:
        raise ValueError("总分与各题得分之和不一致")
    return question_results


def _validate_unanchored_results(question_results: object) -> list[Any]:
    if not isinstance(question_results, list):
        return []
    for item in question_results:
        if not isinstance(item, dict):
            continue
        item_score = item.get("score")
        item_max = item.get("max_score")
        if item_score is not None and (
            not _is_strict_int(item_score) or not 0 <= item_score <= 100
        ):
            raise ValueError("单题判题分数无效")
        if item_max is not None and (
            not _is_strict_int(item_max) or not 0 <= item_max <= 100
        ):
            raise ValueError("单题满分无效")
        if item_score is not None and item_max is not None and item_score > item_max:
            raise ValueError("单题判题分数超出满分")
    return question_results


def _validate_question_results(
    question_results: object,
    score: int,
    questions: list[dict[str, Any]] | None,
) -> list[Any]:
    if questions:
        return _validate_against_questions(question_results, score, questions)
    return _validate_unanchored_results(question_results)


def normalize_grading_result(
    value: object,
    *,
    questions: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError("判题结果格式不正确")
    score_value = value.get("score")
    if not _is_strict_int(score_value):
        raise ValueError("判题分数必须是整数")
    if score_value < 0 or score_value > 100:
        raise ValueError("判题分数必须在 0 到 100 之间")
    score = score_value
    question_results = _validate_question_results(
        value.get("question_results"), score, questions
    )
    summary = _clean_text(value.get("summary")) or (
        "已经通过。" if is_passing_score(score) else "建议复习后再试一次。"
    )
    return {
        "score": score,
        "passed": is_passing_score(score),
        "question_results": question_results,
        "summary": summary,
    }
