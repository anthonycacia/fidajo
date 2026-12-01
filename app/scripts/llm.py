"""Local model-server client with primary → fallback routing.

Prefers the GPU host (large context). If it is down, uses optional local fallback(s)
with their own model/num_ctx. Distinguishes EndpointDown (no attempt burned) from
bad model responses (counts as a job attempt).
"""
from __future__ import annotations

import json
import logging
import re
import time

import requests

log = logging.getLogger("jobhunt.llm")


class EndpointDown(Exception):
    """No usable model server (primary and all fallbacks unreachable or model missing)."""


def _endpoint_cfg(base: dict, override: dict | None) -> dict:
    """Merge a fallback block onto primary defaults (timeouts, temperature, etc.)."""
    inherited = {k: base[k] for k in ("request_timeout_s", "temperature", "keep_alive", "health_poll_s", "api_style")
                 if k in base}
    return {**inherited, **(override or {})}


class _Endpoint:
    """One model-server base_url + model + options."""

    def __init__(self, cfg: dict, label: str):
        self.label = label
        base = cfg["base_url"].rstrip("/")
        # Accept OpenAI-style ".../v1" pastes; Ollama native API lives at the host root.
        if base.endswith("/v1"):
            base = base[:-3].rstrip("/")
        self.base = base
        self.model = cfg["name"]
        self.timeout = cfg.get("request_timeout_s", 600)
        self.options = {
            "num_ctx": cfg.get("num_ctx", 32768),
            "temperature": cfg.get("temperature", 0.25),
            "top_p": 0.8,
        }
        self.keep_alive = cfg.get("keep_alive", "5m")

    def healthy(self) -> bool:
        try:
            r = requests.get(f"{self.base}/api/tags", timeout=10)
            r.raise_for_status()
            return any(m.get("name") == self.model for m in r.json().get("models", []))
        except (requests.RequestException, ValueError):
            return False

    def chat(self, system: str, user: str, max_tokens: int, schema: dict | None = None) -> tuple[str, dict]:
        body = {
            "model": self.model,
            "stream": False,
            "keep_alive": self.keep_alive,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "options": {**self.options, "num_predict": max_tokens},
        }
        if schema:
            body["format"] = schema  # structured JSON when the server supports format=schema
        t0 = time.time()
        try:
            r = requests.post(f"{self.base}/api/chat", json=body, timeout=self.timeout)
        except (requests.ConnectionError, requests.Timeout) as e:
            # A timeout only counts against the job if the server is still up afterwards.
            if not self.healthy():
                raise EndpointDown(str(e)) from e
            raise
        if r.status_code >= 500 and not self.healthy():
            raise EndpointDown(f"HTTP {r.status_code}")
        r.raise_for_status()
        j = r.json()
        stats = {
            "wall_s": round(time.time() - t0, 1),
            "prompt_tokens": j.get("prompt_eval_count"),
            "output_tokens": j.get("eval_count"),
            "prompt_s": round((j.get("prompt_eval_duration") or 0) / 1e9, 1),
            "gen_s": round((j.get("eval_duration") or 0) / 1e9, 1),
            "done_reason": j.get("done_reason"),
            "endpoint": self.label,
            "model": self.model,
            "num_ctx": self.options["num_ctx"],
            "base_url": self.base,
        }
        used = (stats["prompt_tokens"] or 0) + (stats["output_tokens"] or 0)
        log.info("llm call [%s]: prompt=%s out=%s (%.0f%% of num_ctx) %.1fs done=%s",
                 self.label, stats["prompt_tokens"], stats["output_tokens"],
                 100 * used / self.options["num_ctx"], stats["wall_s"], stats["done_reason"])
        if stats["done_reason"] == "length":
            log.warning("llm call hit max output tokens; output truncated")
        return j["message"]["content"], stats


class LLM:
    def __init__(self, cfg: dict):
        primary_cfg = {k: v for k, v in cfg.items() if k not in ("fallback", "fallbacks")}
        endpoints = [_Endpoint(primary_cfg, "primary")]
        # Single-object or list form for primary + fallbacks.
        extras: list[dict] = []
        if cfg.get("fallback"):
            extras.append(cfg["fallback"])
        extras.extend(cfg.get("fallbacks") or [])
        for i, raw in enumerate(extras):
            endpoints.append(_Endpoint(_endpoint_cfg(primary_cfg, raw), f"fallback-{i + 1}"))
        self.endpoints = endpoints
        self.health_poll_s = primary_cfg.get("health_poll_s", 600)
        self._active = endpoints[0]

    @property
    def model(self) -> str:
        return self._active.model

    @property
    def options(self) -> dict:
        return self._active.options

    @property
    def base(self) -> str:
        return self._active.base

    @property
    def using_fallback(self) -> bool:
        return self._active is not self.endpoints[0]

    def _first_healthy(self) -> _Endpoint | None:
        """Prefer primary, then fallbacks."""
        for ep in self.endpoints:
            if ep.healthy():
                return ep
        return None

    def healthy(self) -> bool:
        return self._first_healthy() is not None

    def wait_until_healthy(self, deadline_ts: float) -> bool:
        """Poll until any endpoint is healthy, or the deadline passes."""
        while True:
            ep = self._first_healthy()
            if ep:
                if ep is not self._active:
                    log.info("switching to %s (%s @ %s, num_ctx=%s)",
                             ep.label, ep.model, ep.base, ep.options["num_ctx"])
                self._active = ep
                return True
            remaining = deadline_ts - time.time()
            if remaining <= 0:
                return False
            names = ", ".join(f"{e.label}={e.base}" for e in self.endpoints)
            wait = min(self.health_poll_s, remaining)
            log.warning("all model endpoints unreachable (%s); retrying in %ds", names, wait)
            time.sleep(wait)

    def chat(self, system: str, user: str, max_tokens: int, schema: dict | None = None) -> tuple[str, dict]:
        """Try primary first, then fallbacks. Raises EndpointDown if none can serve."""
        last_err: Exception | None = None
        for ep in self.endpoints:
            if not ep.healthy():
                continue
            self._active = ep
            try:
                return ep.chat(system, user, max_tokens, schema)
            except EndpointDown as e:
                last_err = e
                log.warning("%s dropped mid-call (%s); trying next endpoint", ep.label, e)
                continue
        raise EndpointDown(str(last_err) if last_err else "no healthy model endpoint")


def parse_json(text: str) -> dict:
    """Parse model JSON, tolerating markdown fences or leading prose."""
    text = text.strip()
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fenced:
        text = fenced.group(1).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            return json.loads(text[start:end + 1])
        raise
