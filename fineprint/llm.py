"""OpenAI structured-output client with stdlib .env loader, cost tracking, and JSONL cache."""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from openai import OpenAI

DEFAULT_MODEL = "gpt-6.2-sol"

# List prices per 1M tokens (USD, input/output) as published Dec 2026. Override with
# FINEPRINT_PRICE_INPUT / FINEPRINT_PRICE_OUTPUT for any other model or endpoint.
MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "gpt-6.2-sol": (2.00, 10.00),
    "gpt-6.2-astra": (8.00, 40.00),
    "gpt-6.1-terra": (1.00, 5.00),
}
DEFAULT_PRICING_PER_1M: tuple[float, float] = (2.00, 10.00)  # unknown model: assume gpt-6.2-sol rates

_ENV_LOADED = False


def repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def load_dotenv(env_path: Path | None = None) -> None:
    """Tiny stdlib .env loader (no python-dotenv). Never prints or logs secret values."""
    global _ENV_LOADED
    if _ENV_LOADED and env_path is None:
        return
    path = env_path or (repo_root() / ".env")
    if path.is_file():
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in {"'", '"'}:
                val = val[1:-1]
            if key:
                os.environ.setdefault(key, val)
    if env_path is None:
        _ENV_LOADED = True


def get_model_name(model: str | None = None) -> str:
    load_dotenv()
    return model or os.environ.get("FINEPRINT_MODEL") or DEFAULT_MODEL


def estimate_cost_usd(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    in_env = os.environ.get("FINEPRINT_PRICE_INPUT")
    out_env = os.environ.get("FINEPRINT_PRICE_OUTPUT")
    if in_env and out_env:
        in_rate, out_rate = float(in_env), float(out_env)
    else:
        in_rate, out_rate = MODEL_PRICING_PER_1M.get(model, DEFAULT_PRICING_PER_1M)
    cost = (prompt_tokens * in_rate + completion_tokens * out_rate) / 1_000_000.0
    return round(cost, 6)


def make_cache_key(model: str, prompt: str, doc_text: str) -> str:
    h = hashlib.sha256()
    h.update(model.encode("utf-8"))
    h.update(b"\n---PROMPT---\n")
    h.update(prompt.encode("utf-8"))
    h.update(b"\n---DOC---\n")
    h.update(doc_text.encode("utf-8"))
    return h.hexdigest()


@dataclass
class LLMResult:
    data: dict[str, Any]
    model: str
    cost_usd: float
    latency_s: float
    cached: bool
    prompt_tokens: int = 0
    completion_tokens: int = 0


_CACHE_WRITE_LOCK = threading.Lock()


class ResponseCache:
    """Append-only JSONL cache keyed by sha256(model + prompt + doc_text)."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (repo_root() / "cache" / "llm_cache.jsonl")
        self._entries: dict[str, dict[str, Any]] | None = None

    def _load(self) -> dict[str, dict[str, Any]]:
        if self._entries is not None:
            return self._entries
        entries: dict[str, dict[str, Any]] = {}
        if self.path.is_file():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                    k = rec.get("key")
                    if isinstance(k, str):
                        entries[k] = rec
                except json.JSONDecodeError:
                    continue
        self._entries = entries
        return entries

    def get(self, key: str) -> dict[str, Any] | None:
        return self._load().get(key)

    def put(self, key: str, record: dict[str, Any]) -> None:
        entry = {"key": key, **record}
        with _CACHE_WRITE_LOCK:  # bids are extracted in parallel threads
            self._load()[key] = entry
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


def call_structured(
    *,
    system_prompt: str,
    user_text: str,
    schema_name: str,
    json_schema: dict[str, Any],
    model: str | None = None,
    offline: bool = False,
    cache_path: Path | None = None,
) -> LLMResult:
    """Call OpenAI chat completions with strict json_schema and persistent JSONL cache."""
    load_dotenv()
    model_name = get_model_name(model)
    cache = ResponseCache(cache_path)
    key = make_cache_key(model_name, system_prompt, user_text)

    cached = cache.get(key)
    if cached is not None:
        return LLMResult(
            data=cached["data"],
            model=cached.get("model", model_name),
            # Replayed: report what the original live call cost and took, flagged by cached=True.
            cost_usd=float(cached.get("cost_usd", 0.0)),
            latency_s=float(cached.get("latency_s", 0.0)),
            cached=True,
            prompt_tokens=int(cached.get("prompt_tokens", 0)),
            completion_tokens=int(cached.get("completion_tokens", 0)),
        )

    api_key = os.environ.get("OPENAI_API_KEY", "").strip()
    if offline or not api_key:
        reason = "offline mode enabled" if offline else "OPENAI_API_KEY is not set"
        raise RuntimeError(
            f"LLM cache miss ({reason}) for model '{model_name}'. "
            f"Set OPENAI_API_KEY in .env or populate {cache.path}."
        )

    base_url = os.environ.get("OPENAI_BASE_URL", "").strip() or None
    client = OpenAI(api_key=api_key, base_url=base_url)

    t0 = time.perf_counter()
    kwargs: dict[str, Any] = {
        "model": model_name,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_text},
        ],
        "response_format": {
            "type": "json_schema",
            "json_schema": {
                "name": schema_name,
                "strict": True,
                "schema": json_schema,
            },
        },
    }

    response = client.chat.completions.create(**kwargs)
    latency_s = round(time.perf_counter() - t0, 3)

    content = response.choices[0].message.content or "{}"
    data = json.loads(content)

    usage = response.usage
    prompt_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
    completion_tokens = int(getattr(usage, "completion_tokens", 0) or 0)
    cost_usd = estimate_cost_usd(model_name, prompt_tokens, completion_tokens)

    cache.put(
        key,
        {
            "model": model_name,
            "data": data,
            "cost_usd": cost_usd,
            "latency_s": latency_s,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
        },
    )

    return LLMResult(
        data=data,
        model=model_name,
        cost_usd=cost_usd,
        latency_s=latency_s,
        cached=False,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
    )
