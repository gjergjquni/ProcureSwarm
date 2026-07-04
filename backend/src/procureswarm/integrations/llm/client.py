"""Unified LLM client: Vultr Serverless Inference first, then OpenRouter / Google."""

from __future__ import annotations

import json
import logging
import re
from typing import Any

import httpx

from procureswarm.config import Settings

logger = logging.getLogger(__name__)


def extract_message_text(message: dict[str, Any]) -> str:
    """Pull final answer from OpenAI-style message (handles reasoning-only models)."""
    content = message.get("content")
    if isinstance(content, str) and content.strip():
        return content.strip()
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, dict) and part.get("type") == "text":
                parts.append(part.get("text", ""))
            elif isinstance(part, str):
                parts.append(part)
        joined = "\n".join(parts).strip()
        if joined:
            return joined

    # Reasoning models sometimes only fill reasoning_* — prefer a JSON object if present
    for key in ("reasoning_content", "reasoning"):
        val = message.get(key)
        if not isinstance(val, str) or not val.strip():
            continue
        text = val.strip()
        json_match = re.search(r"\{[\s\S]*\}", text)
        if json_match:
            return json_match.group(0)
        paras = [p.strip() for p in text.split("\n\n") if p.strip()]
        if paras:
            return paras[-1]
        return text
    return ""


def parse_json_response(text: str) -> dict[str, Any]:
    """Extract a JSON object from model output."""
    text = text.strip()
    if not text:
        raise ValueError("Empty model response")

    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", text, re.IGNORECASE)
    if fence:
        text = fence.group(1).strip()

    try:
        data = json.loads(text)
        if isinstance(data, dict):
            return data
    except json.JSONDecodeError:
        pass

    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        data = json.loads(text[start : end + 1])
        if isinstance(data, dict):
            return data
    raise ValueError(f"Could not parse JSON from model response: {text[:300]}")


class LLMClient:
    """Vultr-first chat client with fallback providers."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str | None = None,
        temperature: float = 0.2,
        max_tokens: int = 2048,
        json_mode: bool = False,
        purpose: str = "chat",
    ) -> str:
        if not self.settings.use_live_llm:
            return self._offline_stub(messages, json_mode=json_mode)

        errors: list[str] = []

        # 1) Vultr
        try:
            return await self._vultr_chat(
                messages,
                model=model or self._model_for(purpose),
                temperature=temperature,
                max_tokens=max_tokens,
            )
        except Exception as exc:  # noqa: BLE001
            errors.append(f"vultr: {exc}")
            logger.warning("Vultr chat failed: %s", exc)

        # 2) OpenRouter
        if self.settings.openrouter_api_key:
            try:
                return await self._openrouter_chat(
                    messages,
                    model=self.settings.openrouter_model,
                    temperature=temperature,
                    max_tokens=max_tokens,
                )
            except Exception as exc:  # noqa: BLE001
                errors.append(f"openrouter: {exc}")
                logger.warning("OpenRouter chat failed: %s", exc)

        # 3) Google AI Studio (Gemini)
        if self.settings.google_ai_api_key:
            try:
                return await self._google_chat(
                    messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                )
            except Exception as exc:  # noqa: BLE001
                errors.append(f"google: {exc}")
                logger.warning("Google AI chat failed: %s", exc)

        raise RuntimeError("All LLM providers failed: " + "; ".join(errors))

    async def chat_json(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str | None = None,
        temperature: float = 0.15,
        max_tokens: int = 2500,
        purpose: str = "reasoning",
    ) -> dict[str, Any]:
        # Encourage JSON-only output
        msgs = list(messages)
        if msgs and msgs[0].get("role") == "system":
            msgs[0] = {
                **msgs[0],
                "content": msgs[0]["content"]
                + "\n\nRespond with a single valid JSON object only. No markdown fences, no commentary.",
            }
        else:
            msgs.insert(
                0,
                {
                    "role": "system",
                    "content": "Respond with a single valid JSON object only. No markdown fences, no commentary.",
                },
            )

        text = await self.chat(
            msgs,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            json_mode=True,
            purpose=purpose,
        )
        try:
            return parse_json_response(text)
        except ValueError:
            # One repair attempt
            repair = await self.chat(
                [
                    {
                        "role": "system",
                        "content": "Convert the following into a single valid JSON object. Output JSON only.",
                    },
                    {"role": "user", "content": text[:6000]},
                ],
                model=self.settings.vultr_chat_model,
                temperature=0.0,
                max_tokens=2000,
                purpose="chat",
            )
            return parse_json_response(repair)

    def _model_for(self, purpose: str) -> str:
        if purpose == "reasoning":
            return self.settings.vultr_reasoning_model
        if purpose == "negotiation":
            return self.settings.vultr_negotiation_model
        return self.settings.vultr_chat_model

    async def _vultr_chat(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str,
        temperature: float,
        max_tokens: int,
    ) -> str:
        from procureswarm.integrations.vultr.auth import get_cached_inference_key, resolve_inference_api_key

        api_key = await get_cached_inference_key(self.settings)
        if not api_key:
            api_key = self.settings.vultr_inference_api_key or await resolve_inference_api_key(self.settings)

        payload = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        async with httpx.AsyncClient(timeout=120.0) as client:
            resp = await client.post(
                f"{self.settings.vultr_inference_base_url.rstrip('/')}/chat/completions",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
            resp.raise_for_status()
            data = resp.json()
            message = data["choices"][0]["message"]
            text = extract_message_text(message)
            if not text:
                raise RuntimeError(f"Empty content from Vultr model {model}")
            return text

    async def _openrouter_chat(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str,
        temperature: float,
        max_tokens: int,
    ) -> str:
        async with httpx.AsyncClient(timeout=120.0) as client:
            resp = await client.post(
                f"{self.settings.openrouter_base_url.rstrip('/')}/chat/completions",
                headers={
                    "Authorization": f"Bearer {self.settings.openrouter_api_key}",
                    "Content-Type": "application/json",
                    "HTTP-Referer": "https://procureswarm.local",
                    "X-Title": "ProcureSwarm",
                },
                json={
                    "model": model,
                    "messages": messages,
                    "temperature": temperature,
                    "max_tokens": max_tokens,
                },
            )
            resp.raise_for_status()
            data = resp.json()
            return extract_message_text(data["choices"][0]["message"])

    async def _google_chat(
        self,
        messages: list[dict[str, Any]],
        *,
        temperature: float,
        max_tokens: int,
    ) -> str:
        # Google AI Studio / Gemini generateContent
        system_parts = [m["content"] for m in messages if m.get("role") == "system"]
        contents = []
        for m in messages:
            if m.get("role") == "system":
                continue
            role = "user" if m.get("role") == "user" else "model"
            contents.append({"role": role, "parts": [{"text": m["content"]}]})

        body: dict[str, Any] = {
            "contents": contents,
            "generationConfig": {
                "temperature": temperature,
                "maxOutputTokens": max_tokens,
            },
        }
        if system_parts:
            body["systemInstruction"] = {"parts": [{"text": "\n".join(system_parts)}]}

        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"gemini-2.0-flash:generateContent?key={self.settings.google_ai_api_key}"
        )
        async with httpx.AsyncClient(timeout=120.0) as client:
            resp = await client.post(url, json=body)
            resp.raise_for_status()
            data = resp.json()
            parts = data["candidates"][0]["content"]["parts"]
            return "\n".join(p.get("text", "") for p in parts).strip()

    def _offline_stub(self, messages: list[dict[str, Any]], *, json_mode: bool) -> str:
        user = next((m["content"] for m in reversed(messages) if m.get("role") == "user"), "")
        if json_mode or "JSON" in user:
            return json.dumps(
                {
                    "summary": "Offline procurement plan",
                    "retrieval_plan": [
                        {"stage": "PLANNING", "query": "IT hardware procurement policy"},
                        {"stage": "NEGOTIATION", "query": "supplier contract warranty terms"},
                        {"stage": "FINANCE", "query": "invoice laptop fleet costs"},
                        {"stage": "RISK", "query": "supplier risk delivery reliability"},
                        {"stage": "COMPLIANCE", "query": "preferred vendor tier ESG"},
                    ],
                    "explanation": "Offline stub — enable live LLM keys for real agents.",
                }
            )
        return "Offline analysis complete."
