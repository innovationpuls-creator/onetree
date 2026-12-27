import { describe, expect, it } from "vitest";
import { buildForestBrief } from "../src/ai/forestAi.js";

describe("Forest tutor brief", () => {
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
