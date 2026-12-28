import type { BranchCourseNode } from "../types/branch";
import {
	API_BASE_URL,
	authenticatedFetch,
	notifyAuthInvalidFromError,
	readApiError,
} from "./http";

export interface CultivationProgram {
	program_id: string;
	admin_uid: string;
	admin_name: string;
	admin_identifier: string;
	school: string;
	major: string;
	class_name: string;
	courses: BranchCourseNode[];
	published_at: string | null;
	updated_at: string;
}

export type ProgramVersion = Pick<
	CultivationProgram,
	"program_id" | "updated_at"
>;

export interface ProgramScopePayload {
	school: string;
	major: string;
	className: string;
}

function programBody(
	courses: BranchCourseNode[],
	scope?: ProgramScopePayload,
	expectedVersion?: ProgramVersion,
) {
	return {
		courses,
		school: scope?.school,
		major: scope?.major,
		class_name: scope?.className,
		expected_version: expectedVersion,
	};
}

async function requestProgram<TResponse>(
	token: string,
	path: string,
	init: RequestInit = {},
): Promise<TResponse> {
	const response = await authenticatedFetch(`${API_BASE_URL}${path}`, {
		...init,
		headers: {
			...(init.body ? { "Content-Type": "application/json" } : {}),
			Authorization: `Bearer ${token}`,
			...init.headers,
		},
	});

	if (!response.ok) {
		const error = await readApiError(response);
		notifyAuthInvalidFromError(response, error);
		throw new Error(
			(typeof error?.detail === "string" ? error.detail : null) ??
				"人培方案操作失败",
		);
	}

	return (await response.json()) as TResponse;
}

export const adminProgramApi = {
	getProgram(token: string, programId?: string) {
		return requestProgram<CultivationProgram | null>(
			token,
			programId
				? `/api/admin/program?${new URLSearchParams({ program_id: programId })}`
				: "/api/admin/program",
		);
	},
	saveProgram(
		token: string,
		courses: BranchCourseNode[],
		scope?: ProgramScopePayload,
		expectedVersion?: ProgramVersion,
	) {
		return requestProgram<CultivationProgram>(token, "/api/admin/program", {
			method: "PUT",
			body: JSON.stringify(programBody(courses, scope, expectedVersion)),
		});
	},
	publishProgram(
		token: string,
		courses: BranchCourseNode[],
		scope?: ProgramScopePayload,
		expectedVersion?: ProgramVersion,
	) {
		return requestProgram<CultivationProgram>(
			token,
			"/api/admin/program/publish",
			{
				method: "POST",
				body: JSON.stringify(programBody(courses, scope, expectedVersion)),
			},
		);
	},
	getMatchedProgram(token: string) {
		return requestProgram<CultivationProgram | null>(
			token,
			"/api/student/matched-program",
		);
	},
};
