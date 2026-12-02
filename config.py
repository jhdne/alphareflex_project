from __future__ import annotations

import os
from dataclasses import dataclass, asdict
from typing import Dict, Any


DEFAULT_DB_PATH = os.environ.get(
    "ALPHAREFLEX_DB_PATH",
    os.path.join(os.path.dirname(os.path.dirname(__file__)), "alphareflex_data.db"),
)


@dataclass
class ModelEndpointConfig:
    role: str  # "fast_screener" | "deep_reasoner"
    provider_name: str
    base_url: str
    api_key: str
    model_name: str
    temperature: float = 0.2
    max_tokens: int = 1024
    timeout_sec: int = 30
    enabled: bool = True

    def is_offline_mode(self) -> bool:
        return (
            not self.enabled
            or not self.api_key.strip()
            or self.base_url.strip().startswith("builtin://")
        )

    def to_safe_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        key = d.get("api_key", "")
        if key:
            d["api_key_masked"] = f"{key[:4]}...{key[-4:]}" if len(key) > 8 else "****"
        else:
            d["api_key_masked"] = ""
        d["offline_mode"] = self.is_offline_mode()
        return d


DEFAULT_MODEL_CONFIGS: Dict[str, ModelEndpointConfig] = {
    "fast_screener": ModelEndpointConfig(
        role="fast_screener",
        provider_name="Builtin Fast Heuristic (or Gemini Flash / NIM)",
        base_url="builtin://offline",
        api_key="",
        model_name="gemini-2.5-flash",
        temperature=0.1,
        max_tokens=512,
        timeout_sec=15,
        enabled=True,
    ),
    "deep_reasoner": ModelEndpointConfig(
        role="deep_reasoner",
        provider_name="Builtin Deep Reasoner (or Gemini Pro / DeepSeek-R1)",
        base_url="builtin://offline",
        api_key="",
        model_name="gemini-2.5-pro",
        temperature=0.3,
        max_tokens=2048,
        timeout_sec=45,
        enabled=True,
    ),
}
