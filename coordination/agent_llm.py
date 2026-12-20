"""The single model path every named agent speaks through.

Judgment and creative text work runs as a named agent: the agent's SOUL.md
is the system prompt and the shared agent model (qwen/qwen3.8-27b by
default, OPENROUTER_AGENT_MODEL to override) is the voice. Pipeline
functions collect context, ask their agent, and parse the result — they do
not call OpenRouter directly.

Perception stays in tools: audio, vision, STT, TTS, and image models cannot
be a text agent, so they live in their own clients (gemini_client,
nano_banana_client, tts) and are used by agents, never in place of them.
"""

from __future__ import annotations

import asyncio
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

OPENROUTER_CHAT_URL = "https://openrouter.ai/api/v1/chat/completions"
AGENT_MODEL = "qwen/qwen3.8-27b"

_AGENTS_ROOT = Path(__file__).resolve().parents[1] / "agents"


class AgentLLMError(Exception):
    """Raised when a named-agent model call fails for a recoverable reason."""


def agent_model() -> str:
    return (
        os.environ.get("OPENROUTER_AGENT_MODEL", AGENT_MODEL).strip() or AGENT_MODEL
    )


def agent_chat_url() -> str:
    """OpenAI-compatible endpoint for agent reasoning (cloud or local server)."""
    return (
        os.environ.get("AGENT_LLM_BASE_URL", OPENROUTER_CHAT_URL).strip()
        or OPENROUTER_CHAT_URL
    )


def _soul_path(agent: str) -> Path:
    path = _AGENTS_ROOT / agent / "SOUL.md"
    if not path.is_file():
        raise AgentLLMError(f"Unknown agent {agent!r}: no SOUL.md at {path}")
    return path


def agent_api_key(api_key: str | None = None) -> str:
    key = (
        api_key
        or os.environ.get("AGENT_LLM_API_KEY")
        or os.environ.get("OPENROUTER_API_KEY")
        or ("local" if agent_chat_url() != OPENROUTER_CHAT_URL else "")
    ).strip()
    if not key:
        raise AgentLLMError("OPENROUTER_API_KEY is not set")
    return key


def _system_prompt(agent: str, system_extra: str) -> str:
    soul = _soul_path(agent).read_text(encoding="utf-8")
    if system_extra:
        return f"{soul}\n\n---\n\n{system_extra}"
    return soul


async def agent_complete(
    agent: str,
    prompt: str,
    *,
    system_extra: str = "",
    temperature: float = 0.6,
    max_tokens: int | None = None,
    response_format_json: bool = False,
    timeout: float = 120.0,
    api_key: str | None = None,
) -> str:
    """One model call as the named agent. Returns the raw message content."""
    body: dict[str, object] = {
        "model": agent_model(),
        "messages": [
            {"role": "system", "content": _system_prompt(agent, system_extra)},
            {"role": "user", "content": prompt},
        ],
        "temperature": temperature,
    }
    if max_tokens is not None:
        body["max_tokens"] = max_tokens
    if response_format_json:
        body["response_format"] = {"type": "json_object"}
    key = agent_api_key(api_key)
    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.post(
            agent_chat_url(),
            headers={
                "Authorization": f"Bearer {key}",
                "Content-Type": "application/json",
            },
            json=body,
        )
        response.raise_for_status()
        data = response.json()
    try:
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise AgentLLMError(f"Unexpected OpenRouter shape: {data}") from exc
    if content is None or not str(content).strip():
        raise AgentLLMError(
            "Model returned empty content — a reasoning model likely spent the "
            "token budget thinking; raise max_tokens"
        )
    return content


def agent_complete_sync(
    agent: str,
    prompt: str,
    **kwargs: object,
) -> str:
    """Synchronous entry for callers outside an event loop."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(agent_complete(agent, prompt, **kwargs))
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, agent_complete(agent, prompt, **kwargs)).result()
