# Spec: design — the cockpit (0.4)

Status: **approved** 2026-12-22 as the direction; the look will be iterated on. Module id: `design`. Mockup: [design/mockup.html](design/mockup.html)
(clickable, made-up data). It replaces the visual rules of SPEC-app-window, including its "no cards or
hero panels". That spec's wording and behavior rules still hold.

## Source

Three images from the user, all versions of one drone-controller screen. What we take from it:

| In the reference | In PostLab |
|---|---|
| Black window, charcoal panels, very round corners | The same, on every page |
| Slim icon rail | Navigation: Start, Jobs, Network, Share |
| Big live camera view | The live loss curve, the biggest thing on screen |
| Recording pill with a timer | Job state and elapsed time, with Cancel beside it |
| Drone card: name, battery, slider | The host Mac: chip, power, memory, connection |
| Small caps labels over bold numbers | Speed, time left, memory, batch, rank |
| Compass dial | Step progress |
| Yellow for one key number, red only for recording | Yellow for the number to watch, red only for danger |

**Not taken:** the round joystick and other controls that look like hardware but do nothing here, and
text as faint and small as the reference's.

## Rules

- **Colors:** window `#000`, panel `#1C1C1E`, raised `#2C2C2E`, text `#F5F5F7`, secondary `#A1A1A6`,
  yellow `#FFD84D`, blue `#5AA9DC`, green `#4CC38A`, red `#FF5A4F`. Dark only in 0.4.
- **Shape:** panels 22 px round, controls 10 px, 16 px gaps.
- **Type:** Archivo Expanded (open license), bundled, with fixed-width digits for numbers. No fonts from
  the network (the mockup is the exception). Nothing under 12 px.
- **Color is never the only signal.** Every state is also in words.
- **Accessible:** WCAG 2.2 AA contrast, everything works by keyboard with visible focus, charts have
  a text equivalent, and `prefers-reduced-motion` stops animation.
- **Window:** 1120 × 720 by default, usable at 900 × 600, where the right column moves below.

## One view for everybody

Every page shows everything it has, to everybody. There's no switch, and nothing to turn on first.

- **What matters comes first:** the curve and its state on top, then the numbers, then IDs and the log.
- **Always in sight:** an error, a warning, a stop button, and that a host is still being held.
- **A number is explained in plain words** where it's shown.
- "Learning well" comes from a fixed rule on the loss, with the numbers one click away. If the rule
  can't tell, it says "Too early to tell". It never claims the model is good.

## Not in the mockup

The jobs list (Jobs opens the running job, otherwise the list), first launch and runtime setup, the menu
bar item, dialogs, and error states. They use the same panels. The mockup still has a switch for how much
is shown; the app doesn't.

## Success criteria

1. Someone new to fine-tuning finds on the start page what to copy, and in which order.
2. Every number and option is on its page without turning anything on.
3. An automated accessibility check finds no serious problems on any page.
4. The user has approved the mockup.

## Out of scope (deferred)

Light theme; views of many machines; marketplace pages.
