import type { CultivationProgram } from "../../../api/adminProgram";
import { ConfirmDialog } from "../../../components/ui/ConfirmDialog";
import type { AuthUser } from "../../../types/auth";

export type DeleteTarget =
	| { type: "single"; account: AuthUser }
	| { type: "batch"; accounts: AuthUser[] };

export type ProgramDeleteTarget = Pick<
	CultivationProgram,
	"school" | "major" | "class_name" | "program_id" | "updated_at"
>;

export type DataDeleteTarget =
	| { type: "learning-data"; account: AuthUser }
	| { type: "program"; program: ProgramDeleteTarget };

export type DeleteConfirmTarget = DeleteTarget | DataDeleteTarget;

interface DeleteConfirmModalProps {
	deleteTarget: DeleteConfirmTarget | null;
	onClose: () => void;
	onConfirm: () => Promise<void>;
	busy: boolean;
}

function getDeleteModalCopy(deleteTarget: DeleteConfirmTarget | null) {
	if (!deleteTarget) {
		return { title: "", description: "", confirmLabel: "确认删除" };
	}
	if (deleteTarget.type === "learning-data") {
		const { username, identifier } = deleteTarget.account;
		return {
			title: `确认清理 ${username} 的学习数据？`,
			description: `将清理账号 ${username}（${identifier}）的个人学习记录，不会删除人培方案。此操作不可撤销。`,
			confirmLabel: "确认清理",
		};
	}
	if (deleteTarget.type === "program") {
		const { school, major, class_name: className } = deleteTarget.program;
		return {
			title: "确认删除人培方案？",
			description: `将删除班级「${school} / ${major} / ${className}」的人培方案，此操作不可撤销。`,
			confirmLabel: "确认删除",
		};
	}
	const count =
		deleteTarget.type === "single" ? 1 : deleteTarget.accounts.length;
	return {
		title: `确认删除 ${count} 个账号？`,
		description: "删除会移除账号及该账号关联的学习数据，此操作不可撤销。",
		confirmLabel: "确认删除",
	};
}

export function DeleteConfirmModal({
	deleteTarget,
	onClose,
	onConfirm,
	busy,
}: DeleteConfirmModalProps) {
	const copy = getDeleteModalCopy(deleteTarget);

	return (
		<ConfirmDialog
			isOpen={Boolean(deleteTarget)}
			title={copy.title}
			description={copy.description}
			confirmLabel={copy.confirmLabel}
			destructive
			busy={busy}
			onConfirm={onConfirm}
			onClose={onClose}
		/>
	);
}
