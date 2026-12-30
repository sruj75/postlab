// One run on several Macs: who does how much, and what it gains.
import type { TeamView } from "../core";
import { Panel, Table } from "../ui";

const bandwidth = (bytes: number | null) => (bytes == null ? "–" : `${(bytes / 1e6).toFixed(bytes < 1e7 ? 1 : 0)} MB a second`);

export function Together({ team, advanced }: { team: TeamView; advanced: boolean }) {
  const split = team.macs.some((mac) => mac.layers);
  return (
    <Panel title={`${team.macs.length} Macs train it together`}>
      <p className="soft">{team.text}</p>
      <Table
        name="Who does how much"
        head={["Mac", "Share of the work", ...(split ? ["Layers", "Memory"] : []), ...(advanced ? ["Computed", "Connection to the next"] : [])]}
        rows={() =>
          team.macs.map((mac) => [
            mac.name,
            `${mac.share}%`,
            ...(split ? [mac.layers ?? "All", mac.memoryGb == null ? "–" : `about ${mac.memoryGb.toFixed(1)} GB`] : []),
            ...(advanced ? [mac.seconds == null ? "–" : `${mac.seconds.toFixed(1)} s`, bandwidth(mac.bytesPerSecond)] : []),
          ])
        }
      />
      {team.notes.map((note) => (
        <p key={note} className="cap">
          {note}
        </p>
      ))}
    </Panel>
  );
}
