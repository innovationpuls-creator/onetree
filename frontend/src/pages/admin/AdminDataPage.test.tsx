import {
	cleanup,
	fireEvent,
	render,
	screen,
	waitFor,
	within,
} from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { AdminAccountApi } from "../../api/admin";
import type {
	DataCohort,
	DataOverview,
	adminDataApi as defaultAdminDataApi,
	UserLearningData,
} from "../../api/adminData";
import { AuthProvider } from "../../contexts/AuthContext";
import type { AuthUser } from "../../types/auth";
import { AdminDataPage } from "./AdminDataPage";

interface Deferred<T> {
	promise: Promise<T>;
	resolve(value: T): void;
	reject(reason?: unknown): void;
}

function createDeferred<T>(): Deferred<T> {
	let resolve!: (value: T) => void;
	let reject!: (reason?: unknown) => void;
	const promise = new Promise<T>((res, rej) => {
		resolve = res;
		reject = rej;
	});
	return { promise, resolve, reject };
}

const adminAccount: AuthUser = {
	uid: "admin-1",
	username: "admin",
	identifier: "13297540721",
	role: "admin",
	school: "南山大学",
	major: "软件工程",
	class_name: "一班",
	provider: "password",
	is_active: true,
	created_at: "2026-06-02T00:00:00Z",
	last_login_at: null,
};

const studentA: AuthUser = {
	uid: "student-a",
	username: "学生甲",
	identifier: "a@example.com",
	role: "student",
	school: "南山大学",
	major: "软件工程",
	class_name: "一班",
	provider: "password",
	is_active: true,
	created_at: "2026-06-02T00:00:00Z",
	last_login_at: null,
};

const studentB: AuthUser = {
	uid: "student-b",
	username: "学生乙",
	identifier: "b@example.com",
	role: "student",
	school: "南山大学",
	major: "软件工程",
	class_name: "二班",
	provider: "password",
	is_active: true,
	created_at: "2026-06-02T00:00:00Z",
	last_login_at: null,
};

const overview: DataOverview = {
	accounts: { student: 2, admin: 1 },
	cohorts: 1,
	programs: 1,
	learning_data: { chapter_quizzes: 4 },
};

const cohortWithProgram: DataCohort = {
	school: "南山大学",
	major: "软件工程",
	class_name: "一班",
	student_count: 1,
	admin_count: 1,
	has_program: true,
	program_id: "program-a",
	program_admin_name: "admin",
	program_updated_at: "2026-06-02T00:00:00Z",
};

function makeLearningData(
	user: AuthUser,
	counts: {
		paths: number;
		outlines: number;
		quizzes: number;
		sessions: number;
	},
): UserLearningData {
	return {
		user,
		profile: { goal: "test" },
		year_learning_paths: Array.from({ length: counts.paths }, () => ({})),
		course_outlines: Array.from({ length: counts.outlines }, () => ({})),
		chapter_quizzes: Array.from({ length: counts.quizzes }, () => ({})),
		chapter_progress: [],
		chapter_weaknesses: [],
		resource_quality: [],
		conversation_sessions: Array.from({ length: counts.sessions }, () => ({})),
	};
}

const learningDataA = makeLearningData(studentA, {
	paths: 3,
	outlines: 5,
	quizzes: 7,
	sessions: 2,
});

const learningDataB = makeLearningData(studentB, {
	paths: 1,
	outlines: 2,
	quizzes: 0,
	sessions: 4,
});

function stubStoredAuth() {
	vi.stubGlobal("localStorage", {
		getItem: vi.fn((key: string) => {
			if (key !== "mutiagent-auth") return null;
			return JSON.stringify({
				token: "token-1",
				user: adminAccount,
			});
		}),
		setItem: vi.fn(),
		removeItem: vi.fn(),
	});
}

function createAdminApi(accounts = [studentA, studentB]): AdminAccountApi {
	return {
		listAccounts: vi.fn().mockResolvedValue(accounts),
		createAccount: vi.fn(),
		updateAccount: vi.fn(),
		deleteAccount: vi.fn(),
		batchAccounts: vi.fn(),
		importAccounts: vi.fn(),
		exportAccounts: vi.fn(),
	};
}

function createAdminDataApi(
	overrides: Partial<typeof defaultAdminDataApi> = {},
): typeof defaultAdminDataApi {
	return {
		overview: vi.fn().mockResolvedValue(overview),
		cohorts: vi.fn().mockResolvedValue([cohortWithProgram]),
		programs: vi.fn().mockResolvedValue([]),
		userLearningData: vi.fn().mockResolvedValue(learningDataA),
		deleteUserLearningData: vi.fn().mockResolvedValue(undefined),
		deleteProgram: vi.fn().mockResolvedValue(undefined),
		...overrides,
	};
}

function expectMetric(container: HTMLElement, label: string, value: string) {
	const labelEl = within(container).getByText(label);
	const card = labelEl.closest("article");
	expect(card).toBeTruthy();
	expect(within(card as HTMLElement).getByText(value)).toBeTruthy();
}

function renderDataPage(
	adminApi: AdminAccountApi,
	adminDataApi: typeof defaultAdminDataApi,
) {
	return render(
		<MemoryRouter
			initialEntries={["/admin/data"]}
			future={{ v7_startTransition: true, v7_relativeSplatPath: true }}
		>
			<AuthProvider>
				<AdminDataPage adminApi={adminApi} adminDataApi={adminDataApi} />
			</AuthProvider>
		</MemoryRouter>,
	);
}

afterEach(() => {
	cleanup();
	vi.unstubAllGlobals();
});

describe("AdminDataPage", () => {
	it("clears previous stats immediately, shows loading state, and disables delete while switching accounts", async () => {
		stubStoredAuth();
		const deferredB = createDeferred<UserLearningData>();
		const userLearningData = vi.fn((_token: string, uid: string) => {
			if (uid === studentA.uid) return Promise.resolve(learningDataA);
			return deferredB.promise;
		});
		const adminDataApi = createAdminDataApi({ userLearningData });
		renderDataPage(createAdminApi(), adminDataApi);

		fireEvent.click(screen.getByRole("tab", { name: "学习数据" }));

		const detail = await screen.findByRole("region", { name: "学习数据详情" });
		await waitFor(() => {
			expect(within(detail).getByText("7")).toBeTruthy();
		});
		const deleteButton = within(detail).getByRole("button", {
			name: "清理该账号学习数据",
		});
		expect(deleteButton.hasAttribute("disabled")).toBe(false);

		fireEvent.change(within(detail).getByLabelText("账号"), {
			target: { value: studentB.uid },
		});

		expect(within(detail).queryByText("7")).toBeNull();
		expect(within(detail).queryByText("5")).toBeNull();
		expect(within(detail).getByRole("status").textContent).toContain(
			"正在加载学习数据",
		);
		expect(deleteButton.hasAttribute("disabled")).toBe(true);

		deferredB.resolve(learningDataB);

		await waitFor(() => {
			expect(within(detail).queryByRole("status")).toBeNull();
			expectMetric(detail, "课程大纲", "2");
			expectMetric(detail, "测验", "0");
			expect(deleteButton.hasAttribute("disabled")).toBe(false);
		});
	});

	it("keeps stats hidden and delete disabled when the newly selected account fails to load", async () => {
		stubStoredAuth();
		const deferredB = createDeferred<UserLearningData>();
		const userLearningData = vi.fn((_token: string, uid: string) => {
			if (uid === studentA.uid) return Promise.resolve(learningDataA);
			return deferredB.promise;
		});
		const adminDataApi = createAdminDataApi({ userLearningData });
		renderDataPage(createAdminApi(), adminDataApi);

		fireEvent.click(screen.getByRole("tab", { name: "学习数据" }));

		const detail = await screen.findByRole("region", { name: "学习数据详情" });
		await waitFor(() => {
			expect(within(detail).getByText("7")).toBeTruthy();
		});

		fireEvent.change(within(detail).getByLabelText("账号"), {
			target: { value: studentB.uid },
		});
		deferredB.reject(new Error("加载学生乙失败"));

		await waitFor(() => {
			expect(screen.getByText("加载学生乙失败")).toBeTruthy();
			expect(within(detail).queryByRole("status")).toBeNull();
			expect(within(detail).queryByText("7")).toBeNull();
			expect(within(detail).getByText("暂无可显示的学习数据")).toBeTruthy();
		});
		expect(
			within(detail)
				.getByRole("button", { name: "清理该账号学习数据" })
				.hasAttribute("disabled"),
		).toBe(true);

		fireEvent.change(within(detail).getByLabelText("账号"), {
			target: { value: studentA.uid },
		});
		await waitFor(() => {
			expect(screen.queryByText("加载学生乙失败")).toBeNull();
			expect(within(detail).getByText("7")).toBeTruthy();
		});
	});

	it("ignores out-of-order responses so account A resolving after account B never overwrites B", async () => {
		stubStoredAuth();
		const deferredA = createDeferred<UserLearningData>();
		const deferredB = createDeferred<UserLearningData>();
		const userLearningData = vi.fn((_token: string, uid: string) =>
			uid === studentA.uid ? deferredA.promise : deferredB.promise,
		);
		const adminDataApi = createAdminDataApi({ userLearningData });
		renderDataPage(createAdminApi(), adminDataApi);

		fireEvent.click(screen.getByRole("tab", { name: "学习数据" }));
		const detail = await screen.findByRole("region", { name: "学习数据详情" });

		await waitFor(() => {
			expect(userLearningData).toHaveBeenCalledWith("token-1", studentA.uid);
		});

		fireEvent.change(within(detail).getByLabelText("账号"), {
			target: { value: studentB.uid },
		});
		await waitFor(() => {
			expect(userLearningData).toHaveBeenCalledWith("token-1", studentB.uid);
		});

		deferredB.resolve(learningDataB);
		await waitFor(() => {
			expectMetric(detail, "课程大纲", "2");
			expectMetric(detail, "测验", "0");
		});

		deferredA.resolve(learningDataA);
		await Promise.resolve();
		await waitFor(() => {
			expect(within(detail).queryByText("7")).toBeNull();
			expectMetric(detail, "课程大纲", "2");
			expectMetric(detail, "测验", "0");
		});
	});

	it("hides metrics and disables delete when returned learning data uid does not match selectedUid", async () => {
		stubStoredAuth();
		const userLearningData = vi.fn((_token: string, uid: string) => {
			if (uid === studentB.uid) return Promise.resolve(learningDataA);
			return Promise.resolve(learningDataA);
		});
		const adminDataApi = createAdminDataApi({ userLearningData });
		renderDataPage(createAdminApi(), adminDataApi);

		fireEvent.click(screen.getByRole("tab", { name: "学习数据" }));
		const detail = await screen.findByRole("region", { name: "学习数据详情" });
		await waitFor(() => {
			expect(within(detail).getByText("7")).toBeTruthy();
		});

		fireEvent.change(within(detail).getByLabelText("账号"), {
			target: { value: studentB.uid },
		});

		await waitFor(() => {
			expect(within(detail).queryByRole("status")).toBeNull();
			expect(within(detail).queryByText("7")).toBeNull();
			expect(within(detail).getByText("暂无可显示的学习数据")).toBeTruthy();
		});
		expect(
			within(detail)
				.getByRole("button", { name: "清理该账号学习数据" })
				.hasAttribute("disabled"),
		).toBe(true);
	});

	it("requires confirmation naming the account before clearing learning data and closes modal on error", async () => {
		stubStoredAuth();
		const deleteUserLearningData = vi
			.fn()
			.mockResolvedValueOnce(undefined)
			.mockRejectedValueOnce(new Error("清理接口异常"));
		const userLearningData = vi.fn((_token: string, uid: string) =>
			Promise.resolve(uid === studentA.uid ? learningDataA : learningDataB),
		);
		const adminDataApi = createAdminDataApi({
			userLearningData,
			deleteUserLearningData,
		});
		renderDataPage(createAdminApi(), adminDataApi);

		fireEvent.click(screen.getByRole("tab", { name: "学习数据" }));
		const detail = await screen.findByRole("region", { name: "学习数据详情" });
		await waitFor(() => {
			expect(within(detail).getByText("7")).toBeTruthy();
		});

		fireEvent.change(within(detail).getByLabelText("账号"), {
			target: { value: studentB.uid },
		});
		await waitFor(() => {
			expect(within(detail).getByText("2")).toBeTruthy();
		});

		expect(
			within(detail).getByText(
				"仅清理该账号的个人学习记录，不会删除人培方案。",
			),
		).toBeTruthy();

		fireEvent.click(
			within(detail).getByRole("button", { name: "清理该账号学习数据" }),
		);
		const dialog = screen.getByRole("dialog", {
			name: `确认清理 ${studentB.username} 的学习数据？`,
		});
		expect(dialog.textContent).toContain(studentB.identifier);
		expect(dialog.textContent).toContain("不会删除人培方案");

		fireEvent.click(within(dialog).getByRole("button", { name: "取消" }));
		expect(deleteUserLearningData).not.toHaveBeenCalled();

		fireEvent.click(
			within(detail).getByRole("button", { name: "清理该账号学习数据" }),
		);
		const confirmDialog = screen.getByRole("dialog", {
			name: `确认清理 ${studentB.username} 的学习数据？`,
		});
		fireEvent.click(
			within(confirmDialog).getByRole("button", { name: "确认清理" }),
		);

		await waitFor(() => {
			expect(deleteUserLearningData).toHaveBeenCalledWith(
				"token-1",
				studentB.uid,
			);
			expect(screen.queryByRole("dialog")).toBeNull();
			expect(within(detail).getByText("暂无可显示的学习数据")).toBeTruthy();
			expect(
				within(detail)
					.getByRole("button", { name: "清理该账号学习数据" })
					.hasAttribute("disabled"),
			).toBe(true);
		});

		fireEvent.change(within(detail).getByLabelText("账号"), {
			target: { value: studentA.uid },
		});
		await waitFor(() => {
			expect(within(detail).getByText("7")).toBeTruthy();
		});

		fireEvent.click(
			within(detail).getByRole("button", { name: "清理该账号学习数据" }),
		);
		const errorDialog = screen.getByRole("dialog", {
			name: `确认清理 ${studentA.username} 的学习数据？`,
		});
		fireEvent.click(
			within(errorDialog).getByRole("button", { name: "确认清理" }),
		);

		await waitFor(() => {
			expect(screen.queryByRole("dialog")).toBeNull();
			expect(document.querySelector(".admin-error")?.textContent).toBe(
				"清理接口异常",
			);
		});
	});

	it("can delete a program without a corresponding account cohort", async () => {
		stubStoredAuth();
		const version = {
			program_id: "orphan",
			updated_at: "2026-06-01T09:00:00.123456",
		};
		const api = createAdminDataApi({
			cohorts: vi.fn().mockResolvedValue([]),
			programs: vi.fn().mockResolvedValue([
				{
					...version,
					school: "南山大学",
					major: "软件工程",
					class_name: "一班/二班",
					admin_name: "admin",
					courses: [],
				},
			]),
		});
		renderDataPage(createAdminApi(), api);
		fireEvent.click(screen.getByRole("tab", { name: "人培方案" }));
		fireEvent.click(await screen.findByRole("button", { name: "删除方案" }));
		const dialog = screen.getByRole("dialog");
		expect(dialog.textContent).toContain("南山大学 / 软件工程 / 一班/二班");
		fireEvent.click(within(dialog).getByRole("button", { name: "确认删除" }));
		await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
		expect(api.deleteProgram).toHaveBeenCalledWith("token-1", version);
	});

	it("requires confirmation naming the cohort before deleting a class program and closes modal on error", async () => {
		stubStoredAuth();
		const deleteProgram = vi
			.fn()
			.mockResolvedValueOnce(undefined)
			.mockRejectedValueOnce(new Error("人培方案删除异常"));
		const adminDataApi = createAdminDataApi({ deleteProgram });
		renderDataPage(createAdminApi(), adminDataApi);

		fireEvent.click(screen.getByRole("tab", { name: "组织班级" }));
		const list = await screen.findByRole("region", { name: "组织班级列表" });
		await waitFor(() => {
			expect(
				within(list)
					.getByRole("button", { name: "删除方案" })
					.hasAttribute("disabled"),
			).toBe(false);
		});

		fireEvent.click(within(list).getByRole("button", { name: "删除方案" }));
		const dialog = screen.getByRole("dialog", { name: "确认删除人培方案？" });
		expect(dialog.textContent).toContain("南山大学 / 软件工程 / 一班");

		fireEvent.click(within(dialog).getByRole("button", { name: "取消" }));
		expect(deleteProgram).not.toHaveBeenCalled();

		fireEvent.click(within(list).getByRole("button", { name: "删除方案" }));
		fireEvent.click(
			within(
				screen.getByRole("dialog", { name: "确认删除人培方案？" }),
			).getByRole("button", { name: "确认删除" }),
		);

		await waitFor(() => {
			expect(deleteProgram).toHaveBeenCalledWith("token-1", {
				program_id: "program-a",
				updated_at: cohortWithProgram.program_updated_at,
			});
			expect(screen.queryByRole("dialog")).toBeNull();
		});

		fireEvent.click(within(list).getByRole("button", { name: "删除方案" }));
		fireEvent.click(
			within(
				screen.getByRole("dialog", { name: "确认删除人培方案？" }),
			).getByRole("button", { name: "确认删除" }),
		);

		await waitFor(() => {
			expect(screen.queryByRole("dialog")).toBeNull();
			expect(document.querySelector(".admin-error")?.textContent).toBe(
				"人培方案删除异常",
			);
		});
	});
});
