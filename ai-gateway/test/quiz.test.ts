import { beforeEach, expect, it, vi } from "vitest";
import { gradeQuiz, validateQuiz } from "../src/ai/quiz.js";
import { runAgent } from "../src/chat/agentRunner.js";
import type { AgentStreamHandle, ModelRuntime } from "../src/models/runtime.js";

vi.mock("../src/chat/agentRunner.js", async (importOriginal) => ({
	...(await importOriginal<typeof import("../src/chat/agentRunner.js")>()),
	runAgent: vi.fn(),
}));

const choice = {
	type: "single_choice",
	prompt: "选择正确的概念",
	options: [{ option_id: "A", text: "甲" }, { option_id: "B", text: "乙" }],
	correct_option_id: "A",
	points: 30,
};
const short = { type: "short_answer", prompt: "说明论据", points: 35 };
const quiz = [choice, short, short];
const agentStream = vi.fn<ModelRuntime["agentStream"]>();
const runtime = { agentStream } as unknown as ModelRuntime;

beforeEach(() => {
	vi.clearAllMocks();
	agentStream.mockResolvedValue({ model: { input: ["text"] } } as AgentStreamHandle);
});

it("accepts repeated short answers and rejects an unknown type or missing starter code", () => {
	expect(validateQuiz(quiz, []).ok).toBe(true);
	expect(validateQuiz([choice, short, { ...short, type: "essay" }], []).ok).toBe(false);
	expect(validateQuiz([choice, short, { ...short, type: "code" }], []).ok).toBe(false);
});

it("grades only the non-empty short answer using the text model", async () => {
	const verdict = validateQuiz(quiz, []);
	if (!verdict.ok) throw new Error(verdict.issues.join("，"));
	vi.mocked(runAgent).mockImplementation(async ({ tools }) => {
		await tools[0]!.execute("grade", { score: "25", feedback: "补充证据。" });
		return { text: "" };
	});
	const result = await gradeQuiz(runtime, {
		user_uid: "student",
		questions: verdict.questions,
		answers: { q1: "A", q2: "先列证据。\n再说明推论。", q3: "  " },
	});
	expect(result.question_results.map(({ score }) => score)).toEqual([30, 25, 0]);
	expect(agentStream).toHaveBeenCalledTimes(1);
	expect(agentStream).toHaveBeenCalledWith("student", "course_resources");
	expect(runAgent).toHaveBeenCalledTimes(1);
	expect(runAgent).toHaveBeenCalledWith(expect.objectContaining({
		systemPrompt: expect.stringContaining("先列证据。\n再说明推论。"),
		imageDataUrl: undefined,
	}));
});

it.each(["code", "short_answer"])("passes the full %s answer to the model", async (type) => {
	const verdict = validateQuiz([
		choice,
		{ ...short, type, starter_code: "def solve():\n    pass", source_section_id: "1.1" },
		short,
	], [], undefined, new Set(["1.1"]));
	if (!verdict.ok) throw new Error(verdict.issues.join("，"));
	vi.mocked(runAgent).mockImplementation(async ({ tools }) => {
		await tools[0]!.execute("grade", { score: "35", feedback: "正确。" });
		return { text: "" };
	});
	const answer = `    ${"😀".repeat(4000)}\n结论：成立。\n`;
	const result = await gradeQuiz(runtime, {
		user_uid: "student",
		questions: verdict.questions,
		answers: { q1: "A", q2: answer },
	});
	expect(result.question_results[1]?.score).toBe(35);
	expect(runAgent).toHaveBeenCalledWith(expect.objectContaining({
		systemPrompt: expect.stringContaining(
			`${type === "code" ? "学生代码" : "学生答案"}：\n${answer}`,
		),
	}));
});

it.each(["30.5", "30abc", "30e1", " 30.0", 30.5, true, "", "-5"])(
	"rejects invalid question points value %j",
	(badPoints) => {
		const other = { ...short, points: 50 };
		expect(validateQuiz([{ ...choice, points: badPoints }, other, other], []).ok).toBe(false);
		expect(validateQuiz([{ ...choice, points: badPoints }, short, short], []).ok).toBe(false);
	},
);

it("accepts valid integer string and number question points", () => {
	const verdict = validateQuiz([{ ...choice, points: "30" }, { ...short, points: 35 }, { ...short, points: "35" }], []);
	expect(verdict.ok).toBe(true);
	if (!verdict.ok) throw new Error(verdict.issues.join("，"));
	expect(verdict.questions.map((q) => q.points)).toEqual([30, 35, 35]);
});

it.each(["15.9", "15/20", "15分", "1e1", 15.5, "-1", "36", true, ""])(
	"rejects invalid grading score value %j",
	async (badScore) => {
		const verdict = validateQuiz(quiz, []);
		if (!verdict.ok) throw new Error(verdict.issues.join("，"));
		let rejected: boolean | undefined;
		vi.mocked(runAgent).mockImplementation(async ({ tools }) => {
			const res = await tools[0]!.execute("grade-bad", { score: badScore, feedback: "test" });
			rejected = res.isError;
			await tools[0]!.execute("grade-ok", { score: "20", feedback: "ok" });
			return { text: "" };
		});
		const result = await gradeQuiz(runtime, {
			user_uid: "student",
			questions: verdict.questions,
			answers: { q1: "A", q2: "作答内容", q3: "" },
		});
		expect(rejected).toBe(true);
		expect(result.question_results[1]?.score).toBe(20);
	},
);

it.each(["0", "35"])("accepts boundary integer grading score %j", async (validScore) => {
	const verdict = validateQuiz(quiz, []);
	if (!verdict.ok) throw new Error(verdict.issues.join("，"));
	vi.mocked(runAgent).mockImplementation(async ({ tools }) => {
		const res = await tools[0]!.execute("grade", { score: validScore, feedback: "ok" });
		expect(res.isError).toBeUndefined();
		return { text: "" };
	});
	const result = await gradeQuiz(runtime, {
		user_uid: "student",
		questions: verdict.questions,
		answers: { q1: "A", q2: "作答内容", q3: "" },
	});
	expect(result.question_results[1]?.score).toBe(Number(validScore));
});


it("preserves opaque option IDs and rejects knowledge points absent from the list", () => {
 const question = { ...choice, options: [{ option_id: "a:1", text: "甲" }, { option_id: "b:2", text: "乙" }], correct_option_id: "a:1" };
 const result = validateQuiz([question, short, short], []);
 expect(result.ok && result.questions[0]?.correct_option_id).toBe("a:1");
 expect(validateQuiz([question, { ...short, knowledge_point_ids: ["unknown"] }, short], []).ok).toBe(false);
});


it("grades opaque option IDs with exact case", async () => {
 const verdict = validateQuiz([{ ...choice, options: [{ option_id: "a:1", text: "甲" }, { option_id: "A:1", text: "乙" }], correct_option_id: "a:1" }, short, short], []);
 if (!verdict.ok) throw new Error(verdict.issues.join(";"));
 for (const [answer, score] of [["a:1", 30], ["A:1", 0], [" a:1 ", 0]] as const) {
  const result = await gradeQuiz(runtime, { user_uid: "student", questions: verdict.questions, answers: { q1: answer } });
  expect(result.question_results[0]?.score).toBe(score);
 }
});


it("rejects a source ID when no source section exists", () => {
 expect(validateQuiz([{ ...choice, source_section_id: "invented" }, short, short], [], []).ok).toBe(false);
});
