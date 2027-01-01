import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { AUTH_INVALID_EVENT } from "../../api/http";
import { actionStore } from "../../lib/ai-action";
import { captureAuthGeneration } from "../../lib/authGeneration";
import { presenceStore } from "../../lib/presence";
import { seedAuth } from "../../test/modelConfigHarness";
import { AuthProvider, useAuth } from "../AuthContext";

const KEY = "mutiagent-auth";
let signOut = () => {};
let signIn: ReturnType<typeof useAuth>["login"] = () => {};

function Probe() {
	const { user, token, logout, login } = useAuth();
	signIn = login;
	signOut = logout;
	return <p>{user ? `${user.uid} ${token} ${user.username}` : "未登录"}</p>;
}

/** 另一个标签页登录：只改共用的存储，本标签页不知道。 */
function signInElsewhere(uid: string, token: string) {
	const stored = JSON.parse(localStorage.getItem(KEY) ?? "{}");
	localStorage.setItem(
		KEY,
		JSON.stringify({ token, user: { ...stored.user, uid } }),
	);
}
const storedToken = () =>
	JSON.parse(localStorage.getItem(KEY) ?? "null")?.token ?? null;
const expire = () =>
	act(() => {
		window.dispatchEvent(
			new CustomEvent(AUTH_INVALID_EVENT, { detail: captureAuthGeneration() }),
		);
	});
const fireStorage = (
	key: string | null,
	newValue: string | null,
	storageArea?: Storage | null,
) =>
	act(() => {
		const event = new StorageEvent("storage", { key, newValue });
		if (storageArea !== undefined) {
			Object.defineProperty(event, "storageArea", { value: storageArea });
		}
		window.dispatchEvent(event);
	});
const storedAuthWith = (
	overrides: { uid?: string; token?: string; username?: string } = {},
) => {
	const stored = JSON.parse(localStorage.getItem(KEY) ?? "{}");
	return JSON.stringify({
		token: overrides.token ?? stored.token,
		user: {
			...stored.user,
			...(overrides.uid !== undefined ? { uid: overrides.uid } : {}),
			...(overrides.username !== undefined
				? { username: overrides.username }
				: {}),
		},
	});
};

let mine = "";
let rendered!: ReturnType<typeof render>;
beforeEach(() => {
	seedAuth("student");
	mine = storedToken();
	rendered = render(
		<AuthProvider>
			<Probe />
		</AuthProvider>,
	);
	expect(screen.getByText(new RegExp(`^uid-student ${mine} `))).toBeTruthy();
});
afterEach(() => {
	cleanup();
	vi.restoreAllMocks();
	vi.unstubAllGlobals();
});

it("存储里还是本标签页的登录：失效时退出并删掉", () => {
	expire();
	expect(screen.getByText("未登录")).toBeTruthy();
	expect(storedToken()).toBeNull();
});

it("同一账号在别的标签页重新登录过：接着用新的登录；新的也失效才退出", () => {
	signInElsewhere("uid-student", "token-new");
	expire();
	expect(screen.getByText(/^uid-student token-new /)).toBeTruthy();
	expect(storedToken()).toBe("token-new");
	expire();
	expect(screen.getByText("未登录")).toBeTruthy();
	expect(storedToken()).toBeNull();
});

it("别的标签页换了账号：本标签页退出，不接手也不删对方的登录", () => {
	signInElsewhere("uid-other", "token-other");
	expire();
	expect(screen.getByText("未登录")).toBeTruthy();
	expect(storedToken()).toBe("token-other");
});

it("主动登出不删别的账号的登录", () => {
	signInElsewhere("uid-other", "token-other");
	act(() => signOut());
	expect(screen.getByText("未登录")).toBeTruthy();
	expect(storedToken()).toBe("token-other");
});

it("主动登出会删掉同一账号较新的登录，刷新后不会又登录回来", () => {
	signInElsewhere("uid-student", "token-new");
	act(() => signOut());
	expect(storedToken()).toBeNull();
});

it("别的标签页登出（storage newValue=null）：清空状态、中止旧认证世代并结束会话", () => {
	const previousSignal = captureAuthGeneration();
	const clearSpy = vi.spyOn(actionStore, "clear");
	const resetSpy = vi.spyOn(presenceStore, "reset");

	fireStorage(KEY, null, localStorage);

	expect(screen.getByText("未登录")).toBeTruthy();
	expect(previousSignal.aborted).toBe(true);
	expect(clearSpy).toHaveBeenCalledTimes(1);
	expect(resetSpy).toHaveBeenCalledTimes(1);
});

it("别的标签页切换成其他账号：更新登录态、中止旧认证世代并结束旧会话", () => {
	const previousSignal = captureAuthGeneration();
	const clearSpy = vi.spyOn(actionStore, "clear");
	const resetSpy = vi.spyOn(presenceStore, "reset");

	fireStorage(
		KEY,
		storedAuthWith({
			uid: "uid-other",
			token: "token-other",
			username: "小红",
		}),
	);

	expect(screen.getByText("uid-other token-other 小红")).toBeTruthy();
	expect(previousSignal.aborted).toBe(true);
	expect(captureAuthGeneration("token-other").aborted).toBe(false);
	expect(captureAuthGeneration(mine).aborted).toBe(true);
	expect(clearSpy).toHaveBeenCalledTimes(1);
	expect(resetSpy).toHaveBeenCalledTimes(1);
});

it("同一账号在别的标签页更新 token：平滑切换并更新世代，不误触发结束会话", () => {
	const previousSignal = captureAuthGeneration();
	const clearSpy = vi.spyOn(actionStore, "clear");
	const resetSpy = vi.spyOn(presenceStore, "reset");

	fireStorage(KEY, storedAuthWith({ token: "token-refreshed" }));

	expect(screen.getByText(/^uid-student token-refreshed /)).toBeTruthy();
	expect(previousSignal.aborted).toBe(true);
	expect(captureAuthGeneration("token-refreshed").aborted).toBe(false);
	expect(clearSpy).not.toHaveBeenCalled();
	expect(resetSpy).not.toHaveBeenCalled();
});

it("同一账号在别的标签页仅更新资料：更新 user，不中止世代也不结束会话", () => {
	const previousSignal = captureAuthGeneration();
	const clearSpy = vi.spyOn(actionStore, "clear");
	const resetSpy = vi.spyOn(presenceStore, "reset");

	fireStorage(KEY, storedAuthWith({ username: "新昵称" }));

	expect(screen.getByText(`uid-student ${mine} 新昵称`)).toBeTruthy();
	expect(previousSignal.aborted).toBe(false);
	expect(clearSpy).not.toHaveBeenCalled();
	expect(resetSpy).not.toHaveBeenCalled();
});

it("忽略无关 key 或非 localStorage 的 storage 事件", () => {
	const previousSignal = captureAuthGeneration();
	const clearSpy = vi.spyOn(actionStore, "clear");

	fireStorage("other-key", null);
	fireStorage(KEY, null, sessionStorage);

	expect(screen.getByText(new RegExp(`^uid-student ${mine} `))).toBeTruthy();
	expect(previousSignal.aborted).toBe(false);
	expect(clearSpy).not.toHaveBeenCalled();
});

it("损坏的 JSON 或缺少凭证字段时安全登出而不抛错", () => {
	const previousSignal = captureAuthGeneration();
	const clearSpy = vi.spyOn(actionStore, "clear");
	const resetSpy = vi.spyOn(presenceStore, "reset");

	expect(() => fireStorage(KEY, "{not-valid-json")).not.toThrow();
	expect(screen.getByText("未登录")).toBeTruthy();
	expect(previousSignal.aborted).toBe(true);
	expect(clearSpy).toHaveBeenCalledTimes(1);
	expect(resetSpy).toHaveBeenCalledTimes(1);
});

it("卸载时移除 storage 事件监听", () => {
	const removeSpy = vi.spyOn(window, "removeEventListener");
	const clearSpy = vi.spyOn(actionStore, "clear");
	const previousSignal = captureAuthGeneration();

	rendered.unmount();

	expect(removeSpy).toHaveBeenCalledWith("storage", expect.any(Function));
	fireStorage(KEY, null, localStorage);
	expect(previousSignal.aborted).toBe(false);
	expect(clearSpy).not.toHaveBeenCalled();
});

it("clears the active session even when storage refuses removal", () => {
	const alert = vi.spyOn(window, "alert").mockImplementation(() => {});
	vi.spyOn(localStorage, "removeItem").mockImplementation(() => {
		throw new Error("blocked");
	});
	act(() => signOut());
	expect(screen.getByText("未登录")).toBeTruthy();
	expect(alert).toHaveBeenCalled();
});

it("keeps a consistent in-memory login when storage refuses writes", () => {
	const saved = JSON.parse(localStorage.getItem(KEY) ?? "{}");
	const alert = vi.spyOn(window, "alert").mockImplementation(() => {});
	vi.spyOn(localStorage, "setItem").mockImplementation(() => {
		throw new Error("blocked");
	});
	act(() =>
		signIn({
			user: { ...saved.user, uid: "other" },
			access_token: "new",
			token_type: "bearer",
			authType: "password",
		}),
	);
	expect(screen.getByText(/^other new /)).toBeTruthy();
	expect(alert).toHaveBeenCalled();
});
