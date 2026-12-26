import { describe, expect, it } from "vitest";
import { SCENES } from "./modelConfig";

function sceneById(id: (typeof SCENES)[number]["id"]) {
	const scene = SCENES.find((item) => item.id === id);
	if (!scene) throw new Error(`Missing scene: ${id}`);
	return scene;
}

describe("SCENES metadata", () => {
	it("provides unique ids and non-empty labels and descriptions", () => {
		const ids = new Set(SCENES.map((scene) => scene.id));
		expect(ids.size).toBe(SCENES.length);
		for (const scene of SCENES) {
			expect(scene.label.trim().length).toBeGreaterThan(0);
			expect(scene.description.trim().length).toBeGreaterThan(0);
		}
	});

	it("matches actual ai-gateway slot routing for lesson and quiz tasks", () => {
		const pathOutline = sceneById("path_outline");
		expect(pathOutline.label).toBe("路径、大纲与小节内容");
		expect(pathOutline.description).toContain("小节图文");
		expect(pathOutline.description).toContain("动画");
		expect(pathOutline.needsVision).toBe(false);

		const courseResources = sceneById("course_resources");
		expect(courseResources.label).toBe("文字测验与纯文字答疑");
		expect(courseResources.description).toContain("出题");
		expect(courseResources.description).toContain("代码");
		expect(courseResources.description).toContain("简答");
		expect(courseResources.description).toContain("不带图");
		expect(courseResources.needsVision).toBe(false);

		const quizVision = sceneById("quiz_vision");
		expect(quizVision.label).toBe("图片题判分与带图答疑");
		expect(quizVision.description).toContain("上传了图片");
		expect(quizVision.description).toContain("包含图片");
		expect(quizVision.needsVision).toBe(true);
	});
});
