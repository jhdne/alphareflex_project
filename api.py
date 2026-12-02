from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from alphareflex.config import DEFAULT_DB_PATH, ModelEndpointConfig
from alphareflex.db import Database
from alphareflex.layer1_radar import RawRadarEvent
from alphareflex.pipeline import AlphaReflexPipeline


TEMPLATES_DIR = os.path.join(os.path.dirname(__file__), "templates")


class RadarIngestRequest(BaseModel):
    token_address: str
    chain: str = "solana"
    symbol: str
    name: str
    price_usd: float = Field(gt=0)
    mc_usd: float = Field(gt=0)
    liquidity_usd: float = Field(ge=0)
    volume_5m_usd: float = Field(ge=0)
    smart_money_buys: int = 0
    smart_money_net_usd: float = 0.0
    top10_holder_pct: float = 25.0
    same_cex_funding_count: int = 0
    same_cex_min_interval_sec: int = 9999
    contract_flags: Dict[str, Any] = Field(default_factory=dict)
    x_kol_mentions_15m: int = 0
    tg_mentions_15m: int = 0
    mention_velocity_ratio: float = 1.0
    social_bot_score: float = 0.0


class ModelConfigUpdateRequest(BaseModel):
    provider_name: str
    base_url: str
    api_key: str = ""
    model_name: str
    temperature: float = 0.2
    max_tokens: int = 1024
    timeout_sec: int = 30
    enabled: bool = True


class PlaybookCreateRequest(BaseModel):
    category: str = "RUG"
    title: str
    condition_summary: str
    action_directive: str
    priority_weight: float = 1.5


class PlaybookStatusRequest(BaseModel):
    status: str  # ACTIVE | DECAYED | OVERRIDDEN


class ReflexioTriggerRequest(BaseModel):
    force_all: bool = True
    market_overrides: Dict[str, Dict[str, float]] = Field(default_factory=dict)


def create_app(db_path: str = DEFAULT_DB_PATH) -> FastAPI:
    app = FastAPI(
        title="AlphaReflex: TradingAgents + Reflexio Engine",
        version="1.0.0",
    )
    db = Database(db_path)
    pipeline = AlphaReflexPipeline(db)
    templates = Jinja2Templates(directory=TEMPLATES_DIR)

    app.state.db = db
    app.state.pipeline = pipeline

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request) -> HTMLResponse:
        return templates.TemplateResponse("index.html", {"request": request})

    @app.get("/api/dashboard")
    def get_dashboard() -> Dict[str, Any]:
        return {
            "stats": db.get_dashboard_stats(),
            "signals": db.list_signals(limit=40),
            "debates": db.list_debates(limit=25),
            "tracking_tasks": db.list_tracking_tasks(limit=40),
            "playbooks": db.list_all_playbooks(),
            "reflections": db.list_reflection_logs(limit=25),
            "model_configs": [c.to_safe_dict() for c in db.list_model_configs()],
        }

    @app.post("/api/radar/ingest")
    def ingest_signal(req: RadarIngestRequest) -> Dict[str, Any]:
        data = req.model_dump() if hasattr(req, "model_dump") else req.dict()
        event = RawRadarEvent(**data)
        return pipeline.process_event(event)

    @app.post("/api/demo/simulate")
    def run_demo_simulation() -> Dict[str, Any]:
        return pipeline.run_demo_evolution_scenario()

    @app.post("/api/reflexio/run")
    def trigger_reflexio(req: ReflexioTriggerRequest) -> Dict[str, Any]:
        evolutions = pipeline.reflexio.run_evolution_cycle(
            market_overrides=req.market_overrides,
            force_all=req.force_all,
        )
        return {"count": len(evolutions), "evolutions": evolutions}

    @app.get("/api/playbooks")
    def list_playbooks() -> List[Dict[str, Any]]:
        return db.list_all_playbooks()

    @app.post("/api/playbooks")
    def create_playbook(req: PlaybookCreateRequest) -> Dict[str, Any]:
        return db.create_playbook_rule(
            category=req.category.upper(),
            title=req.title,
            condition_summary=req.condition_summary,
            action_directive=req.action_directive,
            priority_weight=req.priority_weight,
            reflection_notes="手动添加规则",
        )

    @app.patch("/api/playbooks/{rule_code}/status")
    def update_playbook_status(rule_code: str, req: PlaybookStatusRequest) -> Dict[str, Any]:
        updated = db.set_playbook_status(rule_code, req.status.upper())
        if not updated:
            raise HTTPException(status_code=404, detail="Rule not found")
        return updated

    @app.get("/api/models")
    def list_models() -> List[Dict[str, Any]]:
        return [c.to_safe_dict() for c in db.list_model_configs()]

    @app.put("/api/models/{role}")
    def update_model(role: str, req: ModelConfigUpdateRequest) -> Dict[str, Any]:
        if role not in ("fast_screener", "deep_reasoner"):
            raise HTTPException(status_code=400, detail="Invalid role")
        existing = db.get_model_config(role)
        # Keep existing key if masked or omitted during UI save
        api_key = req.api_key.strip()
        if api_key == "" and existing.api_key and not req.base_url.startswith("builtin://"):
            api_key = existing.api_key
        cfg = ModelEndpointConfig(
            role=role,
            provider_name=req.provider_name,
            base_url=req.base_url,
            api_key=api_key,
            model_name=req.model_name,
            temperature=req.temperature,
            max_tokens=req.max_tokens,
            timeout_sec=req.timeout_sec,
            enabled=req.enabled,
        )
        saved = db.upsert_model_config(cfg)
        return saved.to_safe_dict()

    @app.post("/api/models/{role}/test")
    def test_model_connection(role: str) -> Dict[str, Any]:
        if role not in ("fast_screener", "deep_reasoner"):
            raise HTTPException(status_code=400, detail="Invalid role")
        cfg = db.get_model_config(role)
        return pipeline.llm.test_connection(cfg)

    return app


app = create_app()
