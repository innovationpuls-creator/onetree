import {
	act,
	cleanup,
	fireEvent,
	render,
	screen,
} from "@testing-library/react";
import React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AuthUser } from "../../types/auth";
import type { BranchCourseNode } from "../../types/branch";
import { AdminProgramsPage } from "./AdminProgramsPage";

const adminProgramApiMocks = vi.hoisted(() => ({
	getProgram: vi.fn(),
	publishProgram: vi.fn(),
}));

const adminDataApiMocks = vi.hoisted(() => ({
	programs: vi.fn(),
}));

const authMocks = vi.hoisted(() => ({
	logout: vi.fn(),
	user: {
		uid: "admin-1",
		username: "测试管理员",
		identifier: "admin@example.com",
		role: "admin",
		school: "南山大学",
		major: "软件工程",
		class_name: "一班",
		provider: "password",
		is_active: true,
		created_at: "2026-06-02T00:00:00Z",
		last_login_at: null,
	} as AuthUser,
}));

vi.mock("../../contexts/AuthContext", () => ({
	useAuth: () => ({
		token: "test-token",
		isAuthReady: true,
		user: authMocks.user,
		login: vi.fn(),
		logout: authMocks.logout,
	}),
}));

vi.mock("../../api/adminProgram", () => ({
	adminProgramApi: {
		getProgram: adminProgramApiMocks.getProgram,
		publishProgram: adminProgramApiMocks.publishProgram,
	},
}));

vi.mock("../../api/adminData", () => ({
	adminDataApi: {
		programs: adminDataApiMocks.programs,
	},
}));

vi.mock("../../components/graph/OrganicCanvas", () => ({
	OrganicCanvas: () => <div data-testid="organic-canvas" />,
}));

vi.mock("framer-motion", async () => {
	const actual =
		await vi.importActual<typeof import("framer-motion")>("framer-motion");

	const createMockComponent = (tag: string) => {
		const Component = React.forwardRef<
			HTMLElement,
			React.HTMLAttributes<HTMLElement>
		>(({ children, ...props }, ref) => {
			const { transition, animate, exit, initial, ...cleanProps } =
				props as Record<string, unknown>;
			return React.createElement(tag, { ...cleanProps, ref }, children);
		});
		Component.displayName = `mock-${tag}`;
		return Component;
	};

	return {
		...actual,
		motion: {
			main: createMockComponent("main"),
			div: createMockComponent("div"),
			section: createMockComponent("section"),
			p: createMockComponent("p"),
			header: createMockComponent("header"),
			aside: createMockComponent("aside"),
			footer: createMockComponent("footer"),
			span: actual.motion.span,
			button: actual.motion.button,
		},
		AnimatePresence: ({ children }: { children: React.ReactNode }) => (
			<>{children}</>
		),
		useReducedMotion: () => false,
	};
});

class ResizeObserverMock {
	observe() {}
	unobserve() {}
	disconnect() {}
}

const flushProgramLoad = async () => {
	await act(async () => {
		await new Promise((resolve) => setTimeout(resolve, 0));
	});
};

describe("AdminProgramsPage manual editing and JSON import/export", () => {
	beforeEach(() => {
		vi.stubGlobal("ResizeObserver", ResizeObserverMock);
		vi.clearAllMocks();
		adminProgramApiMocks.getProgram.mockReset();
		adminProgramApiMocks.publishProgram.mockReset();
		adminDataApiMocks.programs.mockReset();
		adminDataApiMocks.programs.mockResolvedValue([]);
	});

	afterEach(() => {
		cleanup();
		vi.unstubAllGlobals();
	});

	it("shows manual creation and JSON import actions when no program exists", async () => {
		adminProgramApiMocks.getProgram.mockResolvedValue(null);

		render(<AdminProgramsPage />);
		await flushProgramLoad();

		expect(screen.getByText("创建或导入培养方案")).toBeTruthy();
		expect(screen.getByRole("button", { name: "手动添加课程" })).toBeTruthy();
		expect(screen.getByRole("button", { name: "导入 JSON" })).toBeTruthy();
		expect(screen.getByRole("button", { name: "下载 JSON 模板" })).toBeTruthy();
		expect(screen.queryByText(/PDF, DOCX/i)).toBeNull();
	});

	it("imports real courses from a valid JSON file without mock fixtures", async () => {
		adminProgramApiMocks.getProgram.mockResolvedValue(null);

		render(<AdminProgramsPage />);
		await flushProgramLoad();

		const input = screen.getByTestId("json-file-input") as HTMLInputElement;
		const jsonPayload = JSON.stringify([
			{
				course_node_id: "net_101",
				course_or_chapter_theme: "计算机网络原理",
				course_goal: "掌握分层网络协议栈与路由原理",
				time_arrangement: { semester_scope: "4", duration: "48学时/3学分" },
				key_points: ["TCP 拥塞控制", "OSPF 路由"],
			},
		]);
		const jsonFile = new File([jsonPayload], "curriculum.json", {
			type: "application/json",
		});

		await act(async () => {
			fireEvent.change(input, { target: { files: [jsonFile] } });
		});

		expect(await screen.findByText("大纲对齐编辑")).toBeTruthy();
		expect(screen.getByText("计算机网络原理")).toBeTruthy();
		expect(screen.queryByText("高等数学 I")).toBeNull();
	});

	it("rejects non-JSON files with explicit error state", async () => {
		adminProgramApiMocks.getProgram.mockResolvedValue(null);

		render(<AdminProgramsPage />);
		await flushProgramLoad();

		const input = screen.getByTestId("json-file-input");
		const invalidFile = new File(["pdf bytes"], "syllabus.pdf", {
			type: "application/pdf",
		});

		await act(async () => {
			fireEvent.change(input, { target: { files: [invalidFile] } });
		});

		expect(screen.getByText("JSON 导入失败")).toBeTruthy();
		expect(screen.getByText(/仅支持导入 \.json 格式/)).toBeTruthy();

		await act(async () => {
			fireEvent.click(screen.getByRole("button", { name: "返回" }));
		});

		expect(screen.getByText("创建或导入培养方案")).toBeTruthy();
	});

	it("rejects malformed JSON schema cleanly", async () => {
		adminProgramApiMocks.getProgram.mockResolvedValue(null);

		render(<AdminProgramsPage />);
		await flushProgramLoad();

		const input = screen.getByTestId("json-file-input");
		const invalidJsonFile = new File(
			[JSON.stringify([{ course_goal: "missing id and theme" }])],
			"bad.json",
			{ type: "application/json" },
		);

		await act(async () => {
			fireEvent.change(input, { target: { files: [invalidJsonFile] } });
		});

		expect(await screen.findByText("JSON 导入失败")).toBeTruthy();
		expect(
			screen.getByText(
				/缺少必填字段 course_node_id 或 course_or_chapter_theme/,
			),
		).toBeTruthy();
	});

	it("allows manual course creation, editing, deletion, and publishing via API", async () => {
		adminProgramApiMocks.getProgram.mockResolvedValue(null);
		const version = {
			program_id: "program-1",
			updated_at: "2026-06-02T00:00:00.999999",
		};
		adminProgramApiMocks.publishProgram
			.mockResolvedValueOnce({
				...version,
				school: "南山大学",
				major: "软件工程",
				class_name: "一班",
			})
			.mockRejectedValueOnce(new Error("培养方案已变更或删除，请刷新后重试"));

		render(<AdminProgramsPage />);
		await flushProgramLoad();

		await act(async () => {
			fireEvent.click(screen.getByRole("button", { name: "手动添加课程" }));
		});

		expect(screen.getByText("编辑课程大纲")).toBeTruthy();
		await act(async () => {
			fireEvent.change(screen.getByLabelText("课程名称"), {
				target: { value: "编译原理实战" },
			});
		});

		await act(async () => {
			fireEvent.click(screen.getByLabelText("关闭课程大纲抽屉"));
		});

		expect(screen.getByText("编译原理实战")).toBeTruthy();

		await act(async () => {
			fireEvent.click(screen.getByRole("button", { name: "保存并发布" }));
		});

		expect(adminProgramApiMocks.publishProgram).toHaveBeenCalledWith(
			"test-token",
			[
				expect.objectContaining({
					course_node_id: "course_1",
					course_or_chapter_theme: "编译原理实战",
					is_custom: true,
				}),
			],
			{ school: "南山大学", major: "软件工程", className: "一班" },
			undefined,
		);
		expect(screen.getByText("人培方案已成功发布并对齐！")).toBeTruthy();
		await act(async () => {
			fireEvent.click(screen.getByRole("button", { name: "保存并发布" }));
		});
		expect(adminProgramApiMocks.publishProgram.mock.calls[1][3]).toEqual(
			version,
		);
		expect(screen.getByText("培养方案已变更或删除，请刷新后重试")).toBeTruthy();
		expect(screen.getByText("编译原理实战")).toBeTruthy();
	});

	it("exports loaded program courses as JSON", async () => {
		const mockSavedCourses: BranchCourseNode[] = [
			{
				course_node_id: "ds_101",
				course_or_chapter_theme: "高级数据结构",
				course_goal: "掌握高级红黑树及图算法",
				status: "locked",
				has_outline: false,
				is_custom: true,
				time_arrangement: { semester_scope: "4", duration: "48学时" },
			},
		];
		adminProgramApiMocks.getProgram.mockResolvedValue({
			program_id: "program-123",
			admin_uid: "admin-1",
			admin_name: "测试管理员",
			admin_identifier: "admin@example.com",
			school: "南山大学",
			major: "软件工程",
			class_name: "一班",
			courses: mockSavedCourses,
			published_at: "2026-06-15T10:00:00Z",
			updated_at: "2026-06-15T10:00:00Z",
		});

		const createObjectUrlMock = vi.fn(() => "blob:program");
		const revokeObjectUrlMock = vi.fn();
		vi.stubGlobal("URL", {
			createObjectURL: createObjectUrlMock,
			revokeObjectURL: revokeObjectUrlMock,
		});
		const clickSpy = vi
			.spyOn(HTMLAnchorElement.prototype, "click")
			.mockImplementation(() => {});

		render(<AdminProgramsPage />);
		await flushProgramLoad();

		expect(screen.getByText("高级数据结构")).toBeTruthy();
		await act(async () => {
			fireEvent.click(screen.getByRole("button", { name: "导出 JSON" }));
		});

		expect(createObjectUrlMock).toHaveBeenCalled();
		expect(clickSpy).toHaveBeenCalled();
		expect(revokeObjectUrlMock).toHaveBeenCalledWith("blob:program");
	});

	it("shows toast warning when attempting to publish with incomplete scope fields", async () => {
		adminProgramApiMocks.getProgram.mockResolvedValue({
			program_id: "program-1",
			admin_uid: "admin-1",
			admin_name: "测试管理员",
			admin_identifier: "admin@example.com",
			school: "南山大学",
			major: "软件工程",
			class_name: "",
			courses: [
				{
					course_node_id: "math_1",
					course_or_chapter_theme: "高等数学 I",
					course_goal: "掌握微积分",
					status: "locked",
					has_outline: false,
					is_custom: true,
					time_arrangement: { semester_scope: "1", duration: "64学时/4学分" },
				},
			],
			published_at: "2026-06-15T10:00:00Z",
			updated_at: "2026-06-15T10:00:00Z",
		});

		render(<AdminProgramsPage />);
		await flushProgramLoad();

		await act(async () => {
			fireEvent.click(screen.getByRole("button", { name: "保存并发布" }));
		});

		expect(
			screen.getByText("请填写学校、专业、班级；这些值必须和学生账号完全一致"),
		).toBeTruthy();
		expect(adminProgramApiMocks.publishProgram).not.toHaveBeenCalled();
	});

	it("renders SVG bar charts when switching to the graph tab", async () => {
		adminProgramApiMocks.getProgram.mockResolvedValue({
			program_id: "program-1",
			admin_uid: "admin-1",
			admin_name: "测试管理员",
			admin_identifier: "admin@example.com",
			school: "南山大学",
			major: "软件工程",
			class_name: "一班",
			courses: [
				{
					course_node_id: "math_1",
					course_or_chapter_theme: "高等数学 I",
					course_goal: "掌握微积分",
					status: "locked",
					has_outline: false,
					is_custom: true,
					time_arrangement: { semester_scope: "1", duration: "64学时/4学分" },
				},
			],
			published_at: "2026-06-15T10:00:00Z",
			updated_at: "2026-06-15T10:00:00Z",
		});

		render(<AdminProgramsPage />);
		await flushProgramLoad();

		await act(async () => {
			fireEvent.click(screen.getByRole("tab", { name: "方案依赖图谱" }));
		});

		expect(screen.getByRole("heading", { name: "方案依赖图谱" })).toBeTruthy();
		expect(screen.getByText("学期学分分布")).toBeTruthy();
		expect(screen.getByText("学期课时分布")).toBeTruthy();
	});

	it("loads the chosen existing scope, ignores late responses and retains unsaved edits", async () => {
		const course = (name: string) => ({
			course_node_id: "course_1",
			course_or_chapter_theme: name,
			course_goal: "",
			status: "locked",
			has_outline: false,
			is_custom: true,
			time_arrangement: { semester_scope: "1", duration: "" },
		});
		const program = (id: string, className: string, name: string) => ({
			program_id: id,
			updated_at: "2026-06-02T00:00:00.123456",
			admin_uid: "admin-1",
			school: "南山大学",
			major: "软件工程",
			class_name: className,
			courses: [course(name)],
		});
		const a = program("a", "一班", "甲课程");
		const b = program("b", "二班", "乙课程");
		const c = program("c", "三班", "丙课程");
		let resolveB: (value: typeof b) => void = () => {};
		const pendingB = new Promise<typeof b>((resolve) => {
			resolveB = resolve;
		});
		adminDataApiMocks.programs.mockResolvedValue([a, b, c]);
		adminProgramApiMocks.getProgram.mockImplementation((_token, id) => {
			if (id === "b") return pendingB;
			if (id === "c") return Promise.resolve(c);
			return Promise.resolve(a);
		});
		render(<AdminProgramsPage />);
		await screen.findByText("甲课程");
		fireEvent.click(screen.getByText("甲课程"));
		fireEvent.change(screen.getByLabelText("课程名称"), {
			target: { value: "甲的未保存修改" },
		});
		fireEvent.click(screen.getByLabelText("关闭课程大纲抽屉"));
		fireEvent.click(screen.getByRole("button", { name: "修改" }));
		fireEvent.click(screen.getByRole("button", { name: "展开班级选项" }));
		fireEvent.click(screen.getByRole("option", { name: "二班" }));
		expect(screen.getByRole("status").textContent).toContain("正在加载");
		expect(screen.queryByRole("button", { name: "保存并发布" })).toBeNull();
		fireEvent.click(screen.getByRole("button", { name: "展开班级选项" }));
		fireEvent.click(screen.getByRole("option", { name: "三班" }));
		await screen.findByText("丙课程");
		await act(async () => {
			resolveB(b);
			await pendingB;
		});
		expect(screen.queryByText("乙课程")).toBeNull();
		expect(screen.getByText("丙课程")).toBeTruthy();
		fireEvent.click(screen.getByRole("button", { name: "展开班级选项" }));
		fireEvent.click(screen.getByRole("option", { name: "一班" }));
		await screen.findByText("甲的未保存修改");
		adminProgramApiMocks.publishProgram.mockResolvedValueOnce(a);
		await act(async () => {
			fireEvent.click(screen.getByRole("button", { name: "保存并发布" }));
		});
		expect(adminProgramApiMocks.publishProgram.mock.calls[0][3]).toEqual({
			program_id: a.program_id,
			updated_at: a.updated_at,
		});
		expect(adminProgramApiMocks.getProgram).toHaveBeenCalledWith(
			"test-token",
			"b",
		);
		expect(adminProgramApiMocks.getProgram).toHaveBeenCalledWith(
			"test-token",
			"c",
		);
	});

	it("does not expose scope or editing controls until the initial request completes", async () => {
		let finish: (value: null) => void = () => {};
		const initial = new Promise<null>((resolve) => {
			finish = resolve;
		});
		adminDataApiMocks.programs.mockResolvedValue([]);
		adminProgramApiMocks.getProgram.mockReturnValue(initial);
		render(<AdminProgramsPage />);
		expect(screen.getByRole("status").textContent).toContain("正在加载");
		expect(screen.queryByText("发布范围")).toBeNull();
		expect(screen.queryByRole("button", { name: "手动添加课程" })).toBeNull();
		await act(async () => {
			finish(null);
			await initial;
		});
		expect(screen.getByText("发布范围")).toBeTruthy();
		expect(screen.getByRole("button", { name: "手动添加课程" })).toBeTruthy();
	});

	it("prevents editing during a switch and retains edits made after cancelling the load", async () => {
		const course = {
			course_node_id: "a",
			course_or_chapter_theme: "原课程",
			course_goal: "",
			status: "locked",
			has_outline: false,
			is_custom: true,
			time_arrangement: { semester_scope: "1", duration: "" },
		};
		const a = {
			program_id: "a",
			admin_uid: "admin-1",
			school: "南山大学",
			major: "软件工程",
			class_name: "一班",
			courses: [course],
		};
		const b = {
			...a,
			program_id: "b",
			class_name: "二班",
			courses: [{ ...course, course_or_chapter_theme: "另一课程" }],
		};
		let finish: (value: typeof b) => void = () => {};
		const pending = new Promise<typeof b>((resolve) => {
			finish = resolve;
		});
		adminDataApiMocks.programs.mockResolvedValue([a, b]);
		adminProgramApiMocks.getProgram.mockImplementation((_token, id) =>
			id === "b" ? pending : Promise.resolve(a),
		);
		render(<AdminProgramsPage />);
		await screen.findByText("原课程");
		fireEvent.click(screen.getByRole("button", { name: "修改" }));
		fireEvent.click(screen.getByRole("button", { name: "展开班级选项" }));
		fireEvent.click(screen.getByRole("option", { name: "二班" }));
		expect(screen.queryByText("原课程")).toBeNull();
		expect(screen.queryByRole("button", { name: "添加课程" })).toBeNull();
		fireEvent.click(screen.getByRole("button", { name: "展开班级选项" }));
		fireEvent.click(screen.getByRole("option", { name: "一班" }));
		fireEvent.click(screen.getByText("原课程"));
		fireEvent.change(screen.getByLabelText("课程名称"), {
			target: { value: "取消后继续编辑" },
		});
		await act(async () => {
			finish(b);
			await pending;
		});
		expect((screen.getByLabelText("课程名称") as HTMLInputElement).value).toBe(
			"取消后继续编辑",
		);
		expect(screen.queryByText("另一课程")).toBeNull();
	});

	it("allows retry after initial loading fails", async () => {
		adminDataApiMocks.programs.mockResolvedValue([]);
		adminProgramApiMocks.getProgram
			.mockRejectedValueOnce(new Error("加载失败"))
			.mockResolvedValueOnce(null);
		render(<AdminProgramsPage />);
		await screen.findByText("加载失败");
		expect(screen.queryByRole("button", { name: "手动添加课程" })).toBeNull();
		fireEvent.click(screen.getByRole("button", { name: "重试加载" }));
		await screen.findByRole("button", { name: "手动添加课程" });
	});
	it("keeps unsaved courses when the same administrator profile refreshes", async () => {
		adminProgramApiMocks.getProgram.mockResolvedValue(null);
		const previous = authMocks.user;
		const view = render(<AdminProgramsPage />);
		try {
			await screen.findByRole("button", { name: "手动添加课程" });
			fireEvent.click(screen.getByRole("button", { name: "手动添加课程" }));
			fireEvent.change(screen.getByLabelText("课程名称"), {
				target: { value: "未保存内容" },
			});
			authMocks.user = { ...previous, username: "更新后的管理员" };
			view.rerender(<AdminProgramsPage />);
			await act(async () => {
				await Promise.resolve();
			});
			expect(
				(screen.getByLabelText("课程名称") as HTMLInputElement).value,
			).toBe("未保存内容");
			expect(adminProgramApiMocks.getProgram).toHaveBeenCalledTimes(1);
		} finally {
			authMocks.user = previous;
		}
	});
});
