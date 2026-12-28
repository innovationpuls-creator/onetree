import "fake-indexeddb/auto";
import {
	act,
	cleanup,
	fireEvent,
	render,
	screen,
	waitFor,
	within,
} from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ForestSubmissionError } from "../../api/forest";
import { AuthProvider } from "../../contexts/AuthContext";
import { clearPendingSubmission, readDraft } from "../../lib/quizDraft/store";
import type {
	ForestAttempt,
	ForestQuiz,
	ForestQuizSession,
	ForestSubmitStreamEvent,
} from "../../types/forest";
import { ForestQuizPage } from "./ForestQuizPage";

const fetchForestQuizSessionMock = vi.fn();
const fetchForestSubmissionMock = vi.fn();
const generateForestQuizMock = vi.fn();
const submitForestQuizAttemptStreamMock = vi.fn();
const streamForestAiMock = vi.fn();

vi.mock("../../api/forest", async () => ({
	...(await vi.importActual<typeof import("../../api/forest")>(
		"../../api/forest",
	)),
	fetchForestQuizSession: (...args: unknown[]) =>
		fetchForestQuizSessionMock(...args),
	fetchForestSubmission: (...args: unknown[]) =>
		fetchForestSubmissionMock(...args),
	generateForestQuiz: (...args: unknown[]) => generateForestQuizMock(...args),
	submitForestQuizAttemptStream: (...args: unknown[]) =>
		submitForestQuizAttemptStreamMock(...args),
	streamForestAi: (...args: unknown[]) => streamForestAiMock(...args),
}));

vi.mock("../../lib/quizDraft/store", async () => ({
	...(await vi.importActual<typeof import("../../lib/quizDraft/store")>(
		"../../lib/quizDraft/store",
	)),
	clearPendingSubmission: vi.fn(async (...args: unknown[]) => {
		const actual = await vi.importActual<
			typeof import("../../lib/quizDraft/store")
		>("../../lib/quizDraft/store");
		return (
			actual.clearPendingSubmission as (
				...params: unknown[]
			) => ReturnType<typeof actual.clearPendingSubmission>
		)(...args);
	}),
}));

beforeEach(() => {
	fetchForestQuizSessionMock.mockReset();
	fetchForestSubmissionMock.mockReset();
	generateForestQuizMock.mockReset();
	submitForestQuizAttemptStreamMock.mockReset();
	streamForestAiMock.mockReset();
	vi.mocked(clearPendingSubmission).mockClear();
});

afterEach(() => {
	cleanup();
	vi.restoreAllMocks();
	vi.unstubAllGlobals();
});

function stubAuth() {
	const store: Record<string, string> = {
		"mutiagent-auth": JSON.stringify({
			token: "token-1",
			user: {
				uid: "user-1",
				username: "测试用户",
				identifier: "user@example.com",
				provider: "password",
				is_active: true,
				created_at: "2026-06-02T00:00:00Z",
				last_login_at: null,
			},
		}),
	};
	vi.stubGlobal("localStorage", {
		getItem: vi.fn((key: string) => store[key] ?? null),
		setItem: vi.fn((key: string, value: string) => {
			store[key] = value;
		}),
		removeItem: vi.fn((key: string) => {
			delete store[key];
		}),
	});
}

function forestSession(
	overrides: Partial<ForestQuizSession> = {},
): ForestQuizSession {
	return {
		course: {
			course_node_id: "year_3_course_2",
			grade_id: "year_3",
			course_or_chapter_theme: "AI Agent 开发",
			course_goal: "完成 AI Agent 开发",
			status: "current",
			has_outline: true,
		},
		chapter: {
			section_id: "1",
			parent_section_id: null,
			depth: 1,
			title: "第一章：需求拆解",
			order_index: 1,
			description: "确认边界",
			key_knowledge_points: ["边界"],
		},
		quiz: null,
		latest_attempt: null,
		progress: {
			course_node_id: "year_3_course_2",
			chapter_id: "1",
			state: "available",
			best_score: 0,
			latest_attempt_id: null,
			passed_at: null,
			updated_at: "2026-06-09T00:00:00Z",
		},
		next_unlocked_chapter_id: null,
		next_course_id: null,
		written_answer_max_utf16_units: 8000,
		...overrides,
	};
}

function ForestCatalogProbe() {
	const location = useLocation();
	return <p data-testid="forest-catalog">{location.search}</p>;
}

function renderForest(initialPath = "/forest/year_3_course_2?chapter_id=1") {
	stubAuth();
	return render(
		<AuthProvider>
			<MemoryRouter initialEntries={[initialPath]}>
				<Routes>
					<Route path="/forest/:courseNodeId" element={<ForestQuizPage />} />
					<Route path="/forest" element={<ForestCatalogProbe />} />
				</Routes>
			</MemoryRouter>
		</AuthProvider>,
	);
}

const oldQuiz: ForestQuiz = {
	quiz_id: "quiz_retake",
	quiz_version: "a".repeat(64),
	course_node_id: "year_3_course_2",
	chapter_id: "1",
	status: "ready",
	generation_error: "",
	created_at: "",
	updated_at: "",
	questions: ["q1", "q2"].map((question_id) => ({
		question_id,
		type: "single_choice",
		prompt: `旧题 ${question_id}`,
		options: [{ option_id: "A", text: "旧题选项" }],
		starter_code: "",
		image_prompt: "",
		points: 50,
	})),
};
const newQuiz: ForestQuiz = {
	...oldQuiz,
	quiz_version: "b".repeat(64),
	questions: [{ ...oldQuiz.questions[1], prompt: "新题 q2" }],
};
const oldAttempt: ForestAttempt = {
	quiz_id: oldQuiz.quiz_id,
	quiz_version: oldQuiz.quiz_version,
	attempt_id: "attempt_retake",
	score: 75,
	passed: true,
	answers: { q1: "A", q2: "A" },
	grading_result: {
		summary: "上次批改正文",
		question_results: [{ question_id: "q2", score: 25, max_score: 50 }],
	},
	created_at: "",
};

function mockRetakeSubmission(attempt = oldAttempt) {
	submitForestQuizAttemptStreamMock.mockImplementation(
		async (
			_token: string,
			_quizId: string,
			_payload: unknown,
			onEvent: (event: ForestSubmitStreamEvent) => void,
		) => {
			onEvent({
				event: "done",
				doneData: {
					attempt,
					weaknesses: [],
					canopy_overview: {
						courses: [],
						active_rate: 0,
						completed_count: 1,
						avg_score: 75,
						quiz_attempts: 1,
						growth_stage: 1,
						milestones: [],
					},
					passing_score: 70,
					next_unlocked_chapter_id: null,
					next_course_id: null,
					next_chapter: null,
				},
			});
		},
	);
}

describe("ForestQuizPage", () => {
	it("uses the exact graded attempt until answers change, including restored drafts", async () => {
		const quiz: ForestQuiz = {
			...newQuiz,
			quiz_id: "quiz_tutor_edited_draft",
			questions: [
				{
					...newQuiz.questions[0],
					type: "short_answer",
					options: [],
					prompt: "解释答案",
				},
			],
		};
		const attempt = {
			...oldAttempt,
			quiz_id: quiz.quiz_id,
			quiz_version: quiz.quiz_version,
			answers: { q2: "已批改答案" },
		};
		fetchForestQuizSessionMock.mockResolvedValue(
			forestSession({ quiz, latest_attempt: attempt }),
		);
		streamForestAiMock.mockImplementation(
			async (_token, _context, _message, onEvent) => {
				onEvent({ event: "forest_ai_completed" });
			},
		);
		const view = renderForest();
		const answer = await screen.findByRole<HTMLTextAreaElement>("textbox", {
			name: "简答答案",
		});
		await waitFor(() => expect(answer.value).toBe("已批改答案"));
		const ask = () => {
			fireEvent.change(screen.getByPlaceholderText("向 AI 助教追问…"), {
				target: { value: "请解释" },
			});
			fireEvent.click(screen.getByRole("button", { name: "发送" }));
		};
		ask();
		await waitFor(() => expect(streamForestAiMock).toHaveBeenCalledTimes(1));
		expect(streamForestAiMock.mock.calls[0][1]).toMatchObject({
			quiz_id: quiz.quiz_id,
			attempt_id: attempt.attempt_id,
			grading_result: attempt.grading_result,
		});
		fireEvent.change(answer, { target: { value: "修改后的草稿" } });
		ask();
		await waitFor(() => expect(streamForestAiMock).toHaveBeenCalledTimes(2));
		expect(streamForestAiMock.mock.calls[1][1]).toMatchObject({
			quiz_id: null,
			answer: "修改后的草稿",
			grading_result: null,
		});
		expect(streamForestAiMock.mock.calls[1][1]).not.toHaveProperty(
			"attempt_id",
		);
		await screen.findByText(/已保存到本机/);
		view.unmount();
		renderForest();
		const restored = await screen.findByRole<HTMLTextAreaElement>("textbox", {
			name: "简答答案",
		});
		await waitFor(() => expect(restored.value).toBe("修改后的草稿"));
		ask();
		await waitFor(() => expect(streamForestAiMock).toHaveBeenCalledTimes(3));
		expect(streamForestAiMock.mock.calls[2][1]).toMatchObject({
			quiz_id: null,
			answer: "修改后的草稿",
			grading_result: null,
		});
	});

	it("没带章节时回到章节测验目录并选中这门课", async () => {
		renderForest("/forest/year_3_course_2");

		expect((await screen.findByTestId("forest-catalog")).textContent).toBe(
			"?course=year_3_course_2",
		);
		expect(fetchForestQuizSessionMock).not.toHaveBeenCalled();
	});

	it("aborts the tutor on question switch and ignores late events and errors", async () => {
		fetchForestQuizSessionMock.mockResolvedValue(
			forestSession({
				quiz: {
					...oldQuiz,
					quiz_id: "quiz_abort_test",
					quiz_version: "c".repeat(64),
				},
			}),
		);
		let rejectOld!: (reason: Error) => void;
		streamForestAiMock.mockImplementation(
			() =>
				new Promise((_, reject) => {
					rejectOld = reject;
				}),
		);
		const view = renderForest();
		const input = await screen.findByPlaceholderText("向 AI 助教追问…");
		fireEvent.change(input, { target: { value: "第一题提示" } });
		fireEvent.click(screen.getByRole("button", { name: "发送" }));
		const call = streamForestAiMock.mock.calls[0];
		const signal = call[5] as AbortSignal;
		fireEvent.click(screen.getByRole("button", { name: "2" }));
		expect(signal.aborted).toBe(true);
		await act(async () => {
			call[3]({ event: "forest_error", message: "旧错误" });
			rejectOld(new Error("旧请求失败"));
		});
		expect(screen.queryByText("旧错误")).toBeNull();
		expect(screen.queryByText("旧请求失败")).toBeNull();
		fireEvent.change(screen.getByPlaceholderText("向 AI 助教追问…"), {
			target: { value: "第二题提示" },
		});
		fireEvent.click(screen.getByRole("button", { name: "发送" }));
		const nextSignal = streamForestAiMock.mock.calls[1][5] as AbortSignal;
		view.unmount();
		expect(nextSignal.aborted).toBe(true);
	});

	it("generates quiz, submits answers, and streams Forest AI analysis", async () => {
		fetchForestQuizSessionMock.mockResolvedValue(forestSession());
		generateForestQuizMock.mockResolvedValue({
			quiz_id: "quiz_1",
			quiz_version: "a".repeat(64),
			course_node_id: "year_3_course_2",
			chapter_id: "1",
			status: "ready",
			generation_error: "",
			created_at: "2026-06-09T00:00:00Z",
			updated_at: "2026-06-09T00:00:00Z",
			questions: [
				{
					question_id: "q1",
					type: "single_choice",
					prompt: "本章首要目标是什么？",
					options: [{ option_id: "A", text: "确认边界" }],
					starter_code: "",
					image_prompt: "",
					points: 100,
				},
			],
		});
		submitForestQuizAttemptStreamMock.mockImplementation(
			async (
				_token: string,
				_quizId: string,
				_payload: unknown,
				onEvent: (event: ForestSubmitStreamEvent) => void,
			) => {
				onEvent({ event: "status", phase: "grading", message: "正在判题…" });
				onEvent({
					event: "done",
					doneData: {
						attempt: {
							attempt_id: "attempt_1",
							quiz_id: "quiz_1",
							quiz_version: "a".repeat(64),
							score: 72,
							passed: true,
							answers: { q1: "A" },
							grading_result: {
								score: 72,
								passed: true,
								question_results: [],
								summary: "已经通过。",
							},
							created_at: "2026-06-09T00:00:00Z",
						},
						weaknesses: [],
						canopy_overview: {
							courses: [],
							active_rate: 50,
							completed_count: 1,

							avg_score: 72,
							quiz_attempts: 3,
							growth_stage: 2,

							milestones: [],
						},
						next_unlocked_chapter_id: "2",
						next_course_id: null,
					},
				});
			},
		);
		streamForestAiMock.mockImplementation(
			async (_token, _context, _message, onEvent) => {
				onEvent({ event: "forest_ai_text_chunk", chunk: "先看题干，" });
				onEvent({ event: "forest_ai_text_chunk", chunk: "再看答案。" });
				onEvent({ event: "forest_ai_completed", message: "completed" });
			},
		);

		renderForest();

		// 还没有题目时，AI 助教面板先说明题目生成后能帮什么，不空着
		expect(
			await screen.findByText(/题目生成后，可以向 AI 助教询问/),
		).toBeTruthy();
		fireEvent.click(await screen.findByRole("button", { name: "生成测验" }));
		await screen.findByRole("heading", {
			name: "本章首要目标是什么？",
			level: 2,
		});
		fireEvent.click(screen.getByLabelText("确认边界"));
		const submitButton = screen.getByRole("button", {
			name: "提交测验",
		}) as HTMLButtonElement;
		await waitFor(() => expect(submitButton.disabled).toBe(false));
		fireEvent.click(submitButton);

		await waitFor(() =>
			expect(submitForestQuizAttemptStreamMock).toHaveBeenCalledWith(
				"token-1",
				"quiz_1",
				expect.objectContaining({
					answers: { q1: "A" },
					client_submission_id: expect.any(String),
					quiz_version: "a".repeat(64),
				}),
				expect.any(Function),
			),
		);
		// Overlay should appear with score
		await waitFor(() => expect(screen.getByText("72")).toBeTruthy());
		await waitFor(() => expect(streamForestAiMock).toHaveBeenCalled());
		// The automatic explanation carries the whole graded attempt, not a slice.
		const [, context, message] = streamForestAiMock.mock.calls[0];
		expect(message).toContain("判题结果");
		expect(context).toMatchObject({
			quiz_id: "quiz_1",
			attempt_id: "attempt_1",
			question_id: "q1",
			answer: "A",
			grading_result: { score: 72, summary: "已经通过。" },
		});
	});

	it("keeps the submitted quiz order while retaking and moves focus to the new prompt", async () => {
		fetchForestQuizSessionMock.mockResolvedValue(
			forestSession({ quiz: oldQuiz, latest_attempt: oldAttempt }),
		);
		mockRetakeSubmission();
		let finishGeneration: (quiz: ForestQuiz) => void = () => {};
		generateForestQuizMock.mockReturnValue(
			new Promise<ForestQuiz>((resolve) => {
				finishGeneration = resolve;
			}),
		);
		renderForest();

		const submit = await screen.findByRole<HTMLButtonElement>("button", {
			name: "提交测验",
		});
		await waitFor(() => expect(submit.disabled).toBe(false));
		submit.focus();
		fireEvent.click(submit);
		const dialog = await screen.findByRole("dialog", { name: "测验结果" });
		const retake = within(dialog).getByRole("button", { name: "换一套题重测" });
		retake.focus();
		fireEvent.click(retake);
		expect(document.activeElement?.textContent).toBe("正在出题");
		expect(submit.isConnected).toBe(false);
		expect(screen.getByText("上次 75 分 · 已通过")).toBeTruthy();

		await act(async () => finishGeneration(newQuiz));
		const prompt = await screen.findByRole("heading", { name: "新题 q2" });
		expect(document.activeElement).toBe(prompt);
		const review = screen.getByText("上次 75 分 · 已通过").parentElement;
		if (!review) throw new Error("缺少上次批改");
		expect(within(review).getByText("第 2 题")).toBeTruthy();
		expect(within(review).queryByText("第 1 题")).toBeNull();
		expect(within(review).getByText("上次批改正文")).toBeTruthy();
		expect(
			screen.getByRole<HTMLInputElement>("radio", { name: "旧题选项" }).checked,
		).toBe(false);
	});

	it("shows only the score and feedback after reload when the submitted prompts are unavailable", async () => {
		fetchForestQuizSessionMock.mockResolvedValue(
			forestSession({ quiz: newQuiz, latest_attempt: oldAttempt }),
		);
		renderForest("/forest/year_3_course_2?chapter_id=1&review=1");

		const headline = await screen.findByText("上次 75 分 · 已通过");
		const review = headline.parentElement;
		if (!review) throw new Error("缺少上次批改");
		expect(within(review).getByText("上次批改正文")).toBeTruthy();
		expect(within(review).queryByRole("listitem")).toBeNull();
		expect(
			screen.getByRole<HTMLInputElement>("radio", { name: "旧题选项" }).checked,
		).toBe(false);

		const message = await screen.findByPlaceholderText("向 AI 助教追问…");
		fireEvent.change(message, { target: { value: "请给我一个提示" } });
		fireEvent.click(screen.getByRole("button", { name: "发送" }));
		expect(streamForestAiMock).toHaveBeenCalledWith(
			"token-1",
			expect.objectContaining({
				quiz_id: null,
				question: expect.objectContaining({ prompt: "新题 q2" }),
				grading_result: null,
			}),
			"请给我一个提示",
			expect.any(Function),
			null,
			expect.any(AbortSignal),
		);
	});

	it("allows user to send custom follow-up message with handwriting canvas drawing", async () => {
		HTMLCanvasElement.prototype.getContext = vi.fn().mockReturnValue({
			scale: vi.fn(),
			beginPath: vi.fn(),
			moveTo: vi.fn(),
			lineTo: vi.fn(),
			stroke: vi.fn(),
			clearRect: vi.fn(),
		});
		HTMLCanvasElement.prototype.toDataURL = vi
			.fn()
			.mockReturnValue("data:image/png;base64,drawingdata");

		fetchForestQuizSessionMock.mockResolvedValue(
			forestSession({
				quiz: {
					quiz_id: "quiz_1",
					quiz_version: "a".repeat(64),
					course_node_id: "year_3_course_2",
					chapter_id: "1",
					status: "ready",
					generation_error: "",
					created_at: "2026-06-09T00:00:00Z",
					updated_at: "2026-06-09T00:00:00Z",
					questions: [
						{
							question_id: "q1",
							type: "single_choice",
							prompt: "本章首要目标是什么？",
							options: [{ option_id: "A", text: "确认边界" }],
							starter_code: "",
							image_prompt: "",
							points: 100,
						},
					],
				},
			}),
		);

		streamForestAiMock.mockImplementation(
			async (_token, _context, message, onEvent) => {
				onEvent({
					event: "forest_ai_text_chunk",
					chunk: `解析自定义问题：${message}`,
				});
				onEvent({ event: "forest_ai_completed", message: "completed" });
			},
		);

		renderForest();

		const textarea = await screen.findByPlaceholderText("向 AI 助教追问…");
		const penButton = screen.getByTitle("手写画板");
		fireEvent.click(penButton);

		expect(screen.getByText("手写笔记/草图")).toBeTruthy();

		const saveButton = screen.getByRole("button", { name: "确认导出" });
		fireEvent.click(saveButton);

		await waitFor(() => expect(screen.queryByText("手写笔记/草图")).toBeNull());
		expect(screen.getByAltText("预览")).toBeTruthy();

		fireEvent.change(textarea, {
			target: { value: "为什么这里的A是正确答案？" },
		});

		const sendButton = screen.getByRole("button", { name: "发送" });
		fireEvent.click(sendButton);

		await waitFor(() => {
			expect(streamForestAiMock).toHaveBeenCalledWith(
				"token-1",
				expect.any(Object),
				"为什么这里的A是正确答案？",
				expect.any(Function),
				"data:image/png;base64,drawingdata",
				expect.any(AbortSignal),
			);
		});

		await waitFor(() => {
			expect(
				screen.getByText("解析自定义问题：为什么这里的A是正确答案？"),
			).toBeTruthy();
		});
	});

	it("restores a multiline short answer draft, submits it, and shows it on review", async () => {
		const quiz: ForestQuiz = {
			...newQuiz,
			quiz_id: "quiz_short_answer",
			questions: [
				{
					...newQuiz.questions[0],
					type: "short_answer",
					options: [],
					prompt: "比较两种观点",
				},
			],
		};
		const answer = "第一段论据。\n第二段结论。";
		const attempt = {
			...oldAttempt,
			quiz_id: quiz.quiz_id,
			quiz_version: quiz.quiz_version,
			answers: { q2: answer },
			grading_result: { summary: "简答批改结果" },
		};
		fetchForestQuizSessionMock.mockResolvedValue(forestSession({ quiz }));
		mockRetakeSubmission(attempt);
		streamForestAiMock.mockResolvedValue(undefined);
		const draftView = renderForest();
		const field = await screen.findByRole<HTMLTextAreaElement>("textbox", {
			name: "简答答案",
		});
		await waitFor(() => expect(field.disabled).toBe(false));
		fireEvent.change(field, { target: { value: answer } });
		await screen.findByText(/已保存到本机/);
		draftView.unmount();

		const restoredView = renderForest();
		const restored = await screen.findByRole<HTMLTextAreaElement>("textbox", {
			name: "简答答案",
		});
		await waitFor(() => expect(restored.value).toBe(answer));
		fireEvent.click(screen.getByRole("button", { name: "提交测验" }));
		await waitFor(() =>
			expect(submitForestQuizAttemptStreamMock).toHaveBeenCalledWith(
				"token-1",
				quiz.quiz_id,
				expect.objectContaining({ answers: { q2: answer } }),
				expect.any(Function),
			),
		);
		await screen.findByRole("dialog", { name: "测验结果" });
		restoredView.unmount();

		fetchForestQuizSessionMock.mockResolvedValue(
			forestSession({ quiz, latest_attempt: attempt }),
		);
		renderForest();
		const reviewed = await screen.findByRole<HTMLTextAreaElement>("textbox", {
			name: "简答答案",
		});
		await waitFor(() => expect(reviewed.value).toBe(answer));
		await screen.findByText("简答批改结果");
	});

	it("links to model configuration when generation reports a capability mismatch", async () => {
		fetchForestQuizSessionMock.mockResolvedValue(forestSession());
		generateForestQuizMock.mockRejectedValue(
			new ForestSubmissionError(
				"模型能力不匹配",
				422,
				"MODEL_CAPABILITY_MISMATCH",
			),
		);
		renderForest();
		fireEvent.click(await screen.findByRole("button", { name: "生成测验" }));
		expect(
			await screen.findByRole("link", { name: "去配置模型" }),
		).toBeTruthy();
	});

	it("keeps the real rejection message when grading is refused before saving (428)", async () => {
		fetchForestQuizSessionMock.mockResolvedValue(forestSession());
		generateForestQuizMock.mockResolvedValue({
			// 草稿按测验隔离：前面的用例用 quiz_1 提交过，它们排队中的草稿写入在高负载下
			// 可能晚于清理才落盘，留下“待确认提交”把这里的作答区锁住。
			quiz_id: "quiz_428",
			quiz_version: "a".repeat(64),
			course_node_id: "year_3_course_2",
			chapter_id: "1",
			status: "ready",
			generation_error: "",
			created_at: "2026-06-09T00:00:00Z",
			updated_at: "2026-06-09T00:00:00Z",
			questions: [
				{
					question_id: "q1",
					type: "single_choice",
					prompt: "本章首要目标是什么？",
					options: [{ option_id: "A", text: "确认边界" }],
					starter_code: "",
					image_prompt: "",
					points: 100,
				},
			],
		});
		submitForestQuizAttemptStreamMock.mockImplementation(async () => {
			throw new ForestSubmissionError(
				"尚未配置可用的视觉模型，请先前往“模型配置”完成设置。",
				428,
				"MODEL_NOT_CONFIGURED",
			);
		});

		renderForest();
		fireEvent.click(await screen.findByRole("button", { name: "生成测验" }));
		await screen.findByRole("heading", {
			name: "本章首要目标是什么？",
			level: 2,
		});
		const option = screen.getByLabelText("确认边界") as HTMLInputElement;
		// The answer fieldset stays disabled until the local draft finished loading.
		await waitFor(() => expect(option.disabled).toBe(false), { timeout: 5000 });
		fireEvent.click(option);
		const submitButton = screen.getByRole("button", {
			name: "提交测验",
		}) as HTMLButtonElement;
		await waitFor(() => expect(submitButton.disabled).toBe(false), {
			timeout: 5000,
		});
		fireEvent.click(submitButton);

		await screen.findByText(/尚未配置可用的视觉模型/);
		expect(screen.getByRole("link", { name: "去配置模型" })).toBeTruthy();
		expect(screen.queryByText(/尚未确认本次提交是否保存/)).toBeNull();
		await waitFor(() => expect(isDisabled(option)).toBe(false), {
			timeout: 5000,
		});
		expect(option.checked).toBe(true);
		await waitFor(() => expect(isDisabled(submitButton)).toBe(false), {
			timeout: 5000,
		});
		expect(
			screen.queryByRole("button", { name: "重新查询提交结果" }),
		).toBeNull();
		expect(screen.queryByRole("button", { name: "使用原答案重试" })).toBeNull();
		expect(fetchForestSubmissionMock).not.toHaveBeenCalled();
	}, 15_000); // 内部两段等待各允许 5s，整条测试的上限要容得下它们
});

const isDisabled = (element: Element) => element.matches(":disabled");

function draftScopeFor(quiz: ForestQuiz) {
	return {
		uid: "user-1",
		courseId: quiz.course_node_id,
		chapterId: quiz.chapter_id,
		quizId: quiz.quiz_id,
		version: quiz.quiz_version,
	};
}

function twoQuestionQuiz(quizId: string, version = "c".repeat(64)): ForestQuiz {
	return {
		quiz_id: quizId,
		quiz_version: version,
		course_node_id: "year_3_course_2",
		chapter_id: "1",
		status: "ready",
		generation_error: "",
		created_at: "2026-06-09T00:00:00Z",
		updated_at: "2026-06-09T00:00:00Z",
		questions: [
			{
				question_id: "q1",
				type: "single_choice",
				prompt: "第一题",
				options: [
					{ option_id: "A", text: "选项一" },
					{ option_id: "B", text: "选项二" },
				],
				starter_code: "",
				image_prompt: "",
				points: 50,
			},
			{
				question_id: "q2",
				type: "short_answer",
				prompt: "第二题",
				options: [],
				starter_code: "",
				image_prompt: "",
				points: 50,
			},
		],
	};
}

async function fillTwoQuestionQuiz(answerText = "原始简答") {
	const option = await screen.findByRole<HTMLInputElement>("radio", {
		name: "选项一",
	});
	await waitFor(() => expect(isDisabled(option)).toBe(false), {
		timeout: 5000,
	});
	fireEvent.click(option);
	fireEvent.click(screen.getByRole("button", { name: "下一题" }));
	const field = await screen.findByRole<HTMLTextAreaElement>("textbox", {
		name: "简答答案",
	});
	fireEvent.change(field, { target: { value: answerText } });
	const submitButton = screen.getByRole<HTMLButtonElement>("button", {
		name: "提交测验",
	});
	await waitFor(() => expect(isDisabled(submitButton)).toBe(false), {
		timeout: 5000,
	});
	return { field, submitButton };
}

describe("ForestQuizPage submission rejection and draft recovery", () => {
	it("blocks an over-limit written answer, keeps the text, and allows exactly the limit", async () => {
		const quiz = twoQuestionQuiz("quiz_answer_limit");
		fetchForestQuizSessionMock.mockResolvedValue(
			forestSession({ quiz, written_answer_max_utf16_units: 10 }),
		);
		renderForest();
		const { field, submitButton } = await fillTwoQuestionQuiz("短答案");

		// 每个表情占两个 UTF-16 单元：5 个表情正好到上限。
		const atLimit = "😀".repeat(5);
		const overLimit = `${atLimit}。`;
		fireEvent.change(field, { target: { value: overLimit } });
		await waitFor(() => expect(isDisabled(submitButton)).toBe(true));
		expect(field.value).toBe(overLimit);
		expect(screen.getByText("请缩短第 2 题答案")).toBeTruthy();

		fireEvent.change(field, { target: { value: atLimit } });
		await waitFor(() => expect(isDisabled(submitButton)).toBe(false));
	}, 15_000);

	it.each([
		{
			name: "428 MODEL_NOT_CONFIGURED",
			quizId: "quiz_unlock_428",
			error: new ForestSubmissionError(
				"尚未配置可用的个人模型",
				428,
				"MODEL_NOT_CONFIGURED",
			),
			message: /尚未配置可用的个人模型/,
			guidanceLink: "去配置模型",
		},
		{
			name: "422 MODEL_CAPABILITY_MISMATCH",
			quizId: "quiz_unlock_422_cap",
			error: new ForestSubmissionError(
				"当前判分模型不支持图片",
				422,
				"MODEL_CAPABILITY_MISMATCH",
			),
			message: /当前判分模型不支持图片/,
			guidanceLink: "去配置模型",
		},
		{
			name: "401 MODEL_OAUTH_EXPIRED",
			quizId: "quiz_unlock_401_oauth",
			error: new ForestSubmissionError(
				"模型授权已过期",
				401,
				"MODEL_OAUTH_EXPIRED",
				"openai",
			),
			message: /模型授权已过期/,
			guidanceLink: "重新登录 openai",
		},
		{
			name: "422 validation error",
			quizId: "quiz_unlock_422",
			error: new ForestSubmissionError("简答题答案超过长度上限", 422),
			message: /简答题答案超过长度上限/,
			guidanceLink: null,
		},
		{
			name: "400 bad request",
			quizId: "quiz_unlock_400",
			error: new ForestSubmissionError("请求格式不正确", 400),
			message: /请求格式不正确/,
			guidanceLink: null,
		},
	])("clears pending, preserves answers, unlocks editing, and skips confirm on reload for $name", async ({
		quizId,
		error,
		message,
		guidanceLink,
	}) => {
		const quiz = twoQuestionQuiz(quizId);
		fetchForestQuizSessionMock.mockResolvedValue(forestSession({ quiz }));
		submitForestQuizAttemptStreamMock.mockRejectedValueOnce(error);

		const view = renderForest();
		const { field, submitButton } = await fillTwoQuestionQuiz("保留这段答案");
		fireEvent.click(submitButton);

		await screen.findByText(message);
		if (guidanceLink) {
			expect(screen.getByRole("link", { name: guidanceLink })).toBeTruthy();
		}
		await waitFor(() => expect(isDisabled(field)).toBe(false), {
			timeout: 5000,
		});
		await waitFor(() => expect(isDisabled(submitButton)).toBe(false), {
			timeout: 5000,
		});
		expect(field.value).toBe("保留这段答案");
		expect(fetchForestSubmissionMock).not.toHaveBeenCalled();
		expect(
			screen.queryByRole("button", { name: "重新查询提交结果" }),
		).toBeNull();
		expect(screen.queryByRole("button", { name: "使用原答案重试" })).toBeNull();

		const stored = (await readDraft(draftScopeFor(quiz))).draft;
		expect(stored?.pending).toBeNull();
		expect(stored?.answers).toEqual({ q1: "A", q2: "保留这段答案" });
		expect(stored?.selectedQuestionId).toBe("q2");

		const firstSubmissionId =
			submitForestQuizAttemptStreamMock.mock.calls[0][2].client_submission_id;

		// Student can edit the preserved answer immediately and resubmit with a fresh ID.
		fireEvent.change(field, { target: { value: "修改后的答案" } });
		await waitFor(() => expect(field.value).toBe("修改后的答案"));
		await screen.findByText(/已保存到本机/);
		view.unmount();

		// Reload simulation: restores answers and selection without triggering confirmSubmission.
		renderForest();
		const reloadedField = await screen.findByRole<HTMLTextAreaElement>(
			"textbox",
			{ name: "简答答案" },
		);
		await waitFor(() => expect(reloadedField.value).toBe("修改后的答案"));
		await waitFor(() => expect(isDisabled(reloadedField)).toBe(false));
		expect(fetchForestSubmissionMock).not.toHaveBeenCalled();

		mockRetakeSubmission({
			...oldAttempt,
			quiz_id: quiz.quiz_id,
			quiz_version: quiz.quiz_version,
			answers: { q1: "A", q2: "修改后的答案" },
		});
		streamForestAiMock.mockResolvedValue(undefined);
		fireEvent.click(screen.getByRole("button", { name: "提交测验" }));
		await waitFor(() =>
			expect(submitForestQuizAttemptStreamMock).toHaveBeenCalledTimes(2),
		);
		const secondSubmissionId =
			submitForestQuizAttemptStreamMock.mock.calls[1][2].client_submission_id;
		expect(secondSubmissionId).not.toBe(firstSubmissionId);
		await screen.findByRole("dialog", { name: "测验结果" });
	}, 15_000);

	it("unlocks a previously locked pending submission when retry hits 428", async () => {
		const quiz = twoQuestionQuiz("quiz_retry_then_428");
		fetchForestQuizSessionMock.mockResolvedValue(forestSession({ quiz }));
		fetchForestSubmissionMock.mockResolvedValue(null);
		submitForestQuizAttemptStreamMock
			.mockRejectedValueOnce(new TypeError("Failed to fetch"))
			.mockRejectedValueOnce(
				new ForestSubmissionError(
					"尚未配置可用的个人模型",
					428,
					"MODEL_NOT_CONFIGURED",
				),
			);

		const view = renderForest();
		const { field, submitButton } = await fillTwoQuestionQuiz("重试答案");
		fireEvent.click(submitButton);

		await screen.findByText(/尚未确认本次提交是否保存/);
		expect(isDisabled(field)).toBe(true);
		const firstId =
			submitForestQuizAttemptStreamMock.mock.calls[0][2].client_submission_id;

		fireEvent.click(screen.getByRole("button", { name: "使用原答案重试" }));
		await screen.findByText(/尚未配置可用的个人模型/);
		expect(
			submitForestQuizAttemptStreamMock.mock.calls[1][2].client_submission_id,
		).toBe(firstId);
		await waitFor(() => expect(isDisabled(field)).toBe(false));
		expect(field.value).toBe("重试答案");
		expect((await readDraft(draftScopeFor(quiz))).draft?.pending).toBeNull();
		view.unmount();

		fetchForestSubmissionMock.mockClear();
		renderForest();
		const reloadedField = await screen.findByRole<HTMLTextAreaElement>(
			"textbox",
			{ name: "简答答案" },
		);
		await waitFor(() => expect(isDisabled(reloadedField)).toBe(false));
		expect(reloadedField.value).toBe("重试答案");
		expect(fetchForestSubmissionMock).not.toHaveBeenCalled();
	}, 15_000);

	it("keeps pending locked and shows rejection guidance if IndexedDB refuses to clear it", async () => {
		const quiz = twoQuestionQuiz("quiz_clear_fails");
		fetchForestQuizSessionMock.mockResolvedValue(forestSession({ quiz }));
		submitForestQuizAttemptStreamMock.mockRejectedValueOnce(
			new ForestSubmissionError(
				"尚未配置可用的个人模型",
				428,
				"MODEL_NOT_CONFIGURED",
			),
		);
		vi.mocked(clearPendingSubmission).mockRejectedValueOnce(
			new Error("本机草稿清理被拒绝"),
		);

		renderForest();
		const { field, submitButton } = await fillTwoQuestionQuiz("不会丢失");
		fireEvent.click(submitButton);

		await screen.findByText(/尚未配置可用的个人模型/);
		expect(screen.getByRole("link", { name: "去配置模型" })).toBeTruthy();
		expect(screen.getByText("本机草稿清理被拒绝")).toBeTruthy();
		expect(isDisabled(field)).toBe(true);
		expect(field.value).toBe("不会丢失");
		expect(fetchForestSubmissionMock).not.toHaveBeenCalled();
		expect(
			(await readDraft(draftScopeFor(quiz))).draft?.pending,
		).not.toBeNull();
	}, 15_000);

	it.each([
		{
			name: "network failure",
			quizId: "quiz_ambig_network",
			error: new TypeError("Failed to fetch"),
		},
		{
			name: "stream drop without done",
			quizId: "quiz_ambig_eof",
			error: new Error("连接已中断，尚未确认提交结果"),
		},
		{
			name: "500 server error",
			quizId: "quiz_ambig_500",
			error: new ForestSubmissionError("批改没有完成", 500),
		},
		{
			name: "502 bad gateway",
			quizId: "quiz_ambig_502",
			error: new ForestSubmissionError("上游模型失败", 502),
		},
	])("keeps pending saved and locked and confirms on reload for $name", async ({
		quizId,
		error,
	}) => {
		const quiz = twoQuestionQuiz(quizId);
		const attempt: ForestAttempt = {
			...oldAttempt,
			quiz_id: quiz.quiz_id,
			quiz_version: quiz.quiz_version,
			answers: { q1: "A", q2: "待确认答案" },
		};
		fetchForestQuizSessionMock.mockResolvedValue(forestSession({ quiz }));
		submitForestQuizAttemptStreamMock.mockRejectedValueOnce(error);
		fetchForestSubmissionMock.mockResolvedValueOnce(null);

		const view = renderForest();
		const { field, submitButton } = await fillTwoQuestionQuiz("待确认答案");
		fireEvent.click(submitButton);

		await screen.findByText(/尚未确认本次提交是否保存/);
		expect(isDisabled(field)).toBe(true);
		expect(field.value).toBe("待确认答案");
		expect(
			screen.getByRole("button", { name: "重新查询提交结果" }),
		).toBeTruthy();
		expect(screen.getByRole("button", { name: "使用原答案重试" })).toBeTruthy();

		const submissionId =
			submitForestQuizAttemptStreamMock.mock.calls[0][2].client_submission_id;
		expect(fetchForestSubmissionMock).toHaveBeenCalledWith(
			"token-1",
			quiz.quiz_id,
			submissionId,
		);
		const stored = (await readDraft(draftScopeFor(quiz))).draft;
		expect(stored?.pending?.client_submission_id).toBe(submissionId);
		expect(stored?.answers).toEqual({ q1: "A", q2: "待确认答案" });
		view.unmount();

		// Reload simulation: recovers committed submission using the same client_submission_id.
		fetchForestSubmissionMock.mockResolvedValueOnce({
			attempt,
			weaknesses: [],
			canopy_overview: {
				courses: [],
				active_rate: 0,
				completed_count: 1,
				avg_score: 75,
				quiz_attempts: 1,
				growth_stage: 1,
				milestones: [],
			},
			passing_score: 70,
			next_unlocked_chapter_id: null,
			next_course_id: null,
			next_chapter: null,
		});
		renderForest();
		await screen.findByRole("dialog", { name: "测验结果" });
		expect(fetchForestSubmissionMock).toHaveBeenLastCalledWith(
			"token-1",
			quiz.quiz_id,
			submissionId,
		);
		await waitFor(async () =>
			expect((await readDraft(draftScopeFor(quiz))).draft).toBeNull(),
		);
	}, 15_000);

	it.each([
		{
			name: "401 AUTH_INVALID",
			quizId: "quiz_keep_401_auth",
			error: new ForestSubmissionError("无效的认证凭证", 401, "AUTH_INVALID"),
			message: "无效的认证凭证",
		},
		{
			name: "403 ACCOUNT_DISABLED",
			quizId: "quiz_keep_403_disabled",
			error: new ForestSubmissionError("账号已被禁用", 403, "ACCOUNT_DISABLED"),
			message: "账号已被禁用",
		},
	])("keeps pending locked without immediate confirm or invalidation for $name", async ({
		quizId,
		error,
		message,
	}) => {
		const quiz = twoQuestionQuiz(quizId);
		fetchForestQuizSessionMock.mockResolvedValue(forestSession({ quiz }));
		submitForestQuizAttemptStreamMock.mockRejectedValueOnce(error);

		renderForest();
		const { field, submitButton } = await fillTwoQuestionQuiz("登录过期答案");
		fireEvent.click(submitButton);

		await screen.findByText(message);
		expect(screen.queryByText("提交结果无法确认")).toBeNull();
		expect(isDisabled(field)).toBe(true);
		expect(field.value).toBe("登录过期答案");
		expect(fetchForestSubmissionMock).not.toHaveBeenCalled();
		const stored = (await readDraft(draftScopeFor(quiz))).draft;
		expect(stored?.pending).not.toBeNull();
		expect(stored?.answers).toEqual({ q1: "A", q2: "登录过期答案" });
	}, 15_000);

	it("keeps draft locked without invalidating when confirmSubmission hits 403 ACCOUNT_DISABLED", async () => {
		const quiz = twoQuestionQuiz("quiz_confirm_403_disabled");
		fetchForestQuizSessionMock.mockResolvedValue(forestSession({ quiz }));
		submitForestQuizAttemptStreamMock.mockRejectedValueOnce(
			new ForestSubmissionError("批改没有完成", 500),
		);
		fetchForestSubmissionMock.mockRejectedValueOnce(
			new ForestSubmissionError("账号已被禁用", 403, "ACCOUNT_DISABLED"),
		);

		renderForest();
		const { field, submitButton } = await fillTwoQuestionQuiz("待恢复答案");
		fireEvent.click(submitButton);

		await screen.findByText("账号已被禁用");
		expect(screen.queryByText("提交结果无法确认")).toBeNull();
		expect(isDisabled(field)).toBe(true);
		expect(field.value).toBe("待恢复答案");
		expect(
			(await readDraft(draftScopeFor(quiz))).draft?.pending,
		).not.toBeNull();
	}, 15_000);

	it("shows submissionInvalid UX on 409 version mismatch, preserves old draft, and avoids looping", async () => {
		const v1 = twoQuestionQuiz("quiz_version_409", "d".repeat(64));
		const v2 = twoQuestionQuiz("quiz_version_409", "e".repeat(64));
		fetchForestQuizSessionMock.mockResolvedValue(forestSession({ quiz: v1 }));
		submitForestQuizAttemptStreamMock.mockRejectedValueOnce(
			new ForestSubmissionError(
				"题目已更新，请重新进入测验；原草稿仍保留在本机",
				409,
			),
		);

		const view = renderForest();
		const { submitButton } = await fillTwoQuestionQuiz("旧版本答案");
		fireEvent.click(submitButton);

		await screen.findByRole("heading", { name: "提交结果无法确认" });
		expect(
			screen.getByText("题目已更新，请重新进入测验；原草稿仍保留在本机"),
		).toBeTruthy();
		expect(screen.getByRole("button", { name: "重新加载题目" })).toBeTruthy();
		expect(
			screen.queryByRole("button", { name: "重新查询提交结果" }),
		).toBeNull();
		expect(screen.queryByRole("button", { name: "使用原答案重试" })).toBeNull();
		expect(fetchForestSubmissionMock).not.toHaveBeenCalled();

		// Old version draft remains completely intact in IndexedDB.
		const savedOld = (await readDraft(draftScopeFor(v1))).draft;
		expect(savedOld?.answers).toEqual({ q1: "A", q2: "旧版本答案" });
		view.unmount();

		// After reload delivers the new quiz version, it notices the outdated draft without looping.
		fetchForestQuizSessionMock.mockResolvedValue(forestSession({ quiz: v2 }));
		renderForest();
		await screen.findByText("题目已更新，旧草稿仍保留在本机，未套用到新题");
		expect(fetchForestSubmissionMock).not.toHaveBeenCalled();
	}, 15_000);

	it("shows submissionInvalid UX when confirmSubmission detects a quiz version mismatch", async () => {
		const v1 = twoQuestionQuiz("quiz_confirm_409", "1".repeat(64));
		const v2 = twoQuestionQuiz("quiz_confirm_409", "2".repeat(64));
		fetchForestQuizSessionMock
			.mockResolvedValueOnce(forestSession({ quiz: v1 }))
			.mockResolvedValueOnce(forestSession({ quiz: v2 }));
		submitForestQuizAttemptStreamMock.mockRejectedValueOnce(
			new TypeError("Failed to fetch"),
		);
		fetchForestSubmissionMock.mockResolvedValueOnce(null);

		renderForest();
		const { submitButton } = await fillTwoQuestionQuiz("跨版本答案");
		fireEvent.click(submitButton);

		await screen.findByRole("heading", { name: "提交结果无法确认" });
		expect(
			screen.getByText("题目已更新，原草稿仍保留。请重新加载当前题目。"),
		).toBeTruthy();
		expect(
			screen.queryByRole("button", { name: "重新查询提交结果" }),
		).toBeNull();
		expect(screen.queryByRole("button", { name: "使用原答案重试" })).toBeNull();
		const savedOld = (await readDraft(draftScopeFor(v1))).draft;
		expect(savedOld?.answers).toEqual({ q1: "A", q2: "跨版本答案" });
	}, 15_000);
});
