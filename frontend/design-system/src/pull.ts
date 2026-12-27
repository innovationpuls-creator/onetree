/**
 * 页面跟着手走：滑块往终点拖，表面和页面就朝终点陷下去；松手弹回，页面跟着回平。
 * 交成了就停在被拉住的样子，浪从这个样子接着涌出来（见 wave.ts）。
 * 拖多少动多少，不自己计时：进度由滑块给。
 */
import { getMotionTier } from "../../src/lib/motion";
import { leaning, pulled } from "./live";
import { dip, isGathering, sinkingOf } from "./wave";

/** 拉到底时陷下去多少，1 是浪蓄满力的样子。 */
const STRENGTH = 0.6;

/** `from` 是滑块。返回 `to(进度)` 和 `drop()`；减少动效时什么也不做。 */
export function pull(from: HTMLElement) {
	const stages =
		getMotionTier() === "full" && !isGathering() ? sinkingOf(from) : [];
	const track = (from.parentElement ?? from).getBoundingClientRect();
	const half = from.offsetWidth / 2;
	// 轨道的终点：陷下去的支点，拖的时候它自己不动。
	const at = {
		x: track.right - from.offsetLeft - half,
		y: track.top + track.height / 2,
	};
	const held = stages.map((el) => {
		leaning.get(el)?.stop();
		pulled.get(el)?.drop();
		const { origin, flat, down } = dip(el, at, STRENGTH);
		const own = el.style.transformOrigin;
		el.style.transformOrigin = origin;
		const move = el.animate([{ transform: flat }, { transform: down }], {
			duration: 1000,
			fill: "both",
		});
		move.pause();
		const entry = {
			origin,
			drop: () => {
				if (pulled.get(el) !== entry) return;
				pulled.delete(el);
				move.cancel();
				el.style.transformOrigin = own;
			},
		};
		pulled.set(el, entry);
		return { move, entry };
	});
	return {
		to(progress: number) {
			const k = Math.min(1, Math.max(0, progress));
			for (const { move } of held)
				if (move.playState !== "idle") move.currentTime = k * 1000;
		},
		drop() {
			for (const { entry } of held) entry.drop();
		},
	};
}
