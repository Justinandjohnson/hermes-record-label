# Hermes — an AI record label that runs itself

A multi-agent system that operates a working record label for an independent artist: A&R, release management, sync licensing, creative direction, artwork, and artist communication — all run by autonomous agents coordinating over a shared database, reachable by SMS.

Built from first-principles study of how 19 labels (Motown through Brainfeeder) and artists like Quincy Jones, Prince, and D'Angelo actually operated — encoded into agent behaviors.

> **Status:** live for one artist. 311 portable tests pass; Mac deployment checks are
> environment-specific. Full release-cycle automation is still in progress. See
> [AUDIT.md](AUDIT.md) and [NEXT.md](NEXT.md).

## See Hermes in action

![Hermes Roundtable with the actual gooose example review](docs/assets/roundtable-demo.png)

The Roundtable lets you read the final verdict, browse the chronological conversation, and hover the track timeline to inspect feedback at specific timestamps.

![Actual browser walkthrough from verdict to discussion and timestamp feedback](docs/assets/roundtable-demo.gif)

## The label staff — and who runs on what

**One `OPENROUTER_API_KEY` powers everything.** Every model call — staff, roundtable, audio analysis, artwork review — routes through OpenRouter. See the live mapping anytime with `uv run python scripts/model_rundown.py` (also printed at every launch).

| Agent | Role | Model |
|---|---|---|
| **Ravi Kendrick** | A&R — hears every export, decides what moves forward | Claude Opus 4.6 |
| **Dez Montoya** | Artist manager — release cycles, deadlines, SMS nudges | Claude Sonnet 4.6 |
| **Maren Lusk** | Creative director — artwork direction and review | Claude Opus 4.6 |
| **Sable Chen** | Release ops — Bandcamp management, upload preflight | Claude Sonnet 4.6 |
| **Intake** | Receives new music, routes it into the system | Claude Sonnet 4.6 |

And before anything ships, every track faces **the Roundtable** — four agents modeled on real label legends, each with a veto lens:

| Judge | Lens | Model |
|---|---|---|
| **Rick Rubin** | Creative catalyst — does it serve the song? | Claude Opus 4.6 |
| **Sylvia Rhone** | Cultural authenticator — is it true? | Claude Sonnet 4.6 |
| **Craig Kallman** | Early conviction scout — would I sign this today? | Claude Sonnet 4.6 |
| **John Janick** | Vision gatekeeper — does it fit the arc? | Claude Sonnet 4.6 |

The pipeline underneath: audio analysis on Gemini 3.1 Pro, lyrics/artwork review on Gemini 3.5 Flash, verdict synthesis on Claude Sonnet 4.5, SMS intent parsing on Claude Sonnet 5 — all via the same one key, all swappable (`OPENROUTER_AGENT_MODEL`, `OPENROUTER_AUDIO_MODEL`, or per-agent in `agents/<name>/tools.yaml`).

Every outbound email or upload goes through draft → artist approval → send. Agents never publish on their own.

## What it does

- **Listens to your exports** — a file watcher catches every bounce from your DAW, fingerprints it, registers it in the catalog, and drops a session event on your Google Calendar
- **Hears the music** — audio analysis pipeline: stem separation (Demucs), transcription (faster-whisper), BPM/key/loudness (librosa, pyloudnorm), version similarity scoring
- **Runs release cycles** — T-4 weeks through release day, with milestones as real calendar events and SMS nudges
- **Convenes a listening panel** — sends candidate tracks to trusted humans over iMessage, collects and catalogs verdicts
- **Works on a schedule** — 13 cron jobs drive daily agent routines ([AGENT_SCHEDULE.md](AGENT_SCHEDULE.md))
- **Talks to the world through MCP** — Google Calendar, iMessage, browser automation, and research tools are wired into agent profiles as tools; the system itself is also exposed as an MCP server (`mcp_server.py`) and an HTTP API (`http_api.py`)
- **Has a face** — a Tauri desktop app for catalog, sessions, and release dashboards

## How it flows

```mermaid
flowchart LR
    EXPORT[🎵 DAW export] --> WATCH[File watcher]
    WATCH --> DB[(hermes.db)]
    WATCH --> ANALYSIS[Audio analysis<br/>stems · lyrics · BPM/key · similarity]
    ANALYSIS --> DB
    DB --> RT{{The Roundtable<br/>Rubin · Rhone · Kallman · Janick}}
    RT --> VERDICT[Verdict synthesis]
    VERDICT --> STAFF[Label staff<br/>Ravi · Dez · Maren · Sable]
    STAFF <-->|SMS: drafts, nudges,<br/>approvals| ARTIST([you])
    STAFF --> RELEASE[Release cycle<br/>calendar milestones · artwork · Bandcamp]
    STAFF -.MCP tools.- WORLD[Calendar · iMessage<br/>browser · research]
    DB --> APP[Desktop app / HTTP API]
```

Nothing ships without you: agents draft, you approve by text, then they execute.

- **Python 3.12**, dependency management via [uv](https://docs.astral.sh/uv/)
- **SQLite** as the single source of truth (Litestream replication supported)
- **Backblaze B2** for optional private audio storage; the repository includes only the three approved example renders
- Deployable to **Render** (`render.yaml`) or run entirely local

## Quickstart

Install [Git](https://git-scm.com/downloads), [uv](https://docs.astral.sh/uv/getting-started/installation/) and [Node.js LTS](https://nodejs.org/en/download) (including npm). On Windows use their Windows installers or `winget install --id Git.Git`, `winget install --id astral-sh.uv` and `winget install --id OpenJS.NodeJS.LTS`. On macOS with Homebrew use `brew install git uv node`. On Linux use the Git and Node.js LTS packages for your distribution and the uv installer. Open a fresh terminal after installation so their commands appear on PATH. The launcher asks uv for Python 3.12 if needed. Each artist supplies their own OpenRouter key for the AI reviews and can independently authorize calendar or voice services.

On macOS/Linux:

```bash
git clone https://github.com/Justinandjohnson/hermes-record-label.git
cd hermes-record-label
./scripts/launch.sh    # installs dependencies if missing, builds the UI, starts local services
# Later: ./scripts/launch.sh --stop
```

On Windows PowerShell:

```powershell
git clone https://github.com/Justinandjohnson/hermes-record-label.git
cd hermes-record-label
.\scripts\launch.ps1
# Later: .\scripts\launch.ps1 -Stop
```

Open [Hermes](http://localhost:8086/). A fresh installation includes three pre-reviewed example tracks: two versions of **spaceshoes** and **gooose**. Select a track and explore its Roundtable review, timeline comments, verdict and revision plan. The examples are bundled locally and require no API key to view or play. To launch without examples, set `HERMES_DEMO=0` before creating a fresh data directory.

To review your own music:

1. Open **Settings → Connect your AI services** and enter your own [OpenRouter API key](https://openrouter.ai/keys). Save and restart Hermes. For spoken agent feedback, optionally configure your own ElevenLabs or Fish Audio key.
2. Return to **Roundtable**, choose **Drop track** and select an audio file. Hermes starts the review pipeline and the results appear in the same Roundtable interface. New reviews use your configured provider credentials.
3. In **Settings**, choose your existing Ableton export folder and optionally its project folder for automatic intake and activity tracking. The label can also accept files in the default inbox. Keep `WATCH_FOLDER` unset to let the saved settings take effect. On Windows only, the launcher includes the floating start/stop overlay. Manually exporting music into the watch folder works across operating systems; direct Ableton GUI bounce automation currently targets Windows Live 12.

![Clean-install Settings screen with unconfigured provider keys](docs/assets/connect-services.png)

Local data, settings and account authorization remain in a per-user directory (`%APPDATA%\ai-record-label` on Windows, `~/Library/Application Support/ai-record-label` on macOS, or `$XDG_DATA_HOME/ai-record-label` / `~/.local/share/ai-record-label` on Linux). Use `AI_RECORD_LABEL_DATA` and `API_PORT` to run an isolated local instance; the launchers default to the loopback network interface. The optional Hermes gateway, Google Drive mount, Cloudflare tunnel, Litestream and B2 vault are unnecessary for standard local operation. Existing hosted macOS deployments can retain their original behavior with `./scripts/launch.sh --deployment` (and `--deployment --stop`).

**Live work tracking:** On Windows, My Data Board measures Ableton foreground intervals with recent keyboard/mouse interaction (within 60 seconds) for an unambiguous indexed main Live Set title. Idle or background intervals and gaps between samples are excluded from the work estimate. An optional locally running RoomBridgeOSC adapter supplies separate playback measurements through a read-only loopback request; the app does not start or configure Ableton. Playback and interaction may overlap, so do not add them together. Live tracking is currently Windows-only; historical project metadata remains available across supported platforms.

Google Calendar is optional. Connect your own Google account using a personal Composio project API key and managed Google Calendar auth configuration, or a configured Google Desktop OAuth client. Hermes creates and uses a dedicated calendar. Provider keys and account authorization stay in the local installation; do not share keys or tokens. See [Google Calendar setup](docs/GOOGLE_CALENDAR.md) for the connection flow.

The Windows workflow has been exercised locally. macOS/Linux launchers use the same Python watcher, HTTP API, database migrations and web UI; platform-specific runtime acceptance is still required there.

Run the tests:

```bash
./scripts/run_tests.sh
```

## Docs

- [FEATURES.md](FEATURES.md) — the full feature map and the label-history research behind it
- [AGENT_SCHEDULE.md](AGENT_SCHEDULE.md) — what each agent does and when
- [OPERATIONS.md](OPERATIONS.md) — running it day to day
- [STEM_SEPARATION.md](STEM_SEPARATION.md) — the audio pipeline in depth

## Why

I'm a producer ([Young Denzel](https://just-inn-case.bandcamp.com/)) and an applied AI engineer. Independent artists do the work of an entire label staff alone, badly, at 1am. I studied how the great labels actually operated and hired agents to do those jobs instead.

## License

[MIT](LICENSE)
