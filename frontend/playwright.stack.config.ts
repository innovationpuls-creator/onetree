import { defineConfig } from "@playwright/test";

const database = process.env.ONETREE_STUDENT_E2E_DATABASE_URL;
if (!database || !new URL(database).pathname.endsWith("_test")) {
	throw new Error(
		"ONETREE_STUDENT_E2E_DATABASE_URL 必须指向独立的 *_test 数据库",
	);
}
const environment = {
	KNOWLEDGE_BASE_UPLOAD_DIR: ".codex-artifacts/stack-test-uploads",
	APP_ENV: "development",
	DATABASE_URL: database,
	INTERNAL_API_TOKEN: "isolated-stack-token",
	JWT_SECRET: "isolated-stack-jwt-key",
	ADMIN_USERNAME: "测试管理员",
	ADMIN_IDENTIFIER: "stack-admin@example.test",
	ADMIN_PASSWORD: "fixture-password",
	EMBEDDING_BASE_URL: "",
	AI_GATEWAY_URL: "http://127.0.0.1:8100",
	PYTHON_BACKEND_URL: "http://127.0.0.1:8000",
};
const serve = (command: string, url: string) => ({
	command,
	url,
	env: environment,
	reuseExistingServer: false,
	timeout: 90000,
});

export default defineConfig({
	testDir: "./stack-tests",
	workers: 1,
	webServer: [
		serve(
			"cd ../backend && uv run uvicorn app.main:app --host 127.0.0.1 --port 8000",
			"http://127.0.0.1:8000/api/health/ready",
		),
		serve(
			"cd ../backend && uv run python -m app.workers",
			"http://127.0.0.1:8000/api/health/deep",
		),
		serve(
			"cd ../ai-gateway && node dist/server.js",
			"http://127.0.0.1:8100/api/ai/health/ready",
		),
		serve(
			"npm run dev -- --host 127.0.0.1 --port 5173 --strictPort",
			"http://127.0.0.1:5173",
		),
		serve(
			"VITE_BASE_PATH=/onetree/ npx vite preview --host 127.0.0.1 --port 4173 --strictPort",
			"http://127.0.0.1:4173/onetree/",
		),
	],
	use: { baseURL: "http://127.0.0.1:5173" },
});
