import {
	cleanup,
	fireEvent,
	render,
	screen,
	waitFor,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { KnowledgeSource } from "../../api/knowledgeBase";
import { KnowledgeSourceManager } from "./KnowledgeSourceManager";

const source: KnowledgeSource = {
	source_id: "source/one",
	name: "教材来源",
	base_url: "",
	status: "enabled",
	source_kind: "",
	download_requirement: "",
	ai_search_requirement: "",
	download_status: "verified",
	parse_status: "supported",
	license_review_status: "approved",
	human_review_status: "reviewed",
};
afterEach(() => {
	cleanup();
	vi.unstubAllGlobals();
});
it("creates and revises sources with their complete review state", async () => {
	const fetcher = vi.fn(
		async () => new Response(JSON.stringify(source), { status: 200 }),
	);
	vi.stubGlobal("fetch", fetcher);
	render(
		<KnowledgeSourceManager
			token="token"
			sources={[source]}
			onRefresh={async () => {}}
			onUploaded={async () => {}}
		/>,
	);
	fireEvent.change(screen.getByLabelText("来源编号"), {
		target: { value: "new" },
	});
	fireEvent.change(screen.getByLabelText("来源名称"), {
		target: { value: "新来源" },
	});
	fireEvent.click(screen.getByRole("button", { name: "保存来源" }));
	await waitFor(() => expect(fetcher).toHaveBeenCalledTimes(1));
	expect(fetcher.mock.calls[0][0]).toContain("/sources");
	fireEvent.change(screen.getByLabelText("选择来源"), {
		target: { value: source.source_id },
	});
	fireEvent.change(screen.getByLabelText("启用状态"), {
		target: { value: "disabled" },
	});
	fireEvent.click(screen.getByRole("button", { name: "保存来源" }));
	await waitFor(() => expect(fetcher).toHaveBeenCalledTimes(2));
	expect(fetcher.mock.calls[1][0]).toContain("/sources/source%2Fone");
	expect(JSON.parse(String(fetcher.mock.calls[1][1]?.body))).toMatchObject({
		source_id: "source/one",
		status: "disabled",
		human_review_status: "reviewed",
	});
});
it("uploads a file using multipart and retains it for retry after failure", async () => {
	const fetcher = vi
		.fn()
		.mockResolvedValueOnce(
			new Response(JSON.stringify({ detail: "上传失败" }), { status: 500 }),
		)
		.mockResolvedValueOnce(
			new Response(
				JSON.stringify({
					textbook: { textbook_id: "book" },
					job: { job_id: "job" },
				}),
				{ status: 200 },
			),
		);
	vi.stubGlobal("fetch", fetcher);
	const uploaded = vi.fn(async () => {});
	render(
		<KnowledgeSourceManager
			token="token"
			sources={[source]}
			onRefresh={async () => {}}
			onUploaded={uploaded}
		/>,
	);
	fireEvent.change(screen.getByLabelText("已准入来源"), {
		target: { value: source.source_id },
	});
	fireEvent.change(screen.getByLabelText("教材名称"), {
		target: { value: "教材" },
	});
	fireEvent.change(screen.getByLabelText("教材文件"), {
		target: { files: [new File(["x"], "book.pdf")] },
	});
	fireEvent.submit(
		screen.getByLabelText("教材文件").closest("form") as HTMLFormElement,
	);
	expect(await screen.findByText("上传失败")).toBeTruthy();
	fireEvent.submit(
		screen.getByLabelText("教材文件").closest("form") as HTMLFormElement,
	);
	await waitFor(() => expect(uploaded).toHaveBeenCalled());
	const init = fetcher.mock.calls[1][1] as RequestInit;
	expect(init.body).toBeInstanceOf(FormData);
	expect(new Headers(init.headers).has("Content-Type")).toBe(false);
});
