import { ChevronRight, Database, Trash2 } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
	type AdminAccountApi,
	adminApi as defaultAdminApi,
} from "../../api/admin";
import {
	type DataCohort,
	type DataOverview,
	adminDataApi as defaultAdminDataApi,
	type UserLearningData,
} from "../../api/adminData";
import type { CultivationProgram } from "../../api/adminProgram";
import { Button } from "../../components/ui/Button";
import { Tabs } from "../../components/ui/Tabs";
import { useAuth } from "../../contexts/AuthContext";
import type { AuthUser } from "../../types/auth";
import {
	type DataDeleteTarget,
	DeleteConfirmModal,
	type ProgramDeleteTarget,
} from "./components/DeleteConfirmModal";
import "./admin.css";

type DataTab = "overview" | "cohorts" | "programs" | "learning" | "sessions";

interface AdminDataPageProps {
	adminApi?: AdminAccountApi;
	adminDataApi?: typeof defaultAdminDataApi;
}

const tabs: { value: DataTab; label: string }[] = [
	{ value: "overview", label: "概览" },
	{ value: "cohorts", label: "组织班级" },
	{ value: "programs", label: "人培方案" },
	{ value: "learning", label: "学习数据" },
	{ value: "sessions", label: "会话数据" },
];

function matchesCohortText(
	text: string,
	school: string,
	major: string,
	className: string,
) {
	if (!text) return true;
	return (
		school.includes(text) || major.includes(text) || className.includes(text)
	);
}

function dataCount(
	data: UserLearningData | null,
	key: keyof Omit<UserLearningData, "user" | "profile">,
) {
	return data?.[key].length ?? 0;
}

export function AdminDataPage({
	adminApi = defaultAdminApi,
	adminDataApi = defaultAdminDataApi,
}: AdminDataPageProps) {
	const { token } = useAuth();
	const [activeTab, setActiveTab] = useState<DataTab>("overview");
	const [overview, setOverview] = useState<DataOverview | null>(null);
	const [cohorts, setCohorts] = useState<DataCohort[]>([]);
	const [programs, setPrograms] = useState<CultivationProgram[]>([]);
	const [accounts, setAccounts] = useState<AuthUser[]>([]);
	const [selectedUid, setSelectedUid] = useState("");
	const [learningData, setLearningData] = useState<UserLearningData | null>(
		null,
	);
	const [learningLoading, setLearningLoading] = useState(false);
	const [deleteTarget, setDeleteTarget] = useState<DataDeleteTarget | null>(
		null,
	);
	const [query, setQuery] = useState("");
	const [busy, setBusy] = useState(false);
	const [error, setError] = useState<string | null>(null);
	const learningRequestIdRef = useRef(0);

	const loadData = useCallback(async () => {
		if (!token) return;
		setBusy(true);
		setError(null);
		try {
			const [nextOverview, nextCohorts, nextPrograms, nextAccounts] =
				await Promise.all([
					adminDataApi.overview(token),
					adminDataApi.cohorts(token),
					adminDataApi.programs(token),
					adminApi.listAccounts(token),
				]);
			setOverview(nextOverview);
			setCohorts(nextCohorts);
			setPrograms(nextPrograms);
			setAccounts(nextAccounts);
			setSelectedUid((current) => current || nextAccounts[0]?.uid || "");
		} catch (dataError) {
			setError(
				dataError instanceof Error ? dataError.message : "数据管理加载失败",
			);
		} finally {
			setBusy(false);
		}
	}, [adminApi, adminDataApi, token]);

	useEffect(() => {
		void loadData();
	}, [loadData]);

	useEffect(() => {
		if (!token || !selectedUid) {
			learningRequestIdRef.current += 1;
			setLearningData(null);
			setLearningLoading(false);
			return;
		}
		const requestId = ++learningRequestIdRef.current;
		setLearningData(null);
		setError(null);
		setLearningLoading(true);
		adminDataApi
			.userLearningData(token, selectedUid)
			.then((data) => {
				if (requestId !== learningRequestIdRef.current) return;
				setLearningData(data);
				setLearningLoading(false);
			})
			.catch((dataError) => {
				if (requestId !== learningRequestIdRef.current) return;
				setLearningData(null);
				setError(
					dataError instanceof Error ? dataError.message : "学习数据加载失败",
				);
				setLearningLoading(false);
			});
		return () => {
			learningRequestIdRef.current += 1;
		};
	}, [adminDataApi, selectedUid, token]);

	const filteredCohorts = useMemo(() => {
		const text = query.trim();
		return cohorts.filter((cohort) =>
			matchesCohortText(text, cohort.school, cohort.major, cohort.class_name),
		);
	}, [cohorts, query]);

	const filteredPrograms = useMemo(() => {
		const text = query.trim();
		return programs.filter(
			(program) =>
				matchesCohortText(
					text,
					program.school,
					program.major,
					program.class_name,
				) || program.admin_name.includes(text),
		);
	}, [programs, query]);

	const selectedAccount =
		accounts.find((account) => account.uid === selectedUid) ?? null;

	const hasFreshLearningData =
		!learningLoading &&
		Boolean(selectedUid) &&
		learningData?.user.uid === selectedUid;

	const handleSelectUid = (uid: string) => {
		learningRequestIdRef.current += 1;
		setSelectedUid(uid);
		setLearningData(null);
		setError(null);
		setLearningLoading(Boolean(token && uid));
		setDeleteTarget((current) =>
			current?.type === "learning-data" ? null : current,
		);
	};

	const deleteSelectedLearningData = async (account: AuthUser) => {
		if (!token || !hasFreshLearningData || account.uid !== selectedUid) {
			setDeleteTarget(null);
			return;
		}
		setBusy(true);
		setError(null);
		learningRequestIdRef.current += 1;
		try {
			await adminDataApi.deleteUserLearningData(token, account.uid);
			learningRequestIdRef.current += 1;
			setLearningData(null);
			setLearningLoading(false);
			await loadData();
		} catch (dataError) {
			setError(
				dataError instanceof Error ? dataError.message : "学习数据清理失败",
			);
		} finally {
			setDeleteTarget(null);
			setBusy(false);
		}
	};

	const deleteProgram = async (program: ProgramDeleteTarget) => {
		if (!token) return;
		setBusy(true);
		setError(null);
		try {
			await adminDataApi.deleteProgram(token, {
				program_id: program.program_id,
				updated_at: program.updated_at,
			});
			await loadData();
		} catch (dataError) {
			setError(
				dataError instanceof Error ? dataError.message : "人培方案删除失败",
			);
		} finally {
			setDeleteTarget(null);
			setBusy(false);
		}
	};

	const confirmDelete = async () => {
		if (!deleteTarget) return;
		if (deleteTarget.type === "learning-data") {
			await deleteSelectedLearningData(deleteTarget.account);
			return;
		}
		if (deleteTarget.type === "program") {
			await deleteProgram(deleteTarget.program);
		}
	};

	return (
		<>
			<header className="page-header">
				<div className="page-header-title">
					<h1 id="admin-data-title">数据管理</h1>
					<p>
						查看系统里的账号、班级、人培方案和学生学习记录，按班级排查或清理数据。
					</p>
				</div>
				<div className="page-header-actions">
					<Button
						variant="secondary"
						icon={<Database aria-hidden="true" />}
						onClick={() => void loadData()}
						disabled={busy}
					>
						刷新数据
					</Button>
				</div>
			</header>

			<Tabs
				className="admin-page-tabs"
				ariaLabel="数据管理分类"
				items={tabs}
				value={activeTab}
				onChange={setActiveTab}
			/>

			{activeTab !== "overview" ? (
				<label className="admin-data-search">
					<span>筛选</span>
					<input
						value={query}
						onChange={(event) => setQuery(event.target.value)}
						placeholder="输入学校、专业、班级或教师"
					/>
				</label>
			) : null}

			{error ? <p className="admin-error">{error}</p> : null}

			{activeTab === "overview" ? (
				<OverviewPanel overview={overview} onOpen={setActiveTab} />
			) : null}
			{activeTab === "cohorts" ? (
				<CohortPanel
					cohorts={filteredCohorts}
					busy={busy}
					onDeleteProgram={(cohort) => {
						if (cohort.program_id && cohort.program_updated_at)
							setDeleteTarget({
								type: "program",
								program: {
									...cohort,
									program_id: cohort.program_id,
									updated_at: cohort.program_updated_at,
								},
							});
					}}
				/>
			) : null}
			{activeTab === "programs" ? (
				<ProgramPanel
					programs={filteredPrograms}
					busy={busy}
					onDeleteProgram={(program) =>
						setDeleteTarget({ type: "program", program })
					}
				/>
			) : null}
			{activeTab === "learning" || activeTab === "sessions" ? (
				<LearningDataPanel
					accounts={accounts}
					selectedUid={selectedUid}
					selectedAccount={selectedAccount}
					learningData={learningData}
					learningLoading={learningLoading}
					hasFreshLearningData={hasFreshLearningData}
					mode={activeTab}
					busy={busy}
					onSelect={handleSelectUid}
					onDelete={() => {
						if (!selectedAccount || !hasFreshLearningData) return;
						setDeleteTarget({
							type: "learning-data",
							account: selectedAccount,
						});
					}}
				/>
			) : null}

			<DeleteConfirmModal
				deleteTarget={deleteTarget}
				onClose={() => setDeleteTarget(null)}
				onConfirm={confirmDelete}
				busy={busy}
			/>
		</>
	);
}

function OverviewPanel({
	overview,
	onOpen,
}: {
	overview: DataOverview | null;
	onOpen(tab: DataTab): void;
}) {
	const navigate = useNavigate();
	const learningCount = overview
		? Object.values(overview.learning_data).reduce(
				(total, value) => total + value,
				0,
			)
		: 0;
	const accountCount = overview
		? Object.values(overview.accounts).reduce(
				(total, value) => total + value,
				0,
			)
		: 0;
	const items: {
		label: string;
		value: number;
		desc: string;
		action: string;
		onClick(): void;
	}[] = [
		{
			label: "账号",
			value: accountCount,
			desc: "学生与管理员账号总数",
			action: "去账号管理",
			onClick: () => navigate("/admin/accounts"),
		},
		{
			label: "组织班级",
			value: overview?.cohorts ?? 0,
			desc: "按学校 · 专业 · 班级归组的学生",
			action: "查看班级",
			onClick: () => onOpen("cohorts"),
		},
		{
			label: "人培方案",
			value: overview?.programs ?? 0,
			desc: "已发布到班级的课程方案",
			action: "查看方案",
			onClick: () => onOpen("programs"),
		},
		{
			label: "学习数据",
			value: learningCount,
			desc: "学生的画像、路径、大纲与测验记录",
			action: "查看学习数据",
			onClick: () => onOpen("learning"),
		},
	];
	return (
		<section className="admin-data-overview" aria-label="数据概览">
			{items.map((item) => (
				<button
					key={item.label}
					type="button"
					className="admin-data-overview-item"
					onClick={item.onClick}
				>
					<span>{item.label}</span>
					<strong>{item.value}</strong>
					<small>{item.desc}</small>
					<em>
						{item.action}
						<ChevronRight aria-hidden="true" size={14} />
					</em>
				</button>
			))}
		</section>
	);
}

function CohortPanel({
	cohorts,
	busy,
	onDeleteProgram,
}: {
	cohorts: DataCohort[];
	busy: boolean;
	onDeleteProgram(cohort: DataCohort): void;
}) {
	return (
		<section className="data-table admin-data-table" aria-label="组织班级列表">
			<div className="data-table-row admin-data-row data-table-head">
				<span>学校</span>
				<span>专业</span>
				<span>班级</span>
				<span>学生</span>
				<span>管理员</span>
				<span>方案</span>
				<span>操作</span>
			</div>
			{cohorts.map((cohort) => (
				<div
					className="data-table-row admin-data-row"
					key={`${cohort.school}-${cohort.major}-${cohort.class_name}`}
				>
					<span>{cohort.school}</span>
					<span>{cohort.major}</span>
					<span>{cohort.class_name}</span>
					<span>{cohort.student_count}</span>
					<span>{cohort.admin_count}</span>
					<span>
						{cohort.has_program
							? (cohort.program_admin_name ?? "已发布")
							: "暂无"}
					</span>
					<Button
						variant="danger"
						size="sm"
						disabled={busy || !cohort.program_id || !cohort.program_updated_at}
						onClick={() => onDeleteProgram(cohort)}
					>
						删除方案
					</Button>
				</div>
			))}
		</section>
	);
}

function ProgramPanel({
	programs,
	busy,
	onDeleteProgram,
}: {
	programs: CultivationProgram[];
	busy: boolean;
	onDeleteProgram(program: CultivationProgram): void;
}) {
	return (
		<section className="data-table admin-data-table" aria-label="人培方案列表">
			<div className="data-table-row admin-data-row data-table-head">
				<span>学校</span>
				<span>专业</span>
				<span>班级</span>
				<span>发布人</span>
				<span>课程数</span>
				<span>发布时间</span>
				<span>操作</span>
			</div>
			{programs.map((program) => (
				<div className="data-table-row admin-data-row" key={program.program_id}>
					<span>{program.school}</span>
					<span>{program.major}</span>
					<span>{program.class_name}</span>
					<span>{program.admin_name}</span>
					<span>{program.courses.length}</span>
					<span>
						{program.published_at
							? new Date(program.published_at).toLocaleString("zh-CN")
							: "未发布"}
					</span>
					<Button
						variant="danger"
						size="sm"
						disabled={busy}
						onClick={() => onDeleteProgram(program)}
					>
						删除方案
					</Button>
				</div>
			))}
		</section>
	);
}

function LearningDataPanel({
	accounts,
	selectedUid,
	selectedAccount,
	learningData,
	learningLoading,
	hasFreshLearningData,
	mode,
	busy,
	onSelect,
	onDelete,
}: {
	accounts: AuthUser[];
	selectedUid: string;
	selectedAccount: AuthUser | null;
	learningData: UserLearningData | null;
	learningLoading: boolean;
	hasFreshLearningData: boolean;
	mode: "learning" | "sessions";
	busy: boolean;
	onSelect(uid: string): void;
	onDelete(): void;
}) {
	return (
		<section
			className="admin-data-detail"
			aria-label={mode === "learning" ? "学习数据详情" : "会话数据详情"}
		>
			<label>
				<span>账号</span>
				<select
					value={selectedUid}
					onChange={(event) => onSelect(event.target.value)}
				>
					{accounts.map((account) => (
						<option key={account.uid} value={account.uid}>
							{account.username} / {account.identifier}
						</option>
					))}
				</select>
			</label>
			{selectedAccount ? (
				<div className="admin-data-user-card">
					<strong>{selectedAccount.username}</strong>
					<span>
						{selectedAccount.school} / {selectedAccount.major} /{" "}
						{selectedAccount.class_name}
					</span>
				</div>
			) : null}
			{learningLoading ? (
				<p className="admin-empty" role="status">
					正在加载学习数据…
				</p>
			) : !hasFreshLearningData ? (
				<p className="admin-empty">暂无可显示的学习数据</p>
			) : mode === "learning" ? (
				<div className="admin-data-metrics">
					<article>
						<span>画像</span>
						<strong>{learningData?.profile ? 1 : 0}</strong>
					</article>
					<article>
						<span>学习路径</span>
						<strong>{dataCount(learningData, "year_learning_paths")}</strong>
					</article>
					<article>
						<span>课程大纲</span>
						<strong>{dataCount(learningData, "course_outlines")}</strong>
					</article>
					<article>
						<span>测验</span>
						<strong>{dataCount(learningData, "chapter_quizzes")}</strong>
					</article>
					<article>
						<span>进度</span>
						<strong>{dataCount(learningData, "chapter_progress")}</strong>
					</article>
					<article>
						<span>资源质量</span>
						<strong>{dataCount(learningData, "resource_quality")}</strong>
					</article>
				</div>
			) : (
				<div className="admin-data-metrics">
					<article>
						<span>会话</span>
						<strong>{dataCount(learningData, "conversation_sessions")}</strong>
					</article>
				</div>
			)}
			<p className="admin-data-hint">
				仅清理该账号的个人学习记录，不会删除人培方案。
			</p>
			<Button
				variant="danger"
				icon={<Trash2 aria-hidden="true" />}
				onClick={onDelete}
				disabled={busy || !hasFreshLearningData || !selectedAccount}
			>
				清理该账号学习数据
			</Button>
		</section>
	);
}
