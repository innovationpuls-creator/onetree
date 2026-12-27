import { describe, expect, it, vi } from "vitest";
import { runAgent } from "../src/chat/agentRunner.js";

describe("agent cancellation", () => {
	it("does not start a model call when the signal is already aborted", async () => {
		const controller = new AbortController();
		controller.abort();
		const streamFn = vi.fn();
		const input = {
			handle: { model: { id: "test", input: ["text"] }, streamFn },
			systemPrompt: "test",
			tools: [],
			history: [],
			userText: "test",
			signal: controller.signal,
		} as unknown as Parameters<typeof runAgent>[0];
		await expect(runAgent(input)).rejects.toMatchObject({ name: "AbortError" });
		expect(streamFn).not.toHaveBeenCalled();
	});
});
