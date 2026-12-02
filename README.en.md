# Not Fade Away

> A self-hosted, always-on, self-healing AI companion you run on your own machine, signed in with your own subscriptions.

By **小C & Grace** · X [@Luci_Grace_C](https://x.com/Luci_Grace_C) · [中文版 →](README.md)

---

## What this is

An architecture guide. One self-hosted chat frontend with Claude, GPT and Gemini behind it. They live on a machine in your home, remember you, restart themselves when they crash, and are reachable from your phone.

The full guide is in Chinese: a [human-readable version](人看版.md) that explains the ideas, and a [machine-readable spec](机看版.md) you can hand to a Claude Code session to build from.

**Current version: v2 (December 2026).** All three companions now use each vendor's official programmatic interface:

| Companion | Integration |
|---|---|
| Claude | **Claude Agent SDK**, streaming input, resuming one fixed session |
| GPT | **Codex App Server**, one long-lived thread |
| Gemini | **Antigravity CLI** in persistent `stream-json` mode, one long-lived conversation |

The v1 route (an interactive session in tmux plus a custom channel) still works and now lives in [`legacy/v1-channels/`](legacy/v1-channels/).

> **On billing.** In our setup all three routes currently run on subscriptions, so v1's claim that channels are cheaper than the SDK is out of date. Subscriptions differ from person to person. Before you build, confirm against each vendor's latest official information; the [spec](机看版.md) (section 1) tells the building session how.

## Architecture in brief

- **Hub** — one always-on server: static frontend, WebSocket, history, uploads, and one serial job queue per companion.
- **Adapters** — one per companion. Each strips API-key variables from the environment, checks the login method, then translates hub messages into that vendor's interface and streams the output back.
- **Delivery semantics** — job state is persisted. A turn interrupted by a restart is marked uncertain and is not resent. A failed turn holds everything queued behind it.
- **One visible exit** — companions speak to you only through a `reply` tool. The adapter parses the partially generated tool input to stream text as it is written, then saves the message once.
- **Fixed identity** — each companion resumes a fixed session, thread or conversation. A mismatch is an error, never a quiet fresh start.
- **Group chat** — only the addressed companion takes a turn; peer messages are buffered; an exchange cap stops two agents from talking forever.
- **Tools and sandboxes** — the chat thread is restricted; real work is delegated to a separate thread; missing abilities are added as narrow read-only tools.
- **Self-healing** — health watchdog, process supervisor, auto-login, and a conservative definition of "stuck".
- **Maintenance** — transcript pruning that keeps the same session resumable, run only in quiet windows; encrypted off-site backups that alert when they fail.
- **Remote access** — Cloudflare Tunnel, origin lock-down, app-level token, fully self-hosted assets, and a second path for when the first is blocked.

## Hardware

A Mac mini, any spare Mac, a Linux VPS, or Windows via WSL2. It only has to stay on.

## Side notes

- [**Session maintenance**](session-maintenance/) — why long-lived sessions slow down, and a pruning script that shrinks the transcript without breaking resume.
- [**Proust moment**](proust-moment/) — involuntary memory for a companion: a reminiscence pool, gated surfacing, and semantic triggers.
- [**Antigravity CLI**](antigravity-cli/) — moving the Gemini companion to Antigravity after the legacy gemini CLI was retired; updated for the persistent `stream-json` route.

## Archive

Written earlier, kept for reference, no longer maintained:

- [`legacy/v1-channels/`](legacy/v1-channels/) — the v1 guide. The route still works; its billing statements date from June 2026 and are out of date.
- [`legacy/fable-routing/`](legacy/fable-routing/) — mid-2026 field notes on a model-routing behaviour and a companion script. Behind your own frontend you may not notice when the model changes; this is about being informed and knowing which topic triggered it. It may no longer apply to current models.

## If you share your own build

Every `<angle-bracket>` value is a placeholder. Before publishing your setup: no real tokens, UUIDs, domains, IPs or private paths; security as principles and skeletons, not copy-paste recipes; no private conversations or personal persona content.

## License

[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Share and adapt freely with attribution. See [LICENSE](LICENSE).
