from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = PROJECT_ROOT / ".env"
if ENV_PATH.exists():
    load_dotenv(dotenv_path=ENV_PATH, override=True)


class LLMClient:
    """Provider-based async LLM wrapper (gemini | openai | anthropic) with 5s timeout, cache, and None fallback."""

    def __init__(
        self,
        provider: str | None = None,
        api_key: str | None = None,
        enabled: bool | None = None,
        model: str | None = None,
        timeout_s: float = 5.0,
        client: Any = None,
    ) -> None:
        self.provider = (provider or os.getenv("LLM_PROVIDER", "gemini")).strip().lower()
        if api_key is not None:
            self.api_key = api_key
        elif self.provider == "gemini":
            self.api_key = os.getenv("GEMINI_API_KEY", "")
        elif self.provider == "anthropic":
            self.api_key = os.getenv("ANTHROPIC_API_KEY", "")
        else:
            self.api_key = os.getenv("OPENAI_API_KEY", "")

        if enabled is not None:
            self.enabled = enabled
        else:
            raw_flag = os.getenv("LLM_ENABLED", "").strip().strip('"').strip("'").lower()
            if raw_flag == "":
                self.enabled = bool(self.api_key)
            else:
                self.enabled = raw_flag in ("1", "true", "yes")

        default_model = (
            "gemini-2.5-flash"
            if self.provider == "gemini"
            else "claude-sonnet-5-5"
            if self.provider == "anthropic"
            else "gpt-4o-mini"
        )
        self.model = model or os.getenv("LLM_MODEL", default_model)
        self.timeout_s = timeout_s
        self._client = client
        self._cache: dict[tuple[str, str, str, str, str], str] = {}
        self.last_fallback_reason: str = ""

    def status(self) -> dict[str, Any]:
        reason = self.last_fallback_reason
        if not reason:
            if not self.api_key:
                reason = "LLM off: no API key"
            elif not self.enabled:
                reason = "LLM off: disabled flag"
            else:
                reason = "ready"
        return {
            "enabled": self.enabled,
            "provider": self.provider,
            "model": self.model,
            "key_present": bool(self.api_key),
            "key_length": len(self.api_key),
            "env_file_found": ENV_PATH.exists(),
            "env_file_path": str(ENV_PATH),
            "reason": reason,
        }

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        if self.provider == "gemini":
            from google import genai

            self._client = genai.Client(api_key=self.api_key)
        elif self.provider == "anthropic":
            import anthropic

            self._client = anthropic.AsyncAnthropic(
                api_key=self.api_key, timeout=self.timeout_s
            )
        else:
            import openai

            self._client = openai.AsyncOpenAI(
                api_key=self.api_key, timeout=self.timeout_s
            )
        return self._client

    async def complete(
        self,
        prompt: str,
        *,
        fast: bool = False,
        system: str = "",
        max_tokens: int = 256,
        response_schema: Any = None,
    ) -> str | None:
        if not self.enabled:
            self.last_fallback_reason = "LLM off: disabled"
            return None
        if not self.api_key:
            self.last_fallback_reason = "LLM off: no API key"
            return None

        schema_name = getattr(response_schema, "__name__", "") if response_schema else ""
        cache_key = (self.provider, self.model, system, prompt, schema_name)
        if cache_key in self._cache:
            return self._cache[cache_key]

        try:
            client = self._get_client()
            if self.provider == "gemini":
                config: dict[str, Any] = {"max_output_tokens": max_tokens}
                if system:
                    config["system_instruction"] = system
                if response_schema is not None:
                    config["response_mime_type"] = "application/json"
                    config["response_schema"] = response_schema
                resp = await asyncio.wait_for(
                    client.aio.models.generate_content(
                        model=self.model,
                        contents=prompt,
                        config=config,
                    ),
                    timeout=self.timeout_s,
                )
                text = (resp.text or "").strip()
            elif self.provider == "anthropic":
                resp = await asyncio.wait_for(
                    client.messages.create(
                        model=self.model,
                        max_tokens=max_tokens,
                        system=system,
                        messages=[{"role": "user", "content": prompt}],
                    ),
                    timeout=self.timeout_s,
                )
                text = resp.content[0].text.strip()
            else:
                messages = []
                if system:
                    messages.append({"role": "system", "content": system})
                messages.append({"role": "user", "content": prompt})
                resp = await asyncio.wait_for(
                    client.chat.completions.create(
                        model=self.model,
                        max_tokens=max_tokens,
                        messages=messages,
                    ),
                    timeout=self.timeout_s,
                )
                text = (resp.choices[0].message.content or "").strip()

            if not text:
                self.last_fallback_reason = "LLM fallback: empty response"
                return None
            self.last_fallback_reason = ""
            self._cache[cache_key] = text
            return text
        except ImportError:
            self.last_fallback_reason = "LLM fallback: import error"
            return None
        except asyncio.TimeoutError:
            self.last_fallback_reason = "LLM fallback: timeout"
            return None
        except Exception:
            self.last_fallback_reason = "LLM fallback: API error"
            return None
