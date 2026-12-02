from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Optional

import httpx

from alphareflex.config import ModelEndpointConfig


class LLMClientError(Exception):
    pass


class HeterogeneousLLMRouter:
    """Routes fast screening vs deep reasoning calls to configured OpenAI-compatible endpoints,
    with a deterministic offline engine when running without API keys."""

    def chat_json(
        self,
        cfg: ModelEndpointConfig,
        system_prompt: str,
        user_prompt: str,
        fallback_fn: Any = None,
    ) -> Dict[str, Any]:
        if cfg.is_offline_mode():
            if fallback_fn is not None:
                return fallback_fn()
            return {"mode": "offline", "note": "No live API key configured."}

        url = cfg.base_url.rstrip("/") + "/chat/completions"
        headers = {
            "Authorization": f"Bearer {cfg.api_key}",
            "Content-Type": "application/json",
        }
        payload: Dict[str, Any] = {
            "model": cfg.model_name,
            "temperature": cfg.temperature,
            "max_tokens": cfg.max_tokens,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "response_format": {"type": "json_object"},
        }
        try:
            with httpx.Client(timeout=cfg.timeout_sec) as client:
                resp = client.post(url, headers=headers, json=payload)
                resp.raise_for_status()
                data = resp.json()
                content = data["choices"][0]["message"]["content"]
                return self._parse_json_content(content)
        except Exception as exc:
            if fallback_fn is not None:
                res = fallback_fn()
                res["_fallback_reason"] = str(exc)
                return res
            raise LLMClientError(f"LLM call failed ({cfg.role}): {exc}") from exc

    @staticmethod
    def _parse_json_content(content: str) -> Dict[str, Any]:
        text = content.strip()
        if text.startswith("```"):
            lines = text.splitlines()
            if lines and lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].strip().startswith("```"):
                lines = lines[:-1]
            text = "\n".join(lines).strip()
        return json.loads(text)

    def test_connection(self, cfg: ModelEndpointConfig) -> Dict[str, Any]:
        start = time.perf_counter()
        if cfg.is_offline_mode():
            latency_ms = round((time.perf_counter() - start) * 1000, 2)
            return {
                "ok": True,
                "mode": "offline_heuristic",
                "model": cfg.model_name,
                "latency_ms": latency_ms,
                "message": "离线内置推理引擎已就绪（配置有效 Base URL 与 API Key 后可无缝切换至实时大模型）。",
            }
        url = cfg.base_url.rstrip("/") + "/chat/completions"
        headers = {
            "Authorization": f"Bearer {cfg.api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": cfg.model_name,
            "temperature": 0.0,
            "max_tokens": 32,
            "messages": [{"role": "user", "content": "Reply with JSON: {\"pong\": true}"}],
        }
        try:
            with httpx.Client(timeout=min(cfg.timeout_sec, 15)) as client:
                resp = client.post(url, headers=headers, json=payload)
                resp.raise_for_status()
                latency_ms = round((time.perf_counter() - start) * 1000, 2)
                return {
                    "ok": True,
                    "mode": "live_api",
                    "model": cfg.model_name,
                    "latency_ms": latency_ms,
                    "message": f"连接成功 ({cfg.provider_name} / {cfg.model_name})",
                }
        except Exception as exc:
            latency_ms = round((time.perf_counter() - start) * 1000, 2)
            return {
                "ok": False,
                "mode": "live_api",
                "model": cfg.model_name,
                "latency_ms": latency_ms,
                "message": f"连接失败: {exc}",
            }
