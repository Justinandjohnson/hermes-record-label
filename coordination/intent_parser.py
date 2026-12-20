"""Classify artist SMS intent — Dez reads the message (manager agent).

Parses inbound artist messages to determine intent (approve, reject, revise,
delay, question, casual) with a confidence threshold.  Below 0.8 confidence
the result is ``needs_clarification``.
"""

from __future__ import annotations

import enum
import json
import logging
from datetime import date
from typing import Any

import httpx
from pydantic import BaseModel, Field

from coordination.agent_llm import AgentLLMError, agent_complete

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Intent types
# ---------------------------------------------------------------------------

class IntentType(str, enum.Enum):
    APPROVE = "approve"
    REJECT = "reject"
    REVISE = "revise"
    DELAY = "delay"
    RELEASE_DATE = "release_date"
    QUESTION = "question"
    CASUAL = "casual"
    NEEDS_CLARIFICATION = "needs_clarification"


class Intent(BaseModel):
    """Parsed intent from an artist message."""

    intent_type: IntentType
    confidence: float = Field(ge=0.0, le=1.0)
    extracted_data: dict[str, Any] = Field(
        default_factory=dict,
        description="Structured data extracted from the message (e.g. date for delay)",
    )
    raw_message: str = ""
    reasoning: str = ""


# ---------------------------------------------------------------------------
# Classification prompt
# ---------------------------------------------------------------------------

_CLASSIFICATION_INSTRUCTIONS = """\
You are classifying an artist's SMS message in the context of a record label \
release pipeline.  The artist is responding to feedback about their track.

Classify the message into exactly one intent:
- approve: Artist wants to proceed / ship it / it's good / green light
- reject: Artist wants to scrap / abandon / start over entirely
- revise: Artist wants to make changes / needs work / will fix it
- delay: Artist wants more time / push back timeline / give me until [date]
- release_date: Artist sets or confirms the release / drop date for the track
- question: Artist is asking a question about feedback or process
- casual: Greeting, thank you, or unrelated chatter

Return ONLY valid JSON with this exact schema:
{
  "intent_type": "approve|reject|revise|delay|release_date|question|casual",
  "confidence": 0.0-1.0,
  "extracted_data": {},
  "reasoning": "brief explanation"
}

For "delay" intent, include {"date": "YYYY-MM-DD"} in extracted_data if a date \
is mentioned.  For "release_date" intent, ALWAYS include {"date": "YYYY-MM-DD"} \
in extracted_data using today's date's year when the artist does not name one. \
For "revise" intent, include {"focus_areas": [...]} if the artist \
mentions specific things to fix.

Examples:
- "ship it" → approve (0.95)
- "this is fire let's go" → approve (0.92)
- "needs work on the chorus" → revise (0.90), focus_areas: ["chorus"]
- "give me till friday" → delay (0.88)
- "let's drop it august 30" → release_date (0.92), date filled with current year
- "what did you mean about the bridge?" → question (0.93)
- "hey what's up" → casual (0.95)
- "hmm" → needs lower confidence, likely needs_clarification
"""

CONFIDENCE_THRESHOLD = 0.8


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------


def _clarify(message: str, confidence: float, reasoning: str) -> Intent:
    return Intent(
        intent_type=IntentType.NEEDS_CLARIFICATION,
        confidence=confidence,
        raw_message=message,
        reasoning=reasoning,
    )


def _parse_intent(content: str, original_message: str) -> Intent:
    try:
        text = content.strip()
        if text.startswith("```"):
            text = text.split("\n", 1)[1] if "\n" in text else text[3:]
            if text.endswith("```"):
                text = text[:-3]
            text = text.strip()

        parsed = json.loads(text)
    except (KeyError, IndexError, json.JSONDecodeError) as exc:
        logger.warning("Failed to parse LLM response: %s", exc)
        return _clarify(original_message, 0.0, f"Parse error: {exc}")

    confidence = float(parsed.get("confidence", 0.0))
    intent_type_raw = parsed.get("intent_type", "casual")

    try:
        intent_type = IntentType(intent_type_raw)
    except ValueError:
        logger.warning("Unknown intent type %r", intent_type_raw)
        return _clarify(original_message, 0.0, "Parse error: unknown intent_type")

    if confidence < CONFIDENCE_THRESHOLD:
        return _clarify(
            original_message,
            confidence,
            parsed.get("reasoning", "Below confidence threshold"),
        )

    return Intent(
        intent_type=intent_type,
        confidence=confidence,
        extracted_data=parsed.get("extracted_data", {}),
        raw_message=original_message,
        reasoning=parsed.get("reasoning", ""),
    )


async def classify_artist_intent(message: str, context: str = "") -> Intent:
    """Dez (the manager agent) classifies an inbound artist message.

    Parameters
    ----------
    message:
        The raw SMS text from the artist.
    context:
        Optional context about the current release state (e.g. "Track is
        in FEEDBACK_GIVEN state, A&R sent mix notes yesterday").
    """
    user_content = f"Today is {date.today().isoformat()}.\n\nArtist message: {message!r}"
    if context:
        user_content = f"Context: {context}\n\n{user_content}"

    try:
        content = await agent_complete(
            "manager",
            f"{_CLASSIFICATION_INSTRUCTIONS}\n\n{user_content}",
            temperature=0.1,
            max_tokens=1024,
        )
    except httpx.HTTPStatusError as exc:
        logger.error("OpenRouter API error: %s %s", exc.response.status_code, exc.response.text)
        return _clarify(message, 0.0, f"API error: {exc.response.status_code}")
    except httpx.RequestError as exc:
        logger.error("OpenRouter request failed: %s", exc)
        return _clarify(message, 0.0, f"Request failed: {exc}")
    except AgentLLMError as exc:
        logger.error("Agent call failed: %s", exc)
        return _clarify(message, 0.0, f"Agent error: {exc}")

    return _parse_intent(content, message)
