// What follows a link that was opened.
import { act } from "../api";
import type { AskingView } from "../core";
import { Dialog, Problem, useProblem } from "../ui";

/** After somebody's link was opened. */
export function AskToConnect({ asking: { name, problem: bad } }: { asking: AskingView }) {
  const [problem, attempt] = useProblem();
  const close = () => void act({ do: "closeLink" });
  if (bad)
    return (
      <Dialog title="This link can't be used" close={close}>
        <p className="soft">{bad}</p>
        <div className="buttons end">
          <button type="button" autoFocus onClick={close}>
            Close
          </button>
        </div>
      </Dialog>
    );
  return (
    <Dialog title={`Connect with ${name}?`} close={close}>
      <p className="soft">You can then use each other's Macs while they're idle. You can disconnect at any time.</p>
      <Problem>{problem}</Problem>
      <div className="buttons end">
        {/* Any page in the browser can open this, so a stray Enter mustn't be a yes. */}
        <button type="button" autoFocus onClick={close}>
          Cancel
        </button>
        <button type="button" className="primary" onClick={() => attempt(act({ do: "connect" }))}>
          Connect
        </button>
      </div>
    </Dialog>
  );
}
