/** 滑动提交，加上页面的反应：拖的时候表面和页面朝终点陷下去，弹回时跟着回平。 */
import { type ComponentProps, useEffect, useRef } from "react";
import { SlideToSubmit as Slide } from "../../src/components/ui/SlideToSubmit";
import { pull } from "./pull";

export type SlideToSubmitProps = Omit<ComponentProps<typeof Slide>, "onSlide">;

export function SlideToSubmit(props: SlideToSubmitProps) {
	const held = useRef<ReturnType<typeof pull> | null>(null);
	useEffect(() => () => held.current?.drop(), []);
	return (
		<Slide
			{...props}
			onSlide={(progress, thumb) => {
				if (progress <= 0.001) {
					held.current?.drop();
					held.current = null;
					return;
				}
				held.current ??= pull(thumb);
				held.current.to(progress);
			}}
		/>
	);
}
