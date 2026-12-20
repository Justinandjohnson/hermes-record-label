---
name: roundtable
description: Orchestrate evidence-grounded autonomous A&R review and artist-owned decisions for each new track.
---

# Roundtable orchestration

The label's dispatcher runs this protocol automatically after a new export or app upload. This file is the operating contract for its implementation in `coordination/dispatcher.py` and `coordination/verdict_synthesizer.py`.

## 1. Establish the evidence

- Register the track version and complete audio analysis. Preserve the source and catalog identity.
- Use actual analysis, timed segments, available lyrics, production features and previous release context. Record limitations and gaps. First-listen agents receive the same analysis evidence independently; they are separate creative opinions, not separate audio model calls or human ears.
- Never invent a timestamp, lyric, instrument, cultural origin, sonic characteristic or consensus. Label subjective interpretation and advice as such.

## 2. Independent first listens

Each required member speaks from a distinct lane without seeing the other first takes. No selector is needed for the mandatory roster.

- Craig Kallman: immediate conviction, memorable hook, differentiation and listener retention.
- Ravi: production craft, arrangement, mix, performance and actionable fixes anchored in musical moments.
- John Janick: the artist's identity, artistic arc and relationship to the larger catalog.
- Sylvia Rhone: audience, cultural and emotional specificity, authenticity and fit.
- Rick Rubin: core emotional intent, what to preserve, and what distracts from it.

Each contributes a strength, weakness or uncertainty, and next move or reason to retain a choice. Do not manufacture disagreement merely to make the exchange longer.

## 3. Moderated discussion

Feed all completed first takes to the moderator. Select a limited number of relevant voices. Respond to the other members by name, compare viewpoints and clarify the most important tradeoffs. Bring in Maren for visual identity and Sable for release readiness when relevant. Ask the artist for missing intent when it affects the recommendation. Avoid echoes and stop when the decision is sufficiently clear.

Dez receives the discussion and initial takes, states the room's direction and opens the floor to the artist.

## 4. Decision and artist handoff

Dez synthesizes the actual feedback, available timed evidence and lyrics into a durable active verdict. Choose SHIP, REVISE, VAULT or MINE_FOR_LOOPS. Match the recommendation to its existing permitted next action. Name the strongest evidence, meaningful disagreement or uncertainty, and what should be protected. For REVISE provide a prioritized plan with exact actionable changes, a supported timestamp/section when available and a description of success. For loop salvage identify supported boundaries and stem choices.

The interface renders the verdict, its reasoning and available revision checklist. Artist approval remains explicit. No automatic publishing, messaging or release execution.

## Completion gates

- Actual audio analysis persisted and all five required first-listen observations completed; no fabricated or empty mandatory responses.
- The discussion and Dez's close are attributable to their respective agents. Optional participants may abstain when their lane adds nothing.
- Structured verdict persisted with one active decision and a matching action; errors remain visible and tracks stay in review until success.
- A real app-drop or watched export reaches the feedback state, its timeline and review are visible in the actual GUI, and the artist can inspect the reasoning and next action.
