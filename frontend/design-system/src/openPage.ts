/**
 * 从按下的那一处长成整页，再缩回那一处：课程从它那一行展开，测验从按钮里长出来。
 * 三层叠着走：旧的一页退在后面，一张纸从那一处铺开，新的一页透过同一个边界露出来。
 * 标题是带过去的那样东西：从原来的位置和大小走到新页的位置，中间不断开。
 * 进行到一半再反过来，从当时的大小接着走。
 */
import { animate, type MotionValue, motionValue } from "framer-motion";
import { getMotionTier } from "../../src/lib/motion";
import { expectLongFrames } from "../../src/lib/motion/environment";
import { withOwnEnter } from "../../src/lib/motion/stage";
import { springTokens } from "../../src/styles/motion-tokens";
import { lastCause } from "./cause";
import { finishWave, plain } from "./wave";

type Find = Element | null | undefined | (() => Element | null | undefined);
const found = (el: Find) =>
	(typeof el === "function" ? el() : el) as HTMLElement | null | undefined;

interface Shared {
	/** 同步换好内容（React 用 flushSync）。 */
	swap: () => void;
	/** 整页的内容，默认是 `<main>`。换页前后各找一次。 */
	page?: () => HTMLElement | null;
}
export interface OpenPageOptions extends Shared {
	/** 从哪里长出来：那一行、那个按钮。默认是刚才按下的控件。 */
	from?: Element;
	/** 那一行里的名称：它会走到新页的标题上。不写就不带。 */
	title?: Element | null;
}
export interface ClosePageOptions extends Shared {
	/** 缩回哪里：换回旧页以后再找那一行。 */
	to: Find;
	/** 那一行里的名称，新页的标题走回它的位置。 */
	title?: Find;
}

interface Box {
	top: number;
	left: number;
	right: number;
	bottom: number;
	round: number;
}
const clamp = (v: number) => Math.min(1, Math.max(0, v));
/** `k` 走过 `from` 到 `to` 这一段时，从 0 到 1。 */
const during = (k: number, from: number, to: number) => {
	const t = clamp((k - from) / (to - from));
	return t * t * (3 - 2 * t);
};
/** 标题走在正文前面：正文显出来时它已经快到了，不叠在一起。 */
const ahead = (k: number) => 1 - (1 - k) ** 2;
const mix = (a: number, b: number, k: number) => a + (b - a) * k;

const boxOf = (el: Element): Box => {
	const r = el.getBoundingClientRect();
	const round = Number.parseFloat(getComputedStyle(el).borderTopLeftRadius);
	return {
		top: r.top,
		left: r.left,
		right: r.right,
		bottom: r.bottom,
		round: Math.min(round || 16, r.height / 2),
	};
};
/** 铺满以后是整个窗口，只让开导航：宽屏在上面，窄屏在下面。 */
function fullBox(page: Element): Box {
	const top = Math.max(0, page.getBoundingClientRect().top + scrollY);
	const nav = document.querySelector(".site-nav")?.getBoundingClientRect();
	return {
		top: Math.min(innerHeight / 3, top),
		left: 0,
		right: innerWidth,
		bottom: nav && nav.top > innerHeight / 2 ? nav.top : innerHeight,
		round: 0,
	};
}
const between = (a: Box, b: Box, k: number): Box => ({
	top: mix(a.top, b.top, k),
	left: mix(a.left, b.left, k),
	right: mix(a.right, b.right, k),
	bottom: mix(a.bottom, b.bottom, k),
	round: Math.max(0, mix(a.round, b.round, k)),
});
/** 把窗口里的一块写成某个元素自己的裁剪。 */
const clipFor = (
	b: Box,
	r: { top: number; left: number; right: number; bottom: number },
) =>
	`inset(${b.top - r.top}px ${r.right - b.right}px ${r.bottom - b.bottom}px ${b.left - r.left}px round ${b.round}px)`;
const windowRect = () => ({
	top: 0,
	left: 0,
	right: innerWidth,
	bottom: innerHeight,
});

function fixed(z: number, style: Partial<CSSStyleDeclaration> = {}) {
	const el = document.createElement("div");
	el.setAttribute("aria-hidden", "true");
	el.className = "ot-open";
	el.inert = true;
	Object.assign(el.style, { zIndex: String(z), ...style });
	return el;
}
/** 整页的一张照片，钉在眼前的位置。滚动区和画布的样子一起带上。 */
function photo(page: HTMLElement, z: number) {
	const r = page.getBoundingClientRect();
	const holder = fixed(z);
	const copy = page.cloneNode(true) as HTMLElement;
	for (const n of [copy, ...copy.querySelectorAll("[id], [name]")]) {
		if (!n.closest("svg")) n.removeAttribute("id");
		n.removeAttribute("name");
	}
	// 照片不再管整页的光，光由新的一页定。
	for (const n of [copy, ...copy.querySelectorAll("[data-light]")])
		n.removeAttribute("data-light");
	Object.assign(copy.style, {
		position: "absolute",
		insetBlockStart: `${r.top}px`,
		insetInlineStart: `${r.left}px`,
		inlineSize: `${r.width}px`,
		blockSize: `${r.height}px`,
		margin: "0",
		maxInlineSize: "none",
	});
	holder.append(copy);
	return { holder, copy, page };
}
function keep({ copy, page }: ReturnType<typeof photo>) {
	for (const a of copy.getAnimations({ subtree: true }))
		if (a.effect?.getComputedTiming().endTime !== Infinity) a.finish();
	const to = copy.querySelectorAll("canvas");
	page.querySelectorAll("canvas").forEach((c, i) => {
		if (c.width && c.height) to[i]?.getContext("2d")?.drawImage(c, 0, 0);
	});
}

/** 纸的影子：贴着纸边走，铺满之前淡掉。 */
function rimOf() {
	const el = fixed(40);
	el.classList.add("ot-rim");
	return {
		el,
		at(b: Box, k: number) {
			el.style.inset = `${b.top}px ${innerWidth - b.right}px ${innerHeight - b.bottom}px ${b.left}px`;
			el.style.borderRadius = `${b.round}px`;
			el.style.opacity = String(during(k, 0, 0.12) - during(k, 0.86, 1));
		},
	};
}

interface Text {
	text: string;
	left: number;
	top: number;
	width: number;
	size: number;
	style: Pick<
		CSSStyleDeclaration,
		"fontFamily" | "fontWeight" | "letterSpacing" | "lineHeight" | "color"
	>;
}
/** 一行字此刻在哪里、多大。 */
function textOf(el: Element): Text {
	const range = document.createRange();
	range.selectNodeContents(el);
	const r = range.getBoundingClientRect();
	const s = getComputedStyle(el);
	const { fontFamily, fontWeight, letterSpacing, lineHeight, color } = s;
	return {
		text: el.textContent ?? "",
		left: r.left,
		top: r.top + r.height / 2,
		width: el.getBoundingClientRect().width,
		size: Number.parseFloat(s.fontSize),
		style: { fontFamily, fontWeight, letterSpacing, lineHeight, color },
	};
}
/** 走在路上的标题：按大的那一头排字，用缩放变小，字形不发虚。 */
function flyer(z: number, small: Text, big: Text) {
	const el = fixed(z);
	const line = document.createElement("span");
	line.textContent = big.text;
	Object.assign(line.style, {
		...big.style,
		fontSize: `${big.size}px`,
		maxInlineSize: `${Math.max(big.width, 1)}px`,
	});
	el.append(line);
	return {
		el,
		at(k: number) {
			const zoom = mix(small.size / big.size, 1, k);
			line.style.transform = `translate(${mix(small.left, big.left, k)}px, ${mix(small.top, big.top, k)}px) scale(${zoom}) translateY(-50%)`;
		},
	};
}

/** 0 是那一处，1 是整页。反过来走时接着当时的位置和速度。 */
let progress: MotionValue<number> | null = null;
let current: { finish: () => void } | null = null;
/** 每打开一层，记下旧页滚到了哪里。 */
const scrolled: number[] = [];

/** 进行到一半就收掉，内容已经换好。 */
export const finishOpen = () => current?.finish();

const mainOf = () => document.querySelector("main");
/** 页面的外层，直接放在 body 里的那个：导航在里面时跟着在纸上面。 */
function layerOf(page: HTMLElement) {
	let el = page;
	while (el.parentElement && el.parentElement !== document.body)
		el = el.parentElement;
	return el;
}
function restyle(el: HTMLElement, style: Record<string, string>) {
	const was = Object.keys(style).map(
		(k) => [k, el.style.getPropertyValue(k)] as const,
	);
	for (const [k, v] of Object.entries(style)) el.style.setProperty(k, v);
	return () => {
		for (const [k, v] of was) el.style.setProperty(k, v);
	};
}
const paper = () => {
	const { backgroundColor, backgroundImage } = getComputedStyle(document.body);
	return { backgroundColor, backgroundImage, backgroundAttachment: "fixed" };
};
const heading = (page: Element) => page.querySelector<HTMLElement>("h1");
function focusOn(el: HTMLElement | null | undefined) {
	if (!el) return;
	if (el.tabIndex < 0 && !el.hasAttribute("tabindex")) el.tabIndex = -1;
	el.focus({ preventScroll: true });
}
const quiet = () => getMotionTier() !== "full" || document.hidden;

/** 走完一趟：`draw` 画出每一刻，`undo` 收拾。返回停下时才兑现的 Promise。 */
function run(
	start: { at: number; speed: number },
	to: 0 | 1,
	draw: (k: number) => void,
	undo: () => void,
) {
	const settled = expectLongFrames();
	const value = motionValue(start.at);
	progress = value;
	draw(start.at);
	value.on("change", draw);
	let done: () => void = () => undefined;
	const ended = new Promise<void>((resolve) => {
		done = resolve;
	});
	const finish = () => {
		if (current !== mine) return;
		current = null;
		progress = null;
		moving.stop();
		removeEventListener("resize", finish);
		undo();
		settled();
		done();
	};
	const mine = { finish };
	current = mine;
	const spring = to === 1 ? springTokens.land : springTokens.settle;
	const moving = animate(value, to, {
		...spring,
		velocity: start.speed,
		restDelta: 0.0008,
		onComplete: finish,
	});
	addEventListener("resize", finish);
	return ended;
}
/** 上一趟走到哪里；收掉它，从那里接着走。 */
function resume(fallback: number) {
	finishWave();
	const at = progress?.get() ?? fallback;
	const speed = progress?.getVelocity() ?? 0;
	current?.finish();
	return { at: clamp(at), speed };
}

/** 从按下的那一处长成新的一页。 */
export async function openPage({
	from,
	title,
	swap,
	page = mainOf,
}: OpenPageOptions) {
	const cause = lastCause()?.el?.closest("a, button, [data-open], li");
	const origin = from ?? cause;
	const old = page();
	scrolled.push(scrollY);
	const change = () => {
		withOwnEnter(swap);
		scrollTo({ top: 0, behavior: "instant" });
		const now = page();
		focusOn(now && heading(now));
	};
	if (!old || !origin?.isConnected || quiet()) {
		current?.finish();
		return plain(change);
	}
	const start = resume(0);
	const small = boxOf(origin);
	const skin = getComputedStyle(origin).backgroundColor;
	const name = title ? textOf(title) : null;
	const under = fixed(39, paper());
	const back = photo(old, 40);
	const rim = rimOf();
	const sheet = fixed(41);
	const tint = fixed(41, { backgroundColor: skin });
	const laid = [under, back.holder, rim.el, sheet, tint];
	document.body.append(...laid);
	keep(back);
	try {
		change();
	} catch (error) {
		for (const el of laid) el.remove();
		throw error;
	}
	Object.assign(sheet.style, paper());
	const now = page();
	const h1 = now && heading(now);
	const fly = name && h1 ? flyer(43, name, textOf(h1)) : null;
	if (fly) document.body.append(fly.el);
	const clean = [
		now && restyle(now, { opacity: "", "clip-path": "" }),
		fly && h1 && restyle(h1, { opacity: "0" }),
	];
	if (now) {
		const layer = layerOf(now);
		const still = getComputedStyle(layer).position === "static";
		clean.push(
			restyle(layer, {
				"z-index": "42",
				...(still ? { position: "relative" } : {}),
			}),
		);
	}
	// 新页自己就是一片颜色：颜色跟着边界铺开，不先露出一张白纸。
	const colour = now?.matches(".field");
	return run(
		start,
		1,
		(k) => {
			const box = between(small, now ? fullBox(now) : { ...small }, k);
			const on = clipFor(box, windowRect());
			rim.at(box, k);
			sheet.style.clipPath = on;
			tint.style.clipPath = on;
			sheet.style.opacity = String(during(k, 0, 0.12));
			tint.style.opacity = String(1 - during(k, 0.04, 0.4));
			back.holder.style.opacity = String(1 - 0.5 * during(k, 0, 0.8));
			back.holder.style.transform = `scale(${1 - 0.02 * clamp(k)})`;
			back.holder.style.transformOrigin = `${(small.left + small.right) / 2}px ${(small.top + small.bottom) / 2}px`;
			if (now) {
				now.style.clipPath = clipFor(box, now.getBoundingClientRect());
				now.style.opacity = String(
					colour ? during(k, 0.02, 0.3) : during(k, 0.36, 0.86),
				);
			}
			fly?.at(ahead(k));
		},
		() => {
			for (const undo of clean) if (undo) undo();
			for (const el of [...laid, fly?.el]) el?.remove();
		},
	);
}

/** 缩回按下的那一处，回到旧的一页，滚动位置也还原。 */
export async function closePage({
	to,
	title,
	swap,
	page = mainOf,
}: ClosePageOptions) {
	const old = page();
	const y = scrolled.pop() ?? 0;
	const change = () => {
		withOwnEnter(swap);
		scrollTo({ top: y, behavior: "instant" });
		const row = found(to);
		focusOn(
			row?.matches("a, button, [tabindex]")
				? row
				: (row?.querySelector<HTMLElement>("a, button, [tabindex]") ?? row),
		);
	};
	if (!old || quiet()) {
		current?.finish();
		return plain(change);
	}
	const start = resume(1);
	const h1 = heading(old);
	const name = h1 && title ? textOf(h1) : null;
	const wide = fullBox(old);
	const colour = old.matches(".field");
	const top = photo(old, 42);
	if (name) {
		const twin = heading(top.copy);
		if (twin) twin.style.opacity = "0";
	}
	const rim = rimOf();
	const sheet = fixed(41, paper());
	const laid = [rim.el, sheet, top.holder];
	document.body.append(...laid);
	keep(top);
	try {
		change();
	} catch (error) {
		for (const el of laid) el.remove();
		throw error;
	}
	const now = page();
	const row = found(to);
	const line = found(title);
	const small = row?.isConnected ? boxOf(row) : null;
	if (!small) {
		// 那一行已经不在了：没有地方可回，淡掉。
		for (const el of laid) el.remove();
		return;
	}
	const fly = name && line ? flyer(43, textOf(line), name) : null;
	if (fly) document.body.append(fly.el);
	const clean = [
		now && restyle(now, { opacity: "" }),
		fly && line && restyle(line, { opacity: "0" }),
	];
	return run(
		start,
		0,
		(k) => {
			const box = between(small, wide, k);
			const on = clipFor(box, windowRect());
			rim.at(box, k);
			sheet.style.clipPath = on;
			top.holder.style.clipPath = on;
			sheet.style.opacity = String(during(k, 0, 0.16));
			top.holder.style.opacity = String(
				colour ? during(k, 0.02, 0.3) : during(k, 0.36, 0.86),
			);
			if (now) now.style.opacity = String(1 - 0.5 * during(k, 0, 0.8));
			fly?.at(ahead(k));
		},
		() => {
			for (const undo of clean) if (undo) undo();
			for (const el of [...laid, fly?.el]) el?.remove();
		},
	);
}
