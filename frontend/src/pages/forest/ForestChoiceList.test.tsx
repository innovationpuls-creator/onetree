import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { ForestQuizQuestion } from "../../types/forest";
import { ForestChoiceList } from "./ForestChoiceList";

afterEach(cleanup);
it("sends the selected case-sensitive option ID without rewriting it", () => {
	const update = vi.fn();
	const question = {
		question_id: "q1",
		type: "single_choice",
		prompt: "选择",
		options: [
			{ option_id: "a:1", text: "小写" },
			{ option_id: "A:1", text: "大写" },
		],
	} as ForestQuizQuestion;
	render(
		<ForestChoiceList
			question={question}
			selectedAnswer="a:1"
			onUpdateAnswer={update}
		/>,
	);
	expect(
		(screen.getByRole("radio", { name: "小写" }) as HTMLInputElement).checked,
	).toBe(true);
	expect(
		(screen.getByRole("radio", { name: "大写" }) as HTMLInputElement).checked,
	).toBe(false);
	fireEvent.click(screen.getByRole("radio", { name: "大写" }));
	expect(update).toHaveBeenCalledWith("q1", "A:1");
});
