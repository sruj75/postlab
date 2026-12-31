const MARKS = Array.from({ length: 72 }, (_, i) => i);

/** How far along, as a ring of marks around the step. */
export function Dial({ step, total, running }: { step: number; total: number | null; running: boolean }) {
  if (total == null)
    return (
      <section className="panel dial" aria-label="Progress">
        <span className="cap">Step</span>
        <b className="big">{step || "–"}</b>
        {running && <p className="cap">Only your script knows how many are left.</p>}
      </section>
    );
  const part = total > 0 ? Math.min(1, step / total) : 0;
  return (
    <section className="panel dial" aria-label="Progress">
      <span className="badge">{Math.floor(part * 100)}%</span>
      <svg width="142" height="142" viewBox="0 0 140 140" role="img" aria-label={`Step ${step} of ${total}`}>
        <circle cx="70" cy="70" r="68" fill="#0a0a0b" />
        {MARKS.map((i) => (
          <path
            key={i}
            d={`M70 ${i % 6 ? 10 : 6}V18`}
            transform={`rotate(${i * 5} 70 70)`}
            className={i / MARKS.length < part ? "on" : "off"}
          />
        ))}
        <text x="70" y="76" className="step">
          {step}
        </text>
        <text x="70" y="95" className="of">
          of {total}
        </text>
      </svg>
    </section>
  );
}
