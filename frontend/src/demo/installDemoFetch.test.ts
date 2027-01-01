import { afterEach, expect, it } from "vitest";
import { DEMO_COURSE_ID, DEMO_QUIZ } from "./demoData";
import { installDemoFetch } from "./installDemoFetch";

const nativeFetch = window.fetch;
afterEach(() => {
	window.fetch = nativeFetch;
	sessionStorage.clear();
});
it("isolates chapter quizzes, restores the matching submission and streams the tutor protocol", async () => {
	installDemoFetch();
	const getQuiz = (id: string) =>
		fetch(`/api/forest/courses/${DEMO_COURSE_ID}/quiz?chapter_id=${id}`).then(
			(r) => r.json(),
		);
	const first = await getQuiz("1");
	const second = await getQuiz("2");
	expect(first.quiz.quiz_id).toBe(DEMO_QUIZ.quiz_id);
	expect(second.quiz.quiz_id).not.toBe(first.quiz.quiz_id);
	expect(second.chapter.section_id).toBe("2");
	expect(second.progress.chapter_id).toBe("2");
	const submit = await fetch(
		`/api/forest/quizzes/${first.quiz.quiz_id}/attempts/stream`,
		{
			method: "POST",
			body: JSON.stringify({ client_submission_id: "s1", answers: {} }),
		},
	);
	const frames = await submit.text();
	expect(frames).toContain("event: done");
	expect((await getQuiz("2")).progress.state).toBe("available");
	const restored = await fetch(
		`/api/forest/quizzes/${first.quiz.quiz_id}/submissions/s1`,
	);
	const snapshot = await restored.json();
	const replay = await fetch(
		`/api/forest/quizzes/${first.quiz.quiz_id}/attempts/stream`,
		{
			method: "POST",
			body: JSON.stringify({ client_submission_id: "s1", answers: {} }),
		},
	);
	expect(await replay.text()).toContain(JSON.stringify(snapshot));
	expect(snapshot).toMatchObject({
		attempt: { quiz_id: first.quiz.quiz_id },
		weaknesses: [],
		canopy_overview: {},
	});
	expect(
		(await fetch(`/api/forest/quizzes/${second.quiz.quiz_id}/submissions/s1`))
			.status,
	).toBe(404);
	const ai = await fetch("/api/forest/ai/stream", {
		method: "POST",
		body: "{}",
	});
	const text = await ai.text();
	expect(text).toContain("event: forest_ai_text_chunk");
	expect(text).toContain('"chunk":');
	expect(text).toContain("event: forest_ai_completed");
	const controller = new AbortController();
	const stream = await fetch("/api/forest/ai/stream", {
		method: "POST",
		signal: controller.signal,
	});
	controller.abort();
	await expect(stream.text()).rejects.toMatchObject({ name: "AbortError" });
});
