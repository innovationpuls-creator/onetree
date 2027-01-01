import { type FormEvent, useState } from "react";
import {
	type KnowledgeBaseSourceConfirmResponse,
	type KnowledgeSource,
	saveKnowledgeSource,
	uploadKnowledgeTextbook,
} from "../../api/knowledgeBase";
import { Button } from "../../components/ui/Button";

const blank = (): KnowledgeSource => ({
	source_id: "",
	name: "",
	base_url: "",
	status: "enabled",
	source_kind: "",
	download_requirement: "",
	ai_search_requirement: "",
	download_status: "unverified",
	parse_status: "unverified",
	license_review_status: "unreviewed",
	human_review_status: "unreviewed",
});

export function KnowledgeSourceManager({
	token,
	sources,
	onRefresh,
	onUploaded,
}: {
	token: string;
	sources: KnowledgeSource[];
	onRefresh: () => Promise<void>;
	onUploaded: (result: KnowledgeBaseSourceConfirmResponse) => Promise<void>;
}) {
	const [source, setSource] = useState<KnowledgeSource>(blank);
	const [editing, setEditing] = useState(false);
	const [sourceId, setSourceId] = useState("");
	const [title, setTitle] = useState("");
	const [language, setLanguage] = useState("zh");
	const [file, setFile] = useState<File | null>(null);
	const [busy, setBusy] = useState(false);
	const [message, setMessage] = useState("");
	const admitted = sources.filter(
		(s) =>
			s.status === "enabled" &&
			s.download_status === "verified" &&
			s.parse_status === "supported" &&
			s.license_review_status === "approved" &&
			s.human_review_status === "reviewed",
	);
	const save = async (event: FormEvent) => {
		event.preventDefault();
		setBusy(true);
		setMessage("");
		try {
			await saveKnowledgeSource(token, source, editing);
			setEditing(true);
			await onRefresh();
			setMessage("来源已保存。");
		} catch (error) {
			setMessage(error instanceof Error ? error.message : "保存失败，请重试。");
		} finally {
			setBusy(false);
		}
	};
	const upload = async (event: FormEvent) => {
		event.preventDefault();
		if (!file || !sourceId || !title.trim()) return;
		if (!/\.(pdf|docx)$/i.test(file.name) || file.size > 100 * 1024 * 1024) {
			setMessage("请选择不超过 100 MB 的 PDF 或 DOCX 文件。");
			return;
		}
		setBusy(true);
		setMessage("正在上传教材，请稍候。");
		try {
			const result = await uploadKnowledgeTextbook(
				token,
				sourceId,
				title.trim(),
				file,
				language,
			);
			await onRefresh();
			setMessage(`上传成功，正在等待整理任务 ${result.job.job_id}。`);
			await onUploaded(result);
			setMessage("教材整理完成，可在教材库查看。");
		} catch (error) {
			setMessage(error instanceof Error ? error.message : "上传失败，请重试。");
		} finally {
			setBusy(false);
		}
	};
	return (
		<details>
			<summary>管理教材来源与上传文件</summary>
			<p>
				新增来源后，请核实下载、解析、许可和人工审核状态；全部通过后才能用于导入教材。
			</p>
			<label>
				选择来源{" "}
				<select
					value={editing ? source.source_id : ""}
					onChange={(e) => {
						const found = sources.find((s) => s.source_id === e.target.value);
						setSource(found ? { ...found } : blank());
						setEditing(Boolean(found));
					}}
				>
					<option value="">新增来源</option>
					{sources.map((s) => (
						<option key={s.source_id} value={s.source_id}>
							{s.name}（{s.source_id}）
						</option>
					))}
				</select>
			</label>
			<form onSubmit={save}>
				<label>
					来源编号{" "}
					<input
						required
						maxLength={64}
						disabled={editing || busy}
						value={source.source_id}
						onChange={(e) =>
							setSource({ ...source, source_id: e.target.value })
						}
					/>
				</label>
				<label>
					来源名称{" "}
					<input
						required
						maxLength={256}
						disabled={busy}
						value={source.name}
						onChange={(e) => setSource({ ...source, name: e.target.value })}
					/>
				</label>
				<label>
					来源网址{" "}
					<input
						maxLength={1024}
						disabled={busy}
						value={source.base_url}
						onChange={(e) => setSource({ ...source, base_url: e.target.value })}
					/>
				</label>
				<label>
					来源类型{" "}
					<input
						maxLength={64}
						disabled={busy}
						value={source.source_kind}
						onChange={(e) =>
							setSource({ ...source, source_kind: e.target.value })
						}
					/>
				</label>
				<label>
					下载要求{" "}
					<textarea
						disabled={busy}
						value={source.download_requirement}
						onChange={(e) =>
							setSource({ ...source, download_requirement: e.target.value })
						}
					/>
				</label>
				<label>
					AI 搜索要求{" "}
					<textarea
						disabled={busy}
						value={source.ai_search_requirement}
						onChange={(e) =>
							setSource({ ...source, ai_search_requirement: e.target.value })
						}
					/>
				</label>
				{(
					[
						[
							"status",
							"启用状态",
							[
								["enabled", "启用"],
								["disabled", "停用"],
							],
						],
						[
							"download_status",
							"下载检查",
							[
								["unverified", "未验证"],
								["verified", "通过"],
								["failed", "失败"],
							],
						],
						[
							"parse_status",
							"解析检查",
							[
								["unverified", "未验证"],
								["supported", "支持"],
								["failed", "失败"],
							],
						],
						[
							"license_review_status",
							"许可审核",
							[
								["unreviewed", "未审核"],
								["approved", "通过"],
								["rejected", "拒绝"],
							],
						],
						[
							"human_review_status",
							"人工审核",
							[
								["unreviewed", "未审核"],
								["reviewed", "已审核"],
							],
						],
					] as const
				).map(([key, label, options]) => (
					<label key={key}>
						{label}
						<select
							disabled={busy}
							value={source[key]}
							onChange={(e) => setSource({ ...source, [key]: e.target.value })}
						>
							{options.map(([value, text]) => (
								<option key={value} value={value}>
									{text}
								</option>
							))}
						</select>
					</label>
				))}
				<Button disabled={busy} type="submit">
					保存来源
				</Button>
			</form>
			<form onSubmit={upload}>
				<h3>上传本地教材</h3>
				<p>支持 PDF、DOCX，最大 100 MB。上传失败后可保留文件并重试。</p>
				<label>
					已准入来源{" "}
					<select
						required
						value={sourceId}
						disabled={busy}
						onChange={(e) => setSourceId(e.target.value)}
					>
						<option value="">请选择</option>
						{admitted.map((s) => (
							<option value={s.source_id} key={s.source_id}>
								{s.name}
							</option>
						))}
					</select>
				</label>
				{!admitted.length && <p>请先创建来源并完成全部审核。</p>}
				<label>
					教材名称{" "}
					<input
						required
						maxLength={256}
						value={title}
						disabled={busy}
						onChange={(e) => setTitle(e.target.value)}
					/>
				</label>
				<label>
					教材原文语言
					<select
						value={language}
						disabled={busy}
						onChange={(event) => setLanguage(event.target.value)}
					>
						<option value="zh">中文</option>
						<option value="en">英文（保留原文）</option>
					</select>
				</label>
				<label>
					教材文件{" "}
					<input
						type="file"
						accept=".pdf,.docx"
						required
						disabled={busy}
						onChange={(e) => setFile(e.target.files?.[0] ?? null)}
					/>
				</label>
				<Button type="submit" disabled={busy || !admitted.length}>
					上传教材
				</Button>
			</form>
			{busy && <progress aria-label="操作进行中" />}
			{message && <p role="status">{message}</p>}
		</details>
	);
}
