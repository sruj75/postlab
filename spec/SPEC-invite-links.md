# Spec delta: invite links and the welcome page

Status: **proposed**, waiting for a yes. Part of 0.6 ([plan-0.6](../tasks/plan-0.6.md), Phase 5b). Changes [SPEC-connections](SPEC-connections.md), which keeps
everything not named here, and takes this in once it's built. Tech stack, commands and code style are the same as there.

## Objective

You send somebody a link. They press it and you're connected, also if they first have to install PostLab. Nobody types, reads out or compares anything.

**Decided by the user on 2026-12-29,** after trying the first version:
- Sending the link is the invitation. The other person presses it, and there's no second yes from you.
- No codes and no numbers.
- One link is for **one person** and works for **7 days**.
- The welcome page with the install steps comes back, without asking for a name or about sharing.

## Assumptions to correct

1. **Whoever presses the link still presses Connect once in PostLab.** Without it, any web page could connect you to a stranger.
2. **PostLab opens a page in the browser once, at its very first start.** That's how an invitation survives the download. Somebody who wasn't invited sees
   "PostLab is installing. You can close this page."
3. **Your name is your Mac account's full name.** You see it beside **Invite**, before the first link goes out, and can change it there.
4. **Sharing is on for a new install.** Nobody can use the Mac until you're connected with them. An updated Mac keeps what it had.
5. **The install starts by itself,** as soon as PostLab is opened. It's about 200 MB.

## What it's like today

Your one link can be posted anywhere and only lets people ask. They type a name, ask and wait; you compare 6 digits and accept. Without PostLab, they install it and then have to
find the link again. The first page asks for a name and shows **Share this Mac**.

## What it will be like

### Inviting

```
Connections
┌──────────────────────────────────────────────────────────┐
│ Invite someone                                           │
│ They press your link and you're connected. You can then  │
│ use each other's Macs while they're idle.                │
│ They see you as Srujan Rao.  Change                      │
│ [ Copy invite link ]                                     │
│                                                          │
│ Link from 14:40 · for one person · 7 days left           │
│                                   [Copy again] [Cancel]  │
└──────────────────────────────────────────────────────────┘
```

- Each press of **Copy invite link** makes a new link and copies it. The page then says: "Copied. Send it to one person."
- The row goes when the link is used, has run out or is cancelled. At most 20 links are open at once.
- When somebody has used it, macOS says "Rahul is connected", and they're on the page.

### Pressing the link, with PostLab

1. The page in the browser says "Srujan Rao invites you to connect", with **Open PostLab**.
2. PostLab asks: "Connect with Srujan Rao? You can then use each other's Macs while they're idle. You can disconnect at any time." **[Connect]**
3. Connected. If your Mac is off, they see "Connecting. It finishes when Srujan's Mac is on", and have nothing more to do.

### Pressing the link, without PostLab

1. The same page offers **Download for Mac**, which starts the download itself instead of leading to a list of files. The page keeps the invitation in that browser.
2. They install and open PostLab. It opens the page once more, which hands the invitation over. The browser may ask whether it may open PostLab.
3. The welcome page asks "Connect with Srujan Rao?" while the install goes on. They needn't wait for it to finish.

If that fails, for example in another browser, they press the link again. It works until it has been used.

### On a phone

The page can't install anything there. It says "Open this on your Mac", with **Send to my Mac** (the phone's own share sheet) and **Copy link**. Opening it on a phone doesn't use it up.

### When a link doesn't work

| What happened | What they see |
|---|---|
| Somebody else used it | "This invitation was already used. Ask Srujan for a new one." |
| 7 days are over, or it was cancelled | "This invitation has ended. Ask Srujan for a new one." |
| Connected already | "You're connected with Srujan already." |
| Your own link | "That's your own link. Send it to somebody else." |
| Part of it is missing | "This link isn't complete. Copy the whole link." |

When the service can't tell the first two apart, it's "This invitation was used or has ended."

### Your other Macs

**Add another Mac…** makes a link that works once, for 10 minutes. Open it on that Mac, press **Add this Mac**, and it's one of yours: no number. Your main Mac says
"MacBook Air is now one of your Macs", with **Remove**.

### The welcome page

```
Welcome to PostLab
Train models on your friends' idle Macs.

  Install Python 3.11                 Done
  Create the environment              Running
  Install PostLab and PyTorch         Waiting

  (newest output)

A one-time download of about 200 MB. PostLab then opens when you log in and keeps itself up to date.
```

- No questions and no **Get started**. When it's done, PostLab opens on **Start**, or on **Connections** after an invitation.
- After an update the same page says "Setting up PostLab", as today.
- If a step fails: what went wrong, **Retry** and **Show full log**, as today.

### What goes

"Your link", **New link…**, **Connect with a link…**, **Ask to connect**, requests with **Accept** and **Decline**, "Waiting for an answer", every 6-digit number, the page that asks for your
name, and **Share this Mac** on the first page. The **Share** page stays as it is.

## How it's built

- **An invitation** is a random secret with a date, kept by the Mac that made it. The link holds the person's ID, the secret and the name, all after the `#`, which browsers don't send.
- **Pressing Connect** sends the same sealed, signed message as today's request. It holds the secret. If that matches an open invitation, your PostLab accepts at once and crosses
  the invitation out.
- **The service can't use an invitation.** Today the secret in the link is also what opens the mailbox, so the service sees it. That was fine while you had to accept. Now the mailbox gets something
  **derived** from the secret, and the secret itself only travels sealed. The same goes for the link that adds a Mac.
- **One person, also when two press at once:** the mailbox takes one message for each invitation, ever, and the same one again if the answer got lost. The second person is told right away, also
  when your Mac is off.
- **Quick enough:** PostLab looks in its mailbox every 10 seconds for 10 minutes after a link was made, and every minute while one is open. Then every 5 minutes, as today, and not at all with
  no connections and no open invitation. An open invitation costs about 1,440 requests a day of the free plan's 100,000.
- **Iroh stays what it is:** its keys prove which Mac is calling, so nobody has to check anything. It can't deliver to a Mac that's off or serve a page, so the small service stays.

**Looked into on 2026-12-29:** macOS keeps no web address for downloads any more (none for 1,991 downloads on this Mac), so PostLab can't learn from it who came by an invitation.

**Considered instead**

| Option | Why not |
|---|---|
| One link for many people | Whoever gets hold of it could use your Mac |
| Taking the link from the clipboard after installing | macOS asks whether PostLab may, and it would look at what everybody last copied |
| Opening the browser at the first start only for people who were invited | Nothing tells PostLab who was |

## What you give up

**Whoever gets the link first is connected,** also if it was forwarded. You see who it was by a notification and on the page, and can disconnect them. A name can still be made up. That's the
price of having no second yes, and why a link is for one person and 7 days. A link for another Mac of yours is worth more: whoever opens it is treated as you. So that one lasts
10 minutes, and says so.

## Testing

As in SPEC-connections, with these changed or new:
- **Invitations:** used twice, by two at once with your Mac off, after 7 days, cancelled, damaged, your own, from somebody you're connected with, both inviting each other. The 21st.
- **A dishonest service:** it sees everything that's sent to it, and still can't connect itself or anybody else. The first version's test, with the new rule: nobody is ever
  connected without a link you made and a Connect they pressed.
- **The page:** with PostLab, without it, on a phone, at the first start with and without an invitation. It still contacts nothing.
- **First start:** from an empty Mac to **Start** without a press; with an invitation, connected before the install is done.
- **Coming from 0.5:** connections are empty, the name is filled in, sharing is as it was, nothing asks.

## Success criteria

1. **With PostLab on both Macs:** from pressing the link to connected in at most 2 presses in the page and PostLab, plus the browser's own question. Nothing is typed.
2. **Connected within a minute** of pressing Connect while the link is open and your Mac is on, on different networks.
3. **Without PostLab:** after installing, nobody has to look for the link again, if they use the same browser.
4. A link that was used connects nobody else, and the second person is told within 10 seconds.
5. No page shows a code or a number to compare, or a field to paste one into.
6. A new install gets to **Start** without a question.
7. **Unchanged:** a stranger gets no answer from the engine; disconnecting works within 5 seconds; what connections see of each other.

## Boundaries

- **Always:** one Connect press before anybody is connected; tell the inviter who it was.
- **Ask first:** deploying the service, building and publishing, as today.
- **Never:** a secret from a link in a log, or sent to the service in a form it could use; reading the clipboard.

## Out of scope (deferred)

| Idea | When |
|---|---|
| A Share button with WhatsApp, Messages and AirDrop beside **Copy invite link** | After this works; copying is enough to try it |
| One link for a group chat | When people ask for it |
| Instant instead of within a minute | If a minute feels slow |

## Open questions

None that block the plan. The five assumptions at the top are mine to be corrected.
