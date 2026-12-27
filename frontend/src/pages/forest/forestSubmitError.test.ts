import { describe, expect, it } from "vitest";
import { ForestSubmissionError } from "../../api/forest";
import {
	classifySubmitFailure,
	isInvalidSubmissionError,
} from "./forestSubmitError";

describe("classifySubmitFailure", () => {
	it("clears pending on definite pre-save rejections and 4xx model guidance", () => {
		expect(
			classifySubmitFailure(
				new ForestSubmissionError("未配置模型", 428, "MODEL_NOT_CONFIGURED"),
			),
		).toBe("clear_pending");
		expect(
			classifySubmitFailure(
				new ForestSubmissionError(
					"模型能力不匹配",
					422,
					"MODEL_CAPABILITY_MISMATCH",
				),
			),
		).toBe("clear_pending");
		expect(
			classifySubmitFailure(
				new ForestSubmissionError("授权已过期", 401, "MODEL_OAUTH_EXPIRED"),
			),
		).toBe("clear_pending");
		expect(
			classifySubmitFailure(new ForestSubmissionError("参数错误", 400)),
		).toBe("clear_pending");
		expect(
			classifySubmitFailure(new ForestSubmissionError("答案过长", 422)),
		).toBe("clear_pending");
		expect(
			classifySubmitFailure(new ForestSubmissionError("前置条件未满足", 428)),
		).toBe("clear_pending");
	});

	it("keeps pending locked without immediate confirm on auth expiry or disabled account", () => {
		expect(
			classifySubmitFailure(
				new ForestSubmissionError("无效的认证凭证", 401, "AUTH_INVALID"),
			),
		).toBe("keep_locked");
		expect(
			classifySubmitFailure(new ForestSubmissionError("未授权", 401)),
		).toBe("keep_locked");
		expect(
			classifySubmitFailure(
				new ForestSubmissionError("账号已被禁用", 403, "ACCOUNT_DISABLED"),
			),
		).toBe("keep_locked");
	});

	it("invalidates quiz context on 403/404/409 except ACCOUNT_DISABLED", () => {
		for (const status of [403, 404, 409]) {
			const error = new ForestSubmissionError("上下文失效", status);
			expect(classifySubmitFailure(error)).toBe("invalidate");
			expect(isInvalidSubmissionError(error)).toBe(true);
		}
		expect(
			isInvalidSubmissionError(
				new ForestSubmissionError("账号已被禁用", 403, "ACCOUNT_DISABLED"),
			),
		).toBe(false);
	});

	it("treats network, stream drops, timeouts, rate limits, 5xx, and unknown errors as ambiguous", () => {
		for (const status of [408, 429, 500, 502, 503, 504]) {
			expect(
				classifySubmitFailure(new ForestSubmissionError("失败", status)),
			).toBe("confirm");
		}
		expect(
			classifySubmitFailure(
				new ForestSubmissionError("异常 500", 500, "MODEL_NOT_CONFIGURED"),
			),
		).toBe("confirm");
		expect(classifySubmitFailure(new TypeError("Failed to fetch"))).toBe(
			"confirm",
		);
		expect(
			classifySubmitFailure(new Error("连接已中断，尚未确认提交结果")),
		).toBe("confirm");
		expect(classifySubmitFailure("unexpected")).toBe("confirm");
	});
});
