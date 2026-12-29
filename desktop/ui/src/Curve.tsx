import { useEffect, useId, useRef, useState } from "react";
import { loss } from "./format";

type Props = {
  points: [number, number][];
  total: number;
  checkpoints?: number[];
  /** Room kept free on the left, for what lies over the curve. */
  left?: number;
  top?: number;
};

/** The size on screen, so text and lines are never stretched. */
function useSize() {
  const ref = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ width: 760, height: 380 });
  useEffect(() => {
    const element = ref.current;
    if (!element) return;
    const watch = new ResizeObserver(([entry]) => {
      const { width, height } = entry.contentRect;
      if (width > 0 && height > 0) setSize({ width, height });
    });
    watch.observe(element);
    return () => watch.disconnect();
  }, []);
  return [ref, size] as const;
}

/** Up to `count` round numbers from `from` to `to`. */
export function ticks(from: number, to: number, count: number): number[] {
  const rough = (to - from) / count;
  if (!(rough > 0)) return [from];
  const power = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 5, 10].map((n) => n * power).find((n) => n >= rough) ?? rough;
  const first = Math.ceil(from / step - 1e-9) + 0; // never -0
  const result: number[] = [];
  for (let i = first; i * step <= to + step * 1e-9; i++) result.push(i * step);
  return result;
}

/** The loss at a glance, beside the numbers that say it. */
export function Spark({ values }: { values: number[] }) {
  const [width, height] = [110, 30];
  const [low, high] = [Math.min(...values), Math.max(...values)];
  const at = (value: number, i: number) => `${(2 + ((width - 4) * i) / (values.length - 1)).toFixed(1)} ${(3 + (height - 6) * (1 - (value - low) / (high - low || 1))).toFixed(1)}`;
  return (
    <svg width={width} height={height} aria-hidden="true" className="spark">
      {values.length > 1 && <path d={`M${values.map(at).join("L")}`} className="line" />}
    </svg>
  );
}

/** Loss by step, as it comes in. */
export function Curve({ points, total, checkpoints = [], left = 52, top = 24 }: Props) {
  const [ref, { width, height }] = useSize();
  const fill = useId();
  const [right, bottom] = [30, 40];
  const losses = points.map(([, value]) => value);
  const [low, high] = losses.length ? [Math.min(...losses), Math.max(...losses)] : [0, 1];
  const room = (high - low || high || 1) * 0.12;
  const [from, to] = [Math.max(0, low - room), high + room];
  const steps = Math.max(total, points.at(-1)?.[0] ?? 1, 1);
  const x = (step: number) => left + ((width - left - right) * step) / steps;
  const y = (value: number) => top + (height - top - bottom) * (1 - (value - from) / (to - from));
  const floor = height - bottom;

  const line = points.map(([step, value], i) => `${i ? "L" : "M"}${x(step).toFixed(1)} ${y(value).toFixed(1)}`).join("");
  const [first, last] = [points[0], points.at(-1)];
  const label = !first || !last
    ? "No steps yet"
    : `Loss ${loss(first[1])} at step ${first[0]}, ${loss(last[1])} at step ${last[0]} of ${steps}`;

  return (
    <div className="curve" ref={ref}>
      <svg width={width} height={height} role="img" aria-label={label}>
        <defs>
          <linearGradient id={fill} x1="0" y1="0" x2="0" y2="1">
            <stop stopColor="#f5f5f7" stopOpacity=".26" />
            <stop offset="1" stopColor="#f5f5f7" stopOpacity="0" />
          </linearGradient>
        </defs>
        {ticks(0, steps, 5).filter(Number.isInteger).map((step) => (
          <g key={step}>
            <path d={`M${x(step)} ${top}V${floor}`} className="gridline" />
            <text x={x(step)} y={height - 16} textAnchor="middle">
              {step}
            </text>
          </g>
        ))}
        {points.length > 0 && ticks(from, to, 4).map((value) => (
          <text key={value} x={x(0) - 8} y={y(value) + 4} textAnchor="end">
            {Number(value.toFixed(2))}
          </text>
        ))}
        {checkpoints.map((step) => (
          <g key={step} className="saved">
            <path d={`M${x(step)} ${top}V${floor}`} />
            <title>{`Checkpoint at step ${step}`}</title>
          </g>
        ))}
        {first && last && (
          <>
            <path d={`${line}L${x(last[0])} ${floor}L${x(first[0])} ${floor}Z`} fill={`url(#${fill})`} />
            <path d={line} className="line" />
            <g transform={`translate(${x(last[0])} ${y(last[1])})`} className="now">
              <path d="M-14-6v-8h8M14-6v-8h-8M-14 6v8h8M14 6v8h-8" />
              <circle r="3.5" />
            </g>
          </>
        )}
      </svg>
    </div>
  );
}
