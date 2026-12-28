import { describe, expect, it } from "vitest";
import { validateIdentifier } from "./identifier";

describe("identifier validation", () => {
	it("permits historical Unicode decimal numbers only at login", () => {
		for (const value of [
			"13８１２３４５６７８",
			"13８ １２３４ ５６７８",
			"13٨١٢٣٤٥٦٧٨",
		]) {
			expect(validateIdentifier(value, "login")).toBeNull();
			expect(validateIdentifier(value, "register")).not.toBeNull();
		}
	});
	it("preserves valid spaces and follows Python whitespace matching", () => {
		for (const value of [
			"138 1234 5678",
			`138${String.fromCodePoint(0x85)}1234 5678`,
			`138${String.fromCodePoint(28)}1234 5678`,
		]) {
			expect(validateIdentifier(value, "login")).toBeNull();
			expect(validateIdentifier(value, "register")).toBeNull();
		}
		expect(validateIdentifier("138\ufeff1234 5678", "login")).not.toBeNull();
	});
});
