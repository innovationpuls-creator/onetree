import { fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { expect, it, vi } from "vitest";
import { AdminLayout } from "./AdminLayout";

const auth = vi.hoisted(() => ({ uid: "admin-a" }));
vi.mock("../../contexts/AuthContext", () => ({
	useAuth: () => ({ user: { uid: auth.uid, username: auth.uid } }),
}));

function AccountForm() {
	const [password, setPassword] = useState("");
	return (
		<input
			aria-label="密码"
			value={password}
			onChange={(event) => setPassword(event.target.value)}
		/>
	);
}

it("clears account forms when another administrator signs in", () => {
	const view = render(
		<MemoryRouter initialEntries={["/admin/accounts"]}>
			<Routes>
				<Route path="/admin" element={<AdminLayout />}>
					<Route path="accounts" element={<AccountForm />} />
				</Route>
			</Routes>
		</MemoryRouter>,
	);
	fireEvent.change(screen.getByLabelText("密码"), {
		target: { value: "secret-a" },
	});
	auth.uid = "admin-b";
	view.rerender(
		<MemoryRouter initialEntries={["/admin/accounts"]}>
			<Routes>
				<Route path="/admin" element={<AdminLayout />}>
					<Route path="accounts" element={<AccountForm />} />
				</Route>
			</Routes>
		</MemoryRouter>,
	);
	expect((screen.getByLabelText("密码") as HTMLInputElement).value).toBe("");
});
