import type { HostView } from "./core";
import { gb, shortId } from "./format";
import { Laptop } from "./icons";
import { Stat } from "./ui";

/** The Mac that does the work: the reference's drone card. */
export function HostCard({ name, host, advanced }: { name: string; host?: HostView; advanced: boolean }) {
  const { specs, path } = host ?? {};
  return (
    <section className="panel stack" aria-label={`Host: ${name}`}>
      <div className="row">
        <div>
          <h2>{name}</h2>
          <p className="cap">{advanced && specs ? `${specs.chip} · macOS ${specs.macos}` : "Does the work"}</p>
        </div>
        <Laptop />
      </div>
      <hr />
      {!host ? (
        <p className="cap">You're not connected with its owner any more.</p>
      ) : (
        <dl className="stack">
          <Stat name="Status" value={host.status} tone={host.tone} />
          {specs && <Stat name="Power" value={specs.onBattery ? "On battery" : "Plugged in"} tone={specs.onBattery ? "warn" : "good"} />}
          {path && <Stat name="Connection" value={path.relay ? "Through a relay" : "Direct"} tone={path.relay ? "warn" : "good"} />}
          {advanced && path?.rttMs != null && <Stat name="Round trip" value={`${Math.round(path.rttMs)} ms`} />}
          {advanced && specs && <Stat name="For models" value={`${gb(specs.maxModelGb)} of ${gb(specs.memoryGb)}`} />}
          {advanced && host.endpointId && <Stat name="Endpoint" value={shortId(host.endpointId)} />}
        </dl>
      )}
      {host?.advice && <p className="cap">{host.advice}</p>}
      {!advanced && path && (
        <p className="cap">{path.relay ? "Encrypted. Slower, because it passes through a relay that can't read it." : "Encrypted, straight between your Macs."}</p>
      )}
    </section>
  );
}
