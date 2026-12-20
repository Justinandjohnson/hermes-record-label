# Adversarial product review — 2026-08-30

## Release blockers

1. **The real pipeline is currently credit-blocked.** Run
   `20260830T161941Z-b6f60a972d` used the real 99-second `treees.mp3` and failed at
   the first Gemini audio request with OpenRouter HTTP 402 (audio requires at least
   $0.50 balance). The harness correctly returned `partial_action`; it did not hide
   the failure or substitute data.
2. **No browser E2E suite covers the main user journey.** The VAD probe is real, but
   route navigation, drop → analysis → conversation → queue → approval still needs a
   repeatable browser test with a running production server.
3. **Provider availability is a single point of failure.** Analysis stops before
   stems, features, segments, and the meeting when the first multimodal call fails.
   Expose provider readiness before intake and retain retryable queue state.

## Product and logic findings

- Eight top-level pages split one release decision across unrelated destinations.
  The shell is now four pages: **Roundtable**, **Queue**, **Library**, **Settings**.
  Library contains Releases, Wave Vault, Insights, and Sessions; old URLs redirect.
- Queue is the operational truth. Agent speech alone cannot complete an eval; the
  harness requires persisted analysis, artifacts, transitions, voices, and actions.
- The quality gate used structural heuristics only. It now has an independent live
  audio judge that hears the same song and grades the actual persisted responses.
- Environment tests assumed macOS paths on Windows, creating 12 false failures.
  Platform-specific integrations now skip explicitly and the Windows data/venv paths
  are correct.
- The production JS bundle reports chunks above 500 kB. This is a performance risk,
  not a correctness blocker; lazy-load the graph and library subviews next.

## MiniMax decision

- MiniMax Music 3 is an open-weight **music generator**, not a listening/critique
  model. The official repository is 57.4 GB. This machine (RTX 3080 10 GB, 16 GB RAM)
  cannot serve it usefully, and it cannot replace Gemini segment perception.
- The correct seam is: Gemini hears the track and persists timed observations;
  MiniMax text reasoning consumes those observations as the named agents.
- Agent reasoning now accepts an OpenAI-compatible local/LAN endpoint through
  `AGENT_LLM_BASE_URL`, `AGENT_LLM_API_KEY`, and `OPENROUTER_AGENT_MODEL`. This also
  supports a larger Tailscale-connected inference machine. Do not enable it until a
  compatible MiniMax chat server is actually running and passes the full harness.

## Verification

- Frontend production build: pass.
- Focused dispatcher/roundtable/action tests: 48 passed.
- Full Python suite: 353 passed, 9 skipped before platform correction; 12 failures
  were all macOS infrastructure assumptions. Corrected infra subset: 12 passed,
  16 explicit skips.
- Real pipeline: honest fail at live provider credit gate; report saved under
  `eval-results/20260830T161941Z-b6f60a972d/report.json`.
