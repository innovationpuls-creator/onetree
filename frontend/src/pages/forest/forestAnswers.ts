import type {
	ForestAiContext,
	ForestAttempt,
	ForestQuiz,
	ForestQuizQuestion,
} from "../../types/forest";
export interface ForestMessage {
	id: string;
	role: "user" | "assistant";
	content: string;
	imageAttachment?: string | null;
}

export type ForestPageStatus = "idle" | "loading" | "ready" | "error";
export type ForestAiStatus = "idle" | "streaming" | "error";

export interface ForestAnswerDraft {
	question_id: string;
	value: unknown;
}

export function getAnswerValue(
	answers: ForestAnswerDraft[],
	questionId: string,
): unknown {
	return (
		answers.find((answer) => answer.question_id === questionId)?.value ?? ""
	);
}

export function exceedsWrittenAnswerLimit(
	question: ForestQuizQuestion,
	answer: unknown,
	limit: number,
): boolean {
	return (
		(question.type === "code" || question.type === "short_answer") &&
		typeof answer === "string" &&
		answer.length > limit
	);
}

/** 接近上限（90% 起）才给计数：短答案下的“4 / 8000 字符”容易被当成字数要求。 */
export function writtenAnswerLengthHint(
	value: string,
	limit: number,
): string | undefined {
	return value.length >= limit * 0.9
		? `${value.length} / ${limit} 字符`
		: undefined;
}

export function toAnswerRecord(
	answers: ForestAnswerDraft[],
): Record<string, unknown> {
	return answers.reduce<Record<string, unknown>>((record, answer) => {
		if (typeof answer.value === "string" && answer.value.trim() === "")
			return record;
		record[answer.question_id] = answer.value;
		return record;
	}, {});
}

export function getResultText(attempt: ForestAttempt | null): string {
	if (!attempt) return "提交后，AI 助教会结合判题结果继续讲解。";
	const summary = attempt.grading_result.summary;
	if (typeof summary === "string" && summary.trim()) return summary;
	return attempt.passed ? "本次测验已通过。" : "本次测验还需要继续打磨。";
}

/** 复盘时作答面底部的一行结论；长篇批改放到“查看完整批改”里，按 Markdown 渲染。 */
export function getResultHeadline(attempt: ForestAttempt | null): string {
	if (!attempt) return getResultText(null);
	return `本次 ${attempt.score} 分 · ${attempt.passed ? "已通过" : "未通过"}`;
}

/** 题眉里的题型名。 */
export const QUESTION_TYPE_LABELS: Record<ForestQuizQuestion["type"], string> =
	{
		single_choice: "单选",
		code: "代码",
		image_upload: "图片",
		short_answer: "简答",
	};

/** 题干末尾的“评分要点”是给批改用的，不应展示给作答的学生。 */
export function stripRubric(prompt: string): string {
	const match = prompt.match(
		/\n?\s*[（(【[]?\s*(评分要点|评分标准|评分细则)\s*[:：）)】\]]/,
	);
	return (
		match?.index === undefined ? prompt : prompt.slice(0, match.index)
	).trim();
}

export function getUploadedFileName(answer: unknown): string {
	if (answer === null || typeof answer !== "object" || !("file_name" in answer))
		return "";
	const fileName = answer.file_name;
	return typeof fileName === "string" ? fileName : "";
}

export function answersMatchAttempt(
	answers: Record<string, unknown>,
	attempt: ForestAttempt,
): boolean {
	const normalize = (value: unknown): unknown => {
		if (Array.isArray(value)) return value.map(normalize);
		if (value && typeof value === "object")
			return Object.fromEntries(
				Object.entries(value)
					.sort(([a], [b]) => a.localeCompare(b))
					.map(([key, entry]) => [key, normalize(entry)]),
			);
		return value;
	};
	return (
		JSON.stringify(normalize(answers)) ===
		JSON.stringify(normalize(attempt.answers))
	);
}

export function buildAiContext(
	courseNodeId: string,
	chapterId: string,
	quiz: ForestQuiz | null,
	question: ForestQuizQuestion | null,
	answer: unknown,
	attempt: ForestAttempt | null,
): ForestAiContext {
	return {
		course_node_id: courseNodeId,
		chapter_id: chapterId,
		quiz_id: quiz?.quiz_id ?? null,
		...(attempt ? { attempt_id: attempt.attempt_id } : {}),
		question_id: question?.question_id ?? null,
		question,
		answer,
		// The whole attempt result (score, every question_results entry, summary):
		// a single question's slice would hide the total and the other deductions.
		// The gateway re-reads the attempt server-side whenever quiz_id is known.
		grading_result: attempt?.grading_result ?? null,
	};
}

export function initAnswers(
	questions: ForestQuizQuestion[],
): ForestAnswerDraft[] {
	return questions
		.filter((q) => q.type === "code" && q.starter_code)
		.map((q) => ({ question_id: q.question_id, value: q.starter_code }));
}
