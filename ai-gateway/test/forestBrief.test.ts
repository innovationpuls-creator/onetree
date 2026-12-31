import { describe, expect, it } from "vitest";
import { buildForestBrief, type ForestAiBody } from "../src/ai/forestAi.js";
import type { ForestMaterial } from "../src/backendClient.js";

const body: ForestAiBody = {
	course_node_id: "course", chapter_id: "1", quiz_id: "quiz", message: "解释",
	active_question_context: {}, image_attachment: null,
};

const code = `    ${"x".repeat(7986)}\n    pass\n`;
const written = `${"🌳".repeat(3998)}最后结论`;
const feedback = "逐条评语".repeat(700);
const material: ForestMaterial = {
	chapter_title: "章节", sections: [], submitted: true,
	questions: [
		{ question_id: "q1", type: "single_choice", points: 30, prompt: "选择", options: [{ option_id: "A", text: "是" }, { option_id: "B", text: "否" }], correct_option_id: "A" },
		{ question_id: "q2", type: "code", points: 40, prompt: "写代码", starter_code: "示例".repeat(1100) },
		{ question_id: "q3", type: "short_answer", points: 30, prompt: "说明结论" },
	],
	attempt: {
		attempt_id: "a", score: 90, passed: true, answers: { q1: "A", q2: code, q3: written }, created_at: "2026-01-01",
		grading_result: {
			summary: `本次测验得分 90/100。${feedback}${feedback}`,
			question_results: [
				{ question_id: "q1", score: 30, max_score: 30, feedback: "回答正确。" },
				{ question_id: "q2", score: 36, max_score: 40, feedback: `代码评语${feedback}` },
				{ question_id: "q3", score: 24, max_score: 30, feedback: `简答评语${feedback}` },
			],
		},
	},
};

describe("Forest tutor brief", () => {
	it.each(["q1", "q2", "q3", null])("keeps both full answers and every grade under pressure with focus %s", (question_id) => {
		expect(code.length).toBe(8000);
		expect(written.length).toBe(8000);
		const brief = buildForestBrief(material, { ...body, active_question_context: { question_id } });
		expect(brief.text.length).toBeLessThanOrEqual(24000);
		expect(brief.text.includes(code)).toBe(true);
		expect(brief.text.includes(written)).toBe(true);
		for (const part of ["总分 90/100", "正确选项：A", "30/30", "36/40", "24/30", "回答正确", "代码评语", "简答评语", "节选"]) {
			expect(brief.text.includes(part), part).toBe(true);
		}
	});

	it("keeps the draft answer, including indentation, even with huge supporting material", () => {
		const brief = buildForestBrief({ chapter_title: "章节", sections: [], submitted: false }, {
			...body,
			active_question_context: {
				question: { type: "code", prompt: "🌳".repeat(10001), starter_code: "🌱".repeat(10000), correct_option_id: "答案键" },
				answer: code,
				grading_result: { summary: "客户端伪造的评语" },
			},
		});
		expect(brief.text.length).toBeLessThanOrEqual(24000);
		expect(brief.text.includes(code)).toBe(true);
		expect(brief.text).not.toMatch(/[\uD800-\uDFFF]/u);
		expect([brief.text, ...brief.details ?? []].join("")).not.toMatch(/答案键|客户端伪造/);
	});

	it("keeps every image paired with its original question after focus sorting and excerpting", () => {
		const image = (id: string) => `data:image/png;base64,${id}`;
		const brief = buildForestBrief({
			...material,
			questions: [material.questions![0]!, ...["q2", "q3"].map((question_id) => ({
				type: "image_upload", question_id, prompt: "看图".repeat(7500), image_prompt: "上传截图",
			}))],
			attempt: {
				...material.attempt!,
				answers: { q1: "A", q2: { data_url: image("2222") }, q3: { data_url: image("3333"), description: "图".repeat(20000) } },
			},
		}, { ...body, image_attachment: image("1111"), active_question_context: { question_id: "q3" } });
		expect(brief.images).toEqual([image("1111"), image("3333"), image("2222")]);
		expect(brief.text.length).toBeLessThanOrEqual(24000);
		expect(brief.text).toContain("附图 1（学生本次提问附带的图片）");
		expect(brief.text).toContain("附图 2（第 3 题学生作答）");
		expect(brief.text).toContain("附图 3（第 2 题学生作答）");
		expect(JSON.stringify(brief.details)).not.toContain("base64");
		expect(brief.text).not.toContain("base64");
	});

	it("prioritizes the focused question and retains an 8000-character answer", () => {
		const answer = "答".repeat(8000);
		const brief = buildForestBrief({
			chapter_title: "章节", sections: [], submitted: true,
			questions: [
				{ question_id: "q1", type: "short_answer", prompt: "其他题" },
				{ question_id: "q2", type: "short_answer", prompt: "焦点题" },
			],
			attempt: { attempt_id: "a", score: 80, passed: true, answers: { q1: "旧".repeat(8000), q2: answer }, grading_result: {}, created_at: "2026-01-01" },
		}, { course_node_id: "course", chapter_id: "1", quiz_id: "quiz", message: "解释", active_question_context: { question_id: "q2" }, image_attachment: null });
		expect(brief.text.indexOf("焦点题")).toBeLessThan(brief.text.indexOf("其他题"));
		expect(brief.text).toContain(answer);
	});
});
