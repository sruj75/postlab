import { useEffect, useId, useRef, useState } from "react";
import { loss } from "./format";

type Points = [number, number][];
type Props = {
  points: Points;
  /** On examples that aren't trained on. */
  heldOut?: Points;
  /** None: only the script knows how many steps there will be. */
  total: number | null;
  checkpoints?: number[];
  resumedFrom?: number | null;
  cutAt?: number | null;
  /** Where it went on at another Mac. */
  moves?: { step: number; text: string }[];
  /** What the line is, and the one with dots. */
  names?: [string, string];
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

/** A number at a glance, beside the value that says it. */
export function Spark({ values, className = "" }: { values: number[]; className?: string }) {
  const [width, height] = [110, 30];
  const [low, high] = [Math.min(...values), Math.max(...values)];
  const at = (value: number, i: number) => `${(2 + ((width - 4) * i) / (values.length - 1)).toFixed(1)} ${(3 + (height - 6) * (1 - (value - low) / (high - low || 1))).toFixed(1)}`;
  return (
    <svg viewBox={`0 0 ${width} ${height}`} preserveAspectRatio="none" aria-hidden="true" className={`spark ${className}`}>
      {values.length > 1 && <path d={`M${values.map(at).join("L")}`} className="line" vectorEffect="non-scaling-stroke" />}
    </svg>
  );
}

const nearest = (points: Points, step: number) => points.reduce<[number, number] | undefined>((best, p) => (!best || Math.abs(p[0] - step) < Math.abs(best[0] - step) ? p : best), undefined);

/** Loss by step, as it comes in. */
export function Curve({ points, heldOut = [], total, checkpoints = [], resumedFrom, cutAt, moves = [], names = ["Loss", "Held-out loss"], left = 52, top = 24 }: Props) {
  const [ref, { width, height }] = useSize();
  const [over, setOver] = useState<number | null>(null);
  const fill = useId();
  const [right, bottom] = [30, 40];
  const losses = [...points, ...heldOut].map(([, value]) => value);
  const [low, high] = losses.length ? [Math.min(...losses), Math.max(...losses)] : [0, 1];
  const room = (high - low || high || 1) * 0.12;
  const [from, to] = [low < 0 ? low - room : Math.max(0, low - room), high + room];
  // With no total the curve fills the page, and the first steps don't jump about.
  const steps = Math.max(total ?? 10, points.at(-1)?.[0] ?? 1, 1);
  const x = (step: number) => left + ((width - left - right) * step) / steps;
  const y = (value: number) => top + (height - top - bottom) * (1 - (value - from) / (to - from));
  const floor = height - bottom;

  const path = (some: Points) => some.map(([step, value], i) => `${i ? "L" : "M"}${x(step).toFixed(1)} ${y(value).toFixed(1)}`).join("");
  const line = path(points);
  const [first, last] = [points[0], points.at(-1)];
  const [before, now] = [heldOut[0], heldOut.at(-1)];
  const label = !first || !last
    ? "No steps yet"
    : `${names[0]} ${loss(first[1])} at step ${first[0]}, ${loss(last[1])} at step ${last[0]}${total ? ` of ${steps}` : ""}${before && now ? `. ${names[1]} ${loss(before[1])} at step ${before[0]}, ${loss(now[1])} at step ${now[0]}` : ""}`;
  const shown = over == null ? undefined : nearest(points, over);
  const held = shown && heldOut.find(([step]) => step === shown[0]);

  return (
    <div
      className="curve"
      ref={ref}
      onPointerMove={(e) => setOver(((e.clientX - e.currentTarget.getBoundingClientRect().left - left) / (width - left - right)) * steps)}
      onPointerLeave={() => setOver(null)}
    >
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
        {moves.map(({ step, text }) => (
          <Mark key={`${step} ${text}`} x={x(step)} top={top} floor={floor} word="moved" />
        ))}
        {resumedFrom != null && points.length > 0 && <Mark x={x(resumedFrom)} top={top} floor={floor} word="carried on" />}
        {first && last && (
          <>
            <path d={`${line}L${x(last[0])} ${floor}L${x(first[0])} ${floor}Z`} fill={`url(#${fill})`} />
            <path d={line} className="line" />
            <path d={path(heldOut)} className="line held" />
            {heldOut.map(([step, value]) => (
              <circle key={step} cx={x(step)} cy={y(value)} r="4" className="held" />
            ))}
            {cutAt == null ? (
              <g transform={`translate(${x(last[0])} ${y(last[1])})`} className="now">
                <path d="M-14-6v-8h8M14-6v-8h-8M-14 6v8h8M14 6v8h-8" />
                <circle r="3.5" />
              </g>
            ) : (
              <Mark x={x(cutAt)} top={top} floor={floor} word="ended here" />
            )}
          </>
        )}
        {shown && <path d={`M${x(shown[0])} ${top}V${floor}`} className="hair" />}
      </svg>
      {shown && (
        <div className="tip" aria-hidden="true" style={{ top, ...(x(shown[0]) > width / 2 ? { right: width - x(shown[0]) + 10 } : { left: x(shown[0]) + 10 }) }}>
          <b>Step {shown[0]}</b>
          <span>
            {names[0]} {loss(shown[1])}
          </span>
          {held && <span>
            {names[1]} {loss(held[1])}
          </span>}
        </div>
      )}
    </div>
  );
}

function Mark({ x, top, floor, word }: { x: number; top: number; floor: number; word: string }) {
  return (
    <g className="mark">
      <path d={`M${x} ${top}V${floor}`} />
      <text x={x - 6} y={top + 12} textAnchor="end">
        {word}
      </text>
    </g>
  );
}
