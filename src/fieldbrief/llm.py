"""LLM providers. Default is `mock`: a deterministic rules engine, no network, no keys.

`ollama` talks to a local Ollama server; `openai` talks to any OpenAI-compatible local server
(LM Studio, llama.cpp server, vLLM). Nothing here needs a paid API key.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_OLLAMA_URL = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434")
DEFAULT_OPENAI_URL = os.environ.get("OPENAI_BASE_URL", "http://127.0.0.1:1234/v1")
DEFAULT_MODELS = {"mock": "rules-v1", "ollama": "llama3.2:3b", "openai": "llama-3.2-3b-instruct"}


class LLMUnavailable(RuntimeError):
    """The model server could not be reached or kept failing. Callers degrade to rules."""


def _url(u: str) -> str:
    u = u.strip().rstrip("/")
    return u if u.startswith(("http://", "https://")) else "http://" + u


def _get(url: str, timeout: float) -> dict | None:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return json.loads(r.read())
    except Exception:
        return None


def _post(url: str, payload: dict, timeout: float, headers: dict | None = None) -> dict:
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST",
                                 headers={"Content-Type": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


@dataclass
class LLMClient:
    provider: str = "mock"
    model: str = ""
    base_url: str = ""
    timeout_s: float = 120.0
    retries: int = 2
    cache_dir: Path | None = None
    stats: dict = field(default_factory=lambda: {"calls": 0, "cache_hits": 0, "prompt_chars": 0,
                                                 "completion_chars": 0, "errors": 0})

    def __post_init__(self) -> None:
        self.model = self.model or DEFAULT_MODELS[self.provider]
        if not self.base_url:
            self.base_url = DEFAULT_OLLAMA_URL if self.provider == "ollama" else DEFAULT_OPENAI_URL

    @property
    def is_mock(self) -> bool:
        return self.provider == "mock"

    def reachable(self) -> bool:
        if self.is_mock:
            return True
        if self.provider == "ollama":
            return _get(_url(self.base_url) + "/api/tags", 2.0) is not None
        return _get(_url(self.base_url) + "/models", 2.0) is not None

    def describe(self) -> str:
        return "mock (deterministic rules)" if self.is_mock else f"{self.provider}:{self.model}"

    def complete_json(self, system: str, user: str) -> dict:
        """Return a parsed JSON object from the model. Raises LLMUnavailable on transport
        failure after retries, ValueError on unparseable output."""
        if self.is_mock:
            raise RuntimeError("mock provider does not generate text; use the rules engine")
        key = hashlib.sha256(f"{self.provider}|{self.model}|{system}|{user}".encode()).hexdigest()
        if self.cache_dir:
            hit = self.cache_dir / f"{key[:24]}.json"
            if hit.exists():
                self.stats["cache_hits"] += 1
                return json.loads(hit.read_text())
        text = self._call_with_retries(system, user)
        self.stats["prompt_chars"] += len(system) + len(user)
        self.stats["completion_chars"] += len(text)
        obj = parse_json_object(text)
        if self.cache_dir:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            (self.cache_dir / f"{key[:24]}.json").write_text(json.dumps(obj))
        return obj

    def _call_with_retries(self, system: str, user: str) -> str:
        last: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                self.stats["calls"] += 1
                return self._call(system, user)
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
                last = e
                self.stats["errors"] += 1
                time.sleep(min(2**attempt, 4) * 0.5)
        raise LLMUnavailable(
            f"{self.describe()} unreachable after {self.retries + 1} tries: {last}")

    def _call(self, system: str, user: str) -> str:
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        if self.provider == "ollama":
            data = _post(_url(self.base_url) + "/api/chat", {
                "model": self.model, "messages": messages, "stream": False, "format": "json",
                "keep_alive": "30m", "options": {"temperature": 0, "num_predict": 400,
                                                 "num_ctx": 4096},
            }, self.timeout_s)
            return data["message"]["content"]
        data = _post(_url(self.base_url) + "/chat/completions", {
            "model": self.model, "messages": messages, "temperature": 0, "max_tokens": 400,
            "response_format": {"type": "json_object"},
        }, self.timeout_s, {"Authorization": f"Bearer {os.environ.get('LMSTUDIO_API_KEY', 'x')}"})
        return data["choices"][0]["message"]["content"]


def parse_json_object(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):
        text = text.strip("`").removeprefix("json").strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError(f"no JSON object in model output: {text[:120]!r}")
    return json.loads(text[start : end + 1])
