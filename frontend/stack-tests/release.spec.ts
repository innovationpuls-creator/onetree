import { execFileSync } from "node:child_process";
import { expect, test } from "@playwright/test";

test("浏览器通过生产路由访问后端、网关和当前 worker", async ({
	page,
	request,
}) => {
	await page.goto("/");
	await expect(page.locator("#root")).not.toBeEmpty();
	const health = await page.evaluate(async () =>
		Promise.all(
			["/api/health/deep", "/api/ai/health/ready"].map(async (path) =>
				(await fetch(path)).json(),
			),
		),
	);
	expect(health[0].knowledge_base_worker).toBe("connected");
	expect(health[1].backend).toBe("connected");
	const scope = {
		school: "测试大学",
		major: "计算机",
		class_name: `联调${Date.now()}`,
	};
	const student = await request.post("/api/auth/register", {
		data: {
			...scope,
			username: "浏览器学生",
			identifier: `stack${Date.now()}@example.test`,
			password: "fixture-password",
			confirm_password: "fixture-password",
		},
	});
	expect(student.ok(), await student.text()).toBeTruthy();
	const admin = await request.post("/api/auth/login", {
		data: { account: "stack-admin@example.test", password: "fixture-password" },
	});
	expect(admin.ok()).toBeTruthy();
	const publish = await request.post("/api/admin/program/publish", {
		headers: { Authorization: `Bearer ${(await admin.json()).access_token}` },
		data: {
			...scope,
			courses: [
				{
					course_node_id: "program_course_1",
					course_or_chapter_theme: "基础课程",
					course_goal: "验证",
					status: "locked",
					has_outline: false,
					time_arrangement: { semester_scope: "2", duration: "48学时/3学分" },
				},
			],
		},
	});
	expect(publish.ok(), await publish.text()).toBeTruthy();
	expect((await publish.json()).class_name).toBe(scope.class_name);
});

test("Pages 子路径构建内的测验助教完成一轮对话", async ({ page }) => {
	await page.goto("http://127.0.0.1:4173/onetree/");
	await expect(page.locator("#root")).not.toBeEmpty();
	const frames = await page.evaluate(async () =>
		(
			await fetch("/api/forest/ai/stream", {
				method: "POST",
				body: JSON.stringify({ message: "请提示" }),
			})
		).text(),
	);
	expect(frames).toContain("event: forest_ai_text_chunk");
	expect(frames).toContain("event: forest_ai_completed");
});

test("首次准入、上传、worker 整理与教材发布", async ({ request, page }) => {
	test.setTimeout(60000);
	const login = await request.post("/api/auth/login", {
		data: { account: "stack-admin@example.test", password: "fixture-password" },
	});
	const headers = {
		Authorization: `Bearer ${(await login.json()).access_token}`,
	};
	const base = "/api/admin/knowledge-base";
	const source_id = `fixture-${Date.now()}`;
	const create = await request.post(`${base}/sources`, {
		headers,
		data: {
			source_id,
			name: "测试来源",
			status: "enabled",
			download_status: "verified",
			parse_status: "supported",
			license_review_status: "approved",
			human_review_status: "reviewed",
		},
	});
	expect(create.status()).toBe(201);
	const file = execFileSync("uv", [
		"--directory",
		"../backend",
		"run",
		"python",
		"-c",
		[
			"from tests.test_knowledge_base_api import uploaded_docx_bytes",
			"from pathlib import Path",
			"from tempfile import TemporaryDirectory",
			"import sys",
			"with TemporaryDirectory() as d: sys.stdout.buffer.write(uploaded_docx_bytes(Path(d)))",
		].join("\n"),
	]);
	const response = await request.post(`${base}/uploads`, {
		headers,
		multipart: {
			source_id,
			title: `教材联调${Date.now()}`,
			file: {
				name: "test.docx",
				mimeType:
					"application/vnd.openxmlformats-officedocument.wordprocessingml.document",
				buffer: file,
			},
		},
	});
	expect(response.status(), await response.text()).toBe(201);
	const { job, textbook } = await response.json();
	await expect
		.poll(
			async () =>
				(
					await (
						await request.get(`${base}/ingestion-jobs/${job.job_id}`, {
							headers,
						})
					).json()
				).status,
			{ timeout: 20000 },
		)
		.toBe("completed");
	const books = await (
		await request.get(`${base}/textbooks`, { headers })
	).json();
	const book = books.find(
		(item: { textbook_id: string }) =>
			item.textbook_id === textbook.textbook_id,
	);
	const endpoint = `${base}/textbooks/${book.textbook_id}`;
	const published = await request.post(`${endpoint}/publish`, {
		headers,
		params: { expected_revision: book.content_revision },
	});
	expect(published.status(), await published.text()).toBe(200);
	let current = await published.json();
	expect(current.student_availability_status).toBe("published");
	await page.goto("/login");
	await page.locator('input[name="account"]').fill("stack-admin@example.test");
	await page.getByLabel("密码", { exact: true }).fill("fixture-password");
	await page.locator('button[type="submit"]').click();
	await expect(page).toHaveURL(/\/admin\/programs/);
	for (const width of [375, 1440]) {
		await page.setViewportSize({ width, height: 900 });
		await page.goto("/admin/knowledge-base");
		await page.getByRole("tab", { name: "教材库浏览" }).click();
		await page
			.getByRole("button", { name: `选中教材《${current.title}》` })
			.click();
		const publishButton = page.getByRole("button", { name: "发布当前教材" });
		await expect(publishButton).toBeEnabled();
		expect(
			await page.evaluate(() => document.documentElement.scrollWidth),
		).toBeLessThanOrEqual(width);
		// A separate administrator changes the revision after this preview.
		const changed = await request.post(`${endpoint}/unpublish`, {
			headers,
			params: { expected_revision: current.content_revision },
		});
		expect(changed.status(), await changed.text()).toBe(200);
		await publishButton.click();
		await expect(page.getByText(/教材内容已变化/)).toBeVisible();
		await expect(publishButton).toBeDisabled();
		await page.getByRole("button", { name: "刷新知识库" }).click();
		await expect(publishButton).toBeEnabled();
		const refreshed = page.waitForResponse((r) =>
			r.url().includes(`${endpoint}/publish?`),
		);
		await publishButton.click();
		const response = await refreshed;
		expect(response.status(), await response.text()).toBe(200);
		current = await response.json();
		expect(current.student_availability_status).toBe("published");
	}
});
