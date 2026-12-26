/** 小节的进度环：写到哪里填到哪里，写完那一下变成学完的颜色。 */
import { useLayoutEffect, useRef } from "react";
import { fillRing } from "./journey";

export interface StepRingProps {
	/** 0 到 1。 */
	value: number;
}

export function StepRing({ value }: StepRingProps) {
	const ring = useRef<HTMLSpanElement>(null);
	const first = useRef(true);
	useLayoutEffect(() => {
		const el = ring.current;
		if (!el) return;
		if (first.current && value >= 1) {
			// 一打开就是学完的：直接画好，不庆祝。
			el.style.setProperty("--ring", "1");
			el.dataset.state = "done";
		} else fillRing(el, value);
		first.current = false;
	}, [value]);
	return <span ref={ring} className="step-ring" aria-hidden="true" />;
}
