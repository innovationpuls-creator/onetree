from __future__ import annotations

import pytest

from app.orchestration.agents.quiz import (
    normalize_grading_result,
    normalize_quiz_questions,
    validate_generated_quiz,
)


def test_normalize_quiz_questions_rejects_unknown_type() -> None:
    with pytest.raises(ValueError, match="题目类型不支持"):
        normalize_quiz_questions(
            [{"question_id": "q1", "type": "essay", "prompt": "解释"}]
        )


def test_normalize_grading_result_sets_passed_from_score() -> None:
    result = normalize_grading_result(
        {
            "score": 71,
            "question_results": [
                {"question_id": "q1", "correct": True, "feedback": "正确"}
            ],
            "summary": "已经掌握",
        }
    )

    assert result["score"] == 71
    assert result["passed"] is True


def test_normalize_quiz_questions_with_various_options() -> None:
    # Test case 1: options are strings with letter prefixes
    questions = normalize_quiz_questions(
        [
            {
                "question_id": "q1",
                "type": "single_choice",
                "prompt": "以下哪个是正确的？",
                "options": [
                    "A. 选项A内容",
                    "B: 选项B内容",
                    "C、选项C内容",
                    "D 选项D内容",
                ],
                "correct_option_id": "A. 选项A内容",
                "points": 10,
            }
        ]
    )

    assert questions[0]["correct_option_id"] == "A"
    assert questions[0]["options"] == [
        {"option_id": "A", "text": "选项A内容"},
        {"option_id": "B", "text": "选项B内容"},
        {"option_id": "C", "text": "选项C内容"},
        {"option_id": "D", "text": "选项D内容"},
    ]

    # Test case 2: options are plain strings without prefixes
    questions2 = normalize_quiz_questions(
        [
            {
                "question_id": "q1",
                "type": "single_choice",
                "prompt": "以下哪个是正确的？",
                "options": [
                    "选项一",
                    "选项二",
                ],
                "correct_option_id": "a",
                "points": 10,
            }
        ]
    )
    assert questions2[0]["correct_option_id"] == "A"
    assert questions2[0]["options"] == [
        {"option_id": "A", "text": "选项一"},
        {"option_id": "B", "text": "选项二"},
    ]

    # Test case 3: options are dictionaries
    questions3 = normalize_quiz_questions(
        [
            {
                "question_id": "q1",
                "type": "single_choice",
                "prompt": "以下哪个是正确的？",
                "options": [
                    {"text": "选项A"},
                    {"label": "选项B"},
                    {"option_id": "C", "option_text": "选项C"},
                ],
                "correct_option_id": "b",
                "points": 10,
            }
        ]
    )
    assert questions3[0]["correct_option_id"] == "B"
    assert questions3[0]["options"] == [
        {"option_id": "A", "text": "选项A"},
        {"option_id": "B", "text": "选项B"},
        {"option_id": "C", "text": "选项C"},
    ]


@pytest.mark.parametrize(
    "bad_points", [True, False, 30.5, 30.0, "30", "30.5", -5, None]
)
def test_normalize_quiz_questions_rejects_non_integer_or_negative_points(
    bad_points: object,
) -> None:
    with pytest.raises(ValueError, match="分值"):
        normalize_quiz_questions(
            [
                {
                    "question_id": "q1",
                    "type": "short_answer",
                    "prompt": "解释",
                    "points": bad_points,
                }
            ]
        )


def test_validate_generated_quiz_enforces_points_sum_and_unique_ids() -> None:
    base = [
        {
            "question_id": "q1",
            "type": "single_choice",
            "prompt": "题1",
            "options": [
                {"option_id": "A", "text": "甲"},
                {"option_id": "B", "text": "乙"},
            ],
            "correct_option_id": "A",
            "points": 30,
        },
        {
            "question_id": "q2",
            "type": "short_answer",
            "prompt": "题2",
            "points": 35,
        },
        {
            "question_id": "q3",
            "type": "short_answer",
            "prompt": "题3",
            "points": 35,
        },
    ]
    assert len(validate_generated_quiz(base)) == 3

    with pytest.raises(ValueError, match="100"):
        validate_generated_quiz([{**base[0], "points": 20}, base[1], base[2]])

    with pytest.raises(ValueError, match="100"):
        validate_generated_quiz(
            [
                {**base[0], "points": 0},
                {**base[1], "points": 50},
                {**base[2], "points": 50},
            ]
        )

    with pytest.raises(ValueError, match="重复"):
        validate_generated_quiz([base[0], base[1], {**base[2], "question_id": "q2"}])


@pytest.mark.parametrize(
    "bad_score", [True, False, -1, 101, 70.5, 70.0, "70", "70.5", None]
)
def test_normalize_grading_result_rejects_invalid_scores_without_clamping(
    bad_score: object,
) -> None:
    with pytest.raises(ValueError, match="判题分数"):
        normalize_grading_result({"score": bad_score})


@pytest.mark.parametrize("score", [0, 100])
def test_normalize_grading_result_accepts_boundary_scores(score: int) -> None:
    result = normalize_grading_result({"score": score})
    assert result["score"] == score
    assert result["passed"] is (score > 70)


def test_normalize_grading_result_validates_items_against_questions() -> None:
    questions = [
        {"question_id": "q1", "points": 30},
        {"question_id": "q2", "points": 70},
    ]
    valid = normalize_grading_result(
        {
            "score": 80,
            "question_results": [
                {"question_id": "q1", "score": 30, "max_score": 30},
                {"question_id": "q2", "score": 50, "max_score": 70},
            ],
        },
        questions=questions,
    )
    assert valid["score"] == 80

    # Boolean / decimal / out-of-bounds item score
    for bad in (True, False, 30.5, -1, 31):
        with pytest.raises(ValueError):
            normalize_grading_result(
                {
                    "score": 50,
                    "question_results": [
                        {"question_id": "q1", "score": bad, "max_score": 30},
                        {"question_id": "q2", "score": 50, "max_score": 70},
                    ],
                },
                questions=questions,
            )

    # Sum mismatch
    with pytest.raises(ValueError, match="一致"):
        normalize_grading_result(
            {
                "score": 79,
                "question_results": [
                    {"question_id": "q1", "score": 30, "max_score": 30},
                    {"question_id": "q2", "score": 50, "max_score": 70},
                ],
            },
            questions=questions,
        )

    # Unknown / missing / duplicate question ID and mismatched max_score
    with pytest.raises(ValueError):
        normalize_grading_result(
            {
                "score": 30,
                "question_results": [
                    {"question_id": "q1", "score": 30, "max_score": 30},
                    {"question_id": "q9", "score": 0, "max_score": 70},
                ],
            },
            questions=questions,
        )
    with pytest.raises(ValueError):
        normalize_grading_result(
            {
                "score": 30,
                "question_results": [
                    {"question_id": "q1", "score": 30, "max_score": 30},
                ],
            },
            questions=questions,
        )
    with pytest.raises(ValueError):
        normalize_grading_result(
            {
                "score": 80,
                "question_results": [
                    {"question_id": "q1", "score": 30, "max_score": 40},
                    {"question_id": "q2", "score": 50, "max_score": 70},
                ],
            },
            questions=questions,
        )
    with pytest.raises(ValueError):
        normalize_grading_result(
            {
                "score": 80,
                "question_results": [
                    {"question_id": "q1", "score": 30, "max_score": 30},
                    {"question_id": "q1", "score": 50, "max_score": 30},
                ],
            },
            questions=questions,
        )


@pytest.mark.parametrize(
    "item",
    [
        {"question_id": "q1", "score": True, "max_score": 30},
        {"question_id": "q1", "score": 12.5, "max_score": 30},
        {"question_id": "q1", "score": -1, "max_score": 30},
        {"question_id": "q1", "score": 31, "max_score": 30},
        {"question_id": "q1", "score": 10, "max_score": False},
        {"question_id": "q1", "score": 10, "max_score": 101},
    ],
)
def test_normalize_grading_result_validates_unanchored_items(item: dict) -> None:
    with pytest.raises(ValueError):
        normalize_grading_result({"score": 10, "question_results": [item]})


def test_generated_choice_preserves_opaque_ids_and_validates_sources():
    questions = [
        {
            "type": "single_choice",
            "points": 30,
            "prompt": "选一项",
            "source_section_id": "s",
            "options": [
                {"option_id": "Ab-1", "text": "甲"},
                {"option_id": "Ab-2", "text": "乙"},
            ],
            "correct_option_id": "Ab-1",
        },
        *[
            {
                "type": "short_answer",
                "points": 35,
                "prompt": "说明",
                "source_section_id": "s",
            }
            for _ in range(2)
        ],
    ]
    assert (
        validate_generated_quiz(questions, allowed_sections={"s"})[0][
            "correct_option_id"
        ]
        == "Ab-1"
    )
    for change in (
        {"options": []},
        {"correct_option_id": "AB-1"},
        {"source_section_id": "other"},
        {"knowledge_point_ids": ["unknown"]},
    ):
        with pytest.raises(ValueError):
            validate_generated_quiz(
                [{**questions[0], **change}, *questions[1:]],
                allowed_sections={"s"},
                knowledge_points=set(),
            )
