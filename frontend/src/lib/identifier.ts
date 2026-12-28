import type { AuthMode } from "../types/auth";

const EMAIL_RE = /^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$/;
// Python's \s includes the four ASCII information separators as well as Unicode whitespace.
const pythonSpace = `[\\p{White_Space}${String.fromCodePoint(28, 29, 30, 31)}]`;
const trimPythonSpace = new RegExp(`^${pythonSpace}+|${pythonSpace}+$`, "gu");
const asciiPhone = new RegExp(
	`^1[3-9][0-9]${pythonSpace}?[0-9]{4}${pythonSpace}?[0-9]{4}$`,
	"u",
);
const legacyPhone = new RegExp(
	`^1[3-9]\\p{Decimal_Number}${pythonSpace}?\\p{Decimal_Number}{4}${pythonSpace}?\\p{Decimal_Number}{4}$`,
	"u",
);
const IDENTIFIER_HINT = "请输入有效的邮箱或手机号（11 位中国大陆手机号）";

export function validateIdentifier(
	value: string,
	mode: AuthMode,
): string | null {
	const trimmed = value.replace(trimPythonSpace, "");
	if (!trimmed) return null;
	if (
		EMAIL_RE.test(trimmed) ||
		asciiPhone.test(trimmed) ||
		(mode === "login" && legacyPhone.test(trimmed))
	)
		return null;
	return IDENTIFIER_HINT;
}
