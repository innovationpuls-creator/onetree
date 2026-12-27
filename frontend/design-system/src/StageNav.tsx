/**
 * 旅程导航：现在在哪一段。选中的底块跟着旅程走，和页面上的事同一刻动：
 * 测验从按钮里长出来时，它正走向“测验”。只显示位置，不能点。
 */
import { motion } from "framer-motion";
import { useId } from "react";
import { useVerb } from "../../src/lib/motion";

export interface StageNavProps {
	/** 按先后排，2 到 5 段。 */
	stages: readonly { value: string; label: string }[];
	/** 现在这一段的 value。 */
	value: string;
	ariaLabel: string;
}

export function StageNav({ stages, value, ariaLabel }: StageNavProps) {
	const travel = useVerb("travel").enter;
	const id = `stage-nav-${useId()}`;
	const now = stages.findIndex((s) => s.value === value);
	return (
		<ol className="stage-nav" aria-label={ariaLabel}>
			{stages.map((stage, i) => (
				<li
					key={stage.value}
					data-state={i < now ? "done" : undefined}
					aria-current={i === now ? "step" : undefined}
				>
					{i === now ? (
						<motion.span
							className="stage-nav-lens"
							layoutId={id}
							transition={travel}
							aria-hidden="true"
						/>
					) : null}
					<span>{stage.label}</span>
				</li>
			))}
		</ol>
	);
}
