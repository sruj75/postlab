// What follows a link that was opened, here or on another Mac of the user's.
import { act } from "../api";
import type { AskingView, NetworkView, WaitingView } from "../core";
import { CopyButton, Dialog, Panel, Problem, useProblem } from "../ui";

/** After somebody's link was opened. */
export function AskToConnect({ asking, network }: { asking: AskingView; network: NetworkView }) {
  const { name, addsMac, problem: bad } = asking;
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
    <Dialog title={addsMac ? `Make this one of ${name}'s Macs?` : `Connect with ${name}?`} close={close}>
      {addsMac ? (
        <>
          <p className="soft">Only if you made this link yourself, on your main Mac, in the last 10 minutes. Whoever made it, and everybody they're connected with, can use this Mac from then on.</p>
          {network.people.length + network.myMacs.length > 0 && <p className="problem">What this Mac is connected with by itself ends.</p>}
        </>
      ) : (
        <p className="soft">You can then use each other's Macs while they're idle. You can disconnect at any time.</p>
      )}
      <Problem>{problem}</Problem>
      <div className="buttons end">
        {/* Any page in the browser can open this, so a stray Enter mustn't be a yes. */}
        <button type="button" autoFocus onClick={close}>
          Cancel
        </button>
        <button type="button" className="primary" onClick={() => attempt(act({ do: "connect" }))}>
          {addsMac ? "Add this Mac" : "Connect"}
        </button>
      </div>
    </Dialog>
  );
}

/** On the main Mac, until the link is used. */
export function AddMac({ link }: { link: string }) {
  const [problem, attempt] = useProblem();
  const stop = () => void attempt(act({ do: "stopAdding" }));
  return (
    <Dialog title="Add another Mac" close={stop}>
      <p className="soft">Open this link on your other Mac within 10 minutes. It works once, and whoever opens it becomes one of your Macs, so send it only to yourself. Everybody you're connected with can then use that Mac too, and it can use theirs.</p>
      <pre className="link" tabIndex={0}>
        {link}
      </pre>
      <Problem>{problem}</Problem>
      <div className="buttons end">
        <button type="button" onClick={stop}>
          Cancel
        </button>
        <CopyButton what="for your other Mac" text={link} className="primary">
          Copy link
        </CopyButton>
      </div>
    </Dialog>
  );
}

/** On the other Mac, until the main one has heard of it. */
export function Joining({ asked: { name, problem: ended } }: { asked: WaitingView }) {
  const [problem, attempt] = useProblem();
  return (
    <Panel title={ended ? "That link can't be used any more" : `Becoming one of ${name}'s Macs`}>
      <p className="soft">{ended ? "It works once, for 10 minutes. Make a new one on your main Mac, under Network." : "This Mac is added once your main Mac is on too."}</p>
      <Problem>{problem}</Problem>
      <div className="buttons">
        <button type="button" onClick={() => attempt(act({ do: "leaveMain" }))}>
          {ended ? "Close" : "Cancel"}
        </button>
      </div>
    </Panel>
  );
}
