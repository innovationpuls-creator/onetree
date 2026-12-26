import { ForestSubmissionError } from "../../api/forest";
import { modelErrorInfo } from "../../components/models/ModelGuidanceCard";

export type SubmitFailureOutcome =
	| "clear_pending"
	| "invalidate"
	| "keep_locked"
	| "confirm";

/**
 * Classifies a failed quiz submission attempt against backend/gateway contracts:
 * - `clear_pending`: definitely rejected before `persist_submission` and after
 *   `existing_submission` returned none (400/422/428, plus 4xx model guidance
 *   such as 401 MODEL_OAUTH_EXPIRED). Safe to clear `pending` and unlock editing.
 * - `invalidate`: quiz/chapter context is no longer valid (403 chapter locked,
 *   404 quiz missing, 409 version/context/idempotency conflict). Preserve the
 *   draft in IndexedDB and show the reload UX.
 * - `keep_locked`: session/account auth rejected before `existing_submission`
 *   (401 AUTH_INVALID, 403 ACCOUNT_DISABLED). Keep `pending` locked so return
 *   after re-authentication confirms whether an earlier attempt committed; skip
 *   an immediate doomed recovery request.
 * - `confirm`: ambiguous outcome (network error, stream dropped without `done`,
 *   408/429, 5xx, unknown error). Keep `pending` locked and confirm via GET.
 */
export function classifySubmitFailure(error: unknown): SubmitFailureOutcome {
	if (!(error instanceof ForestSubmissionError)) return "confirm";
	const guidance = modelErrorInfo(error);
	if (guidance && error.status >= 400 && error.status < 500) {
		return "clear_pending";
	}
	if (error.errorCode === "ACCOUNT_DISABLED" || error.status === 401) {
		return "keep_locked";
	}
	if (isInvalidSubmissionError(error)) return "invalidate";
	if ([400, 422, 428].includes(error.status)) return "clear_pending";
	return "confirm";
}

export function isInvalidSubmissionError(error: unknown): boolean {
	return (
		error instanceof ForestSubmissionError &&
		error.errorCode !== "ACCOUNT_DISABLED" &&
		[403, 404, 409].includes(error.status)
	);
}
