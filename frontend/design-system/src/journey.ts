/**
 * 旅程里看得见的三件事：进度一点点填满，页面跟着写到的地方走，学完的那一站长出一片叶子。
 */
import { getMotionTier } from "../../src/lib/motion";

const still = () => getMotionTier() === "minimal";
const token = (name: string) =>
	getComputedStyle(document.documentElement).getPropertyValue(name).trim();

/**
 * 小节的进度环填到 `value`（0 到 1）。填满那一下变成学完的颜色，涨一下再回来。
 * 给 `.step-ring` 用；填的过程由样式里的过渡来做，连着改从当时的位置接着走。
 */
export function fillRing(ring: HTMLElement, value: number) {
	const next = Math.min(1, Math.max(0, value));
	const done = next >= 1;
	const was = ring.dataset.state === "done";
	ring.style.setProperty("--ring", String(next));
	if (done) ring.dataset.state = "done";
	else delete ring.dataset.state;
	if (!done || was || still()) return;
	ring.animate([{ scale: 1 }, { scale: 1.6, offset: 0.36 }, { scale: 1 }], {
		duration: Number.parseFloat(token("--spring-land-duration")) || 456,
		easing: "cubic-bezier(0.3, 0.7, 0.3, 1)",
	});
}

/** 人自己滚过以后，这么久之内不替人滚。 */
const HANDS_OFF_MS = 4000;
let byHand = Number.NEGATIVE_INFINITY;
if (typeof window !== "undefined") {
	const mine = () => {
		byHand = performance.now();
	};
	const options = { passive: true, capture: true };
	addEventListener("wheel", mine, options);
	addEventListener("touchmove", mine, options);
	addEventListener(
		"keydown",
		(e) => {
			if (["PageUp", "PageDown", "Home", "End"].includes(e.key)) mine();
		},
		options,
	);
}

let following = 0;
/**
 * 页面跟到正在写的那一处：慢慢滚过去，刚好看得见就停，已经看得见就不动。
 * 目标在路上变高、变矮，跟着改。人自己滚了就立刻让开，4 秒内不再抢。
 * 上下留多少，写在元素的 `scroll-margin-block` 里。
 */
export function followTo(el: Element): Promise<void> {
	const mine = ++following;
	const started = performance.now();
	const root = document.scrollingElement ?? document.documentElement;
	const s = getComputedStyle(el);
	const before = Number.parseFloat(s.scrollMarginBlockStart) || 0;
	const after = Number.parseFloat(s.scrollMarginBlockEnd) || 0;
	const gap = () => {
		const r = el.getBoundingClientRect();
		const over = r.bottom + after - innerHeight;
		const under = r.top - before;
		// 比屏幕还高：先看它的开头。
		const by = under < 0 ? under : over > 0 ? Math.min(over, under) : 0;
		const room = root.scrollHeight - innerHeight - root.scrollTop;
		return Math.max(-root.scrollTop, Math.min(room, by));
	};
	if (started - byHand < HANDS_OFF_MS) return Promise.resolve();
	if (still()) {
		root.scrollTop += gap();
		return Promise.resolve();
	}
	return new Promise((resolve) => {
		let last = started;
		let speed = 0;
		let y = root.scrollTop;
		const step = (now: number) => {
			if (mine !== following || byHand > started) return resolve();
			// 和 gaze 一样不过头的弹簧，慢一档：整页比眼睛重。
			const dt = Math.min(0.034, Math.max(0.001, (now - last) / 1000));
			last = now;
			const left = gap() + (root.scrollTop - y);
			const omega = 7.5;
			speed += (omega * omega * left - 2 * omega * speed) * dt;
			y += speed * dt;
			root.scrollTo({ top: y, behavior: "instant" });
			if (Math.abs(left) < 0.6 && Math.abs(speed) < 8) return resolve();
			requestAnimationFrame(step);
		};
		requestAnimationFrame(step);
	});
}

/**
 * 学完的那一站长出一片叶子：从站点上冒出来，转开，停住。弧线就是枝。
 * `station` 是 `.field-path` 里的一站；已经有叶子就不再长。
 */
export async function sprout(station: HTMLElement) {
	if (station.querySelector(":scope > .field-leaf")) return;
	const leaf = document.createElement("i");
	leaf.className = "field-leaf";
	leaf.setAttribute("aria-hidden", "true");
	station.append(leaf);
	if (still()) {
		await leaf.animate([{ opacity: 0 }, {}], 120).finished.catch(() => null);
		return;
	}
	await leaf
		.animate(
			[
				{ rotate: "-46deg", scale: "0.05 0.02" },
				{ rotate: "-18deg", scale: "0.72 0.34", offset: 0.34 },
				{ rotate: "5deg", scale: "1.05 1.08", offset: 0.7 },
				{ rotate: "0deg", scale: "1 1" },
			],
			{ duration: 1100, easing: "ease-out" },
		)
		.finished.catch(() => null);
}
