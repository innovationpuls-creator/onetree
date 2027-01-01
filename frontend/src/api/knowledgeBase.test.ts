import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiRequestError } from "./http";
import {
	adminKnowledgeBaseApi,
	fetchKnowledgeGapNotices,
	type KnowledgeGapNoticeRead,
} from "./knowledgeBase";

afterEach(() => {
	vi.unstubAllGlobals();
});

describe("fetchKnowledgeGapNotices", () => {
	it("normalizes a single notice object into an array", async () => {
		const notice: KnowledgeGapNoticeRead = {
			notice_id: "notice-1",
			gap_id: "gap-1",
			user_uid: "user-1",
			notice_type: "knowledge_gap_resolved",
			title: "主题已补齐",
			body: "知识库已发布覆盖该主题的教材。",
			action_label: "重新生成学习路径",
			action_payload: {
				action: "regenerate_learning_path_intake",
				learning_topic: "概率论",
				textbook_id: "textbook-1",
			},
			read_at: null,
			created_at: "2026-06-28T10:00:00Z",
		};

		vi.stubGlobal(
			"fetch",
			vi.fn().mockResolvedValue({
				ok: true,
				json: async () => notice,
			}),
		);

		const notices = await fetchKnowledgeGapNotices("token-1");

		expect(Array.isArray(notices)).toBe(true);
		expect(notices).toHaveLength(1);
		expect(notices[0]).toEqual(notice);
	});
});

describe("ingestion job polling", () => {
	it("passes the abort signal and rejects a late response", async () => {
		let respond!: (response: Response) => void;
		const fetchMock = vi.fn(
			(_url: string, _init: RequestInit) =>
				new Promise<Response>((resolve) => {
					respond = resolve;
				}),
		);
		vi.stubGlobal("fetch", fetchMock);
		const controller = new AbortController();
		const result = adminKnowledgeBaseApi.getIngestionJob(
			"token-1",
			"job-1",
			controller.signal,
		);
		expect(fetchMock.mock.calls[0][1].signal).toBe(controller.signal);
		controller.abort();
		respond(new Response("{}", { status: 200 }));
		await expect(result).rejects.toMatchObject({ name: "AbortError" });
	});
});

it("sends the viewed revision for textbook lifecycle operations", async () => {
	const fetchMock = vi.fn().mockImplementation(
		async () =>
			new Response("{}", {
				status: 200,
				headers: { "Content-Type": "application/json" },
			}),
	);
	vi.stubGlobal("fetch", fetchMock);
	await adminKnowledgeBaseApi.publishTextbook("token", "book", 3);
	await adminKnowledgeBaseApi.unpublishTextbook("token", "book", 4);
	await adminKnowledgeBaseApi.deleteTextbook("token", "book", 5);
	expect(fetchMock.mock.calls.map(([url]) => url)).toEqual([
		expect.stringContaining("/book/publish?expected_revision=3"),
		expect.stringContaining("/book/unpublish?expected_revision=4"),
		expect.stringContaining("/book?expected_revision=5"),
	]);
});

it("preserves lifecycle conflict status and message for the UI", async () => {
	vi.stubGlobal(
		"fetch",
		vi.fn(
			async () =>
				new Response(JSON.stringify({ detail: "教材版本已变化" }), {
					status: 409,
					headers: { "Content-Type": "application/json" },
				}),
		),
	);
	await expect(
		adminKnowledgeBaseApi.publishTextbook("token", "book", 0),
	).rejects.toMatchObject({ status: 409, message: "教材版本已变化" });
	await expect(
		adminKnowledgeBaseApi.deleteTextbook("token", "book", 0),
	).rejects.toBeInstanceOf(ApiRequestError);
});
