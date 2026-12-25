"""Thin LLM client for repair and live replay. Temperature 0, allowlisted proxy only."""

from __future__ import annotations

from urllib.parse import urlparse

import httpx

from app.config import Settings
from app.errors import SourceUnavailableError


class LLMClient:
    """Minimal JSON-returning LLM client behind one interface for tests to mock."""

    def __init__(
        self,
        provider: str = "",
        api_key: str = "",
        model: str = "",
        base_url: str = "",
        allowlist: list[str] | None = None,
        client: httpx.Client | None = None,
    ) -> None:
        self.provider = provider.lower()
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.allowlist = allowlist or []
        self._client = client or httpx.Client(timeout=60.0)

    def available(self) -> bool:
        """Return True when the client has enough configuration to call a model."""
        return bool(self.provider and self.api_key and self.model)

    def _allowed(self, url: str) -> bool:
        if not self.allowlist:
            return False
        if "*" in self.allowlist:
            return True
        host = urlparse(url).netloc.lower()
        return any(item.lower() in host or host in item.lower() for item in self.allowlist)

    def complete_json(self, system: str, user: str) -> dict:
        """Call the configured chat model at temperature 0 and parse a JSON object reply."""
        if not self.available():
            raise SourceUnavailableError("No LLM provider configured (LLM_PROVIDER/LLM_API_KEY/LLM_MODEL)")
        if self.provider in ("openai", "openai-compatible", "groq", "openrouter", "together"):
            base = self.base_url or "https://api.openai.com/v1"
            url = f"{base}/chat/completions"
            if not self._allowed(url):
                raise SourceUnavailableError(
                    "LLM endpoint is not in LLM_PROXY_ALLOWLIST", details={"url_host": urlparse(url).netloc}
                )
            response = self._client.post(
                url,
                headers={"Authorization": f"Bearer {self.api_key}"},
                json={
                    "model": self.model,
                    "temperature": 0,
                    "messages": [
                        {"role": "system", "content": system},
                        {"role": "user", "content": user},
                    ],
                },
            )
            response.raise_for_status()
            content = response.json()["choices"][0]["message"]["content"]
        elif self.provider == "gemini":
            base = self.base_url or "https://generativelanguage.googleapis.com/v1beta"
            url = f"{base}/models/{self.model}:generateContent"
            if not self._allowed(url):
                raise SourceUnavailableError(
                    "LLM endpoint is not in LLM_PROXY_ALLOWLIST", details={"url_host": urlparse(url).netloc}
                )
            response = self._client.post(
                url,
                headers={"x-goog-api-key": self.api_key},
                json={
                    "systemInstruction": {"parts": [{"text": system}]},
                    "contents": [{"parts": [{"text": user}]}],
                    "generationConfig": {"temperature": 0, "responseMimeType": "application/json"},
                },
            )
            response.raise_for_status()
            content = response.json()["candidates"][0]["content"]["parts"][0]["text"]
        else:
            raise SourceUnavailableError(f"Unsupported LLM_PROVIDER '{self.provider}'")

        import json

        text = content.strip()
        if text.startswith("```"):
            text = text.strip("`")
            if text.lower().startswith("json"):
                text = text[4:]
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise SourceUnavailableError("LLM returned invalid JSON") from exc


def get_llm_client(settings: Settings) -> LLMClient:
    """Build an LLM client from settings."""
    return LLMClient(
        provider=settings.llm_provider,
        api_key=settings.llm_api_key,
        model=settings.llm_model,
        base_url=settings.llm_base_url,
        allowlist=settings.llm_proxy_allowlist,
    )
