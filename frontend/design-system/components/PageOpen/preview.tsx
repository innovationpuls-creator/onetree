// @card group="动效" page height=800 subtitle="从列表进课程，再进测验：页面从按下的那一处长出来，再缩回那一处"
import { Button, closePage, openPage, StatusBadge } from "onetree";
import { useState } from "react";
import { flushSync } from "react-dom";

const COURSES = [
	{
		id: "math",
		name: "高等数学",
		note: "第 3 章　极限与连续",
		lead: "还剩一次测验，这一章就学完了。",
		tone: "accent",
		state: "正在学",
		chapters: ["第 1 章　集合与映射", "第 2 章　函数", "第 3 章　极限与连续"],
	},
	{
		id: "physics",
		name: "大学物理",
		note: "第 1 章　质点运动",
		lead: "从一个会动的点开始，学位置、速度和加速度。",
		tone: "neutral",
		state: "未开始",
		chapters: ["第 1 章　质点运动", "第 2 章　牛顿定律", "第 3 章　功和能"],
	},
	{
		id: "code",
		name: "程序设计",
		note: "12 章都学完了",
		lead: "每一章都可以再看，测验也可以重做。",
		tone: "success",
		state: "学完了",
		chapters: ["第 10 章　文件", "第 11 章　排序", "第 12 章　递归"],
	},
] as const;
type Course = (typeof COURSES)[number];
const OPTIONS = ["左极限存在", "右极限存在", "左右极限相等", "函数值为 0"];

function List({ onOpen }: { onOpen: (c: Course, row: HTMLElement) => void }) {
	return (
		<main className="page" data-light>
			<h1 className="h2" tabIndex={-1}>
				我的课程
			</h1>
			<div className="list">
				{COURSES.map((c) => (
					<button
						key={c.id}
						type="button"
						data-course={c.id}
						className="list-row open-row"
						onClick={(e) => onOpen(c, e.currentTarget)}
					>
						<span>
							<b>{c.name}</b>
							<small className="pv-note">{c.note}</small>
						</span>
						<StatusBadge tone={c.tone}>{c.state}</StatusBadge>
					</button>
				))}
			</div>
		</main>
	);
}

function Detail({
	course,
	onBack,
	onQuiz,
}: {
	course: Course;
	onBack: () => void;
	onQuiz: (button: HTMLElement) => void;
}) {
	return (
		<main className="page" data-light="left">
			<div>
				<Button variant="ghost" size="sm" onClick={onBack}>
					返回课程
				</Button>
			</div>
			<header className="open-head">
				<h1 className="h1" tabIndex={-1}>
					{course.name}
				</h1>
				<p>{course.lead}</p>
				<Button data-quiz="" onClick={(e) => onQuiz(e.currentTarget)}>
					章节测验
				</Button>
			</header>
			<div className="list">
				{course.chapters.map((name) => (
					<p key={name} className="list-row">
						{name}
					</p>
				))}
			</div>
		</main>
	);
}

function Quiz({ onBack }: { onBack: () => void }) {
	return (
		<main className="field" data-full>
			<div className="field-body">
				<p>第 1 题，共 1 题</p>
				<h1 className="quiz-title" tabIndex={-1}>
					极限存在，还需要哪一条？
				</h1>
				<fieldset className="quiz-options" aria-label="选一个答案">
					{OPTIONS.map((text) => (
						<label key={text} className="quiz-option">
							<input type="radio" name="open-quiz" />
							{text}
						</label>
					))}
				</fieldset>
				<div className="actions">
					<Button variant="secondary" onClick={onBack}>
						先不做
					</Button>
				</div>
			</div>
			<ol className="field-path" aria-label="题目">
				<li data-at="9">
					<button
						type="button"
						className="field-stop"
						aria-current="step"
						aria-label="第 1 题，没答"
					>
						1
					</button>
				</li>
			</ol>
		</main>
	);
}

export default function Preview() {
	const [course, setCourse] = useState<Course | null>(null);
	const [quiz, setQuiz] = useState(false);
	const rowOf = (id: string) =>
		document.querySelector<HTMLElement>(`main [data-course="${id}"]`);
	const back = (id: string) =>
		closePage({
			to: () => rowOf(id),
			title: () => rowOf(id)?.querySelector("b"),
			swap: () => flushSync(() => setCourse(null)),
		});
	if (course && quiz)
		return (
			<Quiz
				onBack={() =>
					closePage({
						to: () => document.querySelector("main [data-quiz]"),
						swap: () => flushSync(() => setQuiz(false)),
					})
				}
			/>
		);
	if (course)
		return (
			<Detail
				course={course}
				onBack={() => back(course.id)}
				onQuiz={(button) =>
					openPage({
						from: button,
						swap: () => flushSync(() => setQuiz(true)),
					})
				}
			/>
		);
	return (
		<List
			onOpen={(c, row) =>
				openPage({
					from: row,
					title: row.querySelector("b"),
					swap: () => flushSync(() => setCourse(c)),
				})
			}
		/>
	);
}
