from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Dict, Generator, List, Optional

from alphareflex.config import DEFAULT_DB_PATH, DEFAULT_MODEL_CONFIGS, ModelEndpointConfig


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_id(prefix: str = "") -> str:
    uid = uuid.uuid4().hex[:12]
    return f"{prefix}_{uid}" if prefix else uid


class Database:
    def __init__(self, db_path: str = DEFAULT_DB_PATH) -> None:
        self.db_path = db_path
        self.init_schema()
        self.seed_defaults()

    @contextmanager
    def connect(self) -> Generator[sqlite3.Connection, None, None]:
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS model_configs (
                    role TEXT PRIMARY KEY,
                    provider_name TEXT NOT NULL,
                    base_url TEXT NOT NULL,
                    api_key TEXT NOT NULL,
                    model_name TEXT NOT NULL,
                    temperature REAL NOT NULL DEFAULT 0.2,
                    max_tokens INTEGER NOT NULL DEFAULT 1024,
                    timeout_sec INTEGER NOT NULL DEFAULT 30,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS token_signals (
                    id TEXT PRIMARY KEY,
                    token_address TEXT NOT NULL,
                    chain TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    name TEXT NOT NULL,
                    price_usd REAL NOT NULL,
                    mc_usd REAL NOT NULL,
                    liquidity_usd REAL NOT NULL,
                    volume_5m_usd REAL NOT NULL,
                    smart_money_buys INTEGER NOT NULL DEFAULT 0,
                    smart_money_net_usd REAL NOT NULL DEFAULT 0,
                    top10_holder_pct REAL NOT NULL DEFAULT 0,
                    same_cex_funding_count INTEGER NOT NULL DEFAULT 0,
                    same_cex_min_interval_sec INTEGER NOT NULL DEFAULT 9999,
                    contract_flags_json TEXT NOT NULL DEFAULT '{}',
                    x_kol_mentions_15m INTEGER NOT NULL DEFAULT 0,
                    tg_mentions_15m INTEGER NOT NULL DEFAULT 0,
                    mention_velocity_ratio REAL NOT NULL DEFAULT 1.0,
                    social_bot_score REAL NOT NULL DEFAULT 0.0,
                    early_divergence_score REAL NOT NULL DEFAULT 0.0,
                    source TEXT NOT NULL DEFAULT 'radar',
                    screen_status TEXT NOT NULL DEFAULT 'PENDING',
                    screen_reason TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS debates (
                    id TEXT PRIMARY KEY,
                    signal_id TEXT NOT NULL,
                    token_address TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    alpha_hunter_json TEXT NOT NULL,
                    rug_detector_json TEXT NOT NULL,
                    judge_grade TEXT NOT NULL,
                    confidence REAL NOT NULL,
                    buy_thesis TEXT NOT NULL,
                    invalidation_conditions_json TEXT NOT NULL,
                    injected_rule_ids_json TEXT NOT NULL,
                    override_triggered INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(signal_id) REFERENCES token_signals(id)
                );

                CREATE TABLE IF NOT EXISTS tracking_tasks (
                    id TEXT PRIMARY KEY,
                    debate_id TEXT NOT NULL,
                    signal_id TEXT NOT NULL,
                    token_address TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    entry_price_usd REAL NOT NULL,
                    entry_liquidity_usd REAL NOT NULL,
                    grade TEXT NOT NULL,
                    horizon TEXT NOT NULL,
                    due_at TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    actual_price_usd REAL,
                    actual_liquidity_usd REAL,
                    return_pct REAL,
                    liquidity_change_pct REAL,
                    outcome_label TEXT,
                    reflected_at TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(debate_id) REFERENCES debates(id)
                );

                CREATE TABLE IF NOT EXISTS playbooks (
                    id TEXT PRIMARY KEY,
                    rule_code TEXT UNIQUE NOT NULL,
                    category TEXT NOT NULL,
                    title TEXT NOT NULL,
                    condition_summary TEXT NOT NULL,
                    action_directive TEXT NOT NULL,
                    priority_weight REAL NOT NULL DEFAULT 1.0,
                    win_count INTEGER NOT NULL DEFAULT 0,
                    loss_count INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'ACTIVE',
                    source_debate_id TEXT,
                    reflection_notes TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS reflection_logs (
                    id TEXT PRIMARY KEY,
                    tracking_id TEXT NOT NULL,
                    debate_id TEXT NOT NULL,
                    token_address TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    outcome_label TEXT NOT NULL,
                    missed_signal TEXT NOT NULL,
                    extracted_features_json TEXT NOT NULL,
                    playbook_action TEXT NOT NULL,
                    affected_rule_code TEXT NOT NULL,
                    raw_reflection TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )

    def seed_defaults(self) -> None:
        now = utc_now_iso()
        with self.connect() as conn:
            for role, cfg in DEFAULT_MODEL_CONFIGS.items():
                existing = conn.execute(
                    "SELECT role FROM model_configs WHERE role = ?", (role,)
                ).fetchone()
                if not existing:
                    conn.execute(
                        """
                        INSERT INTO model_configs (
                            role, provider_name, base_url, api_key, model_name,
                            temperature, max_tokens, timeout_sec, enabled, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            cfg.role,
                            cfg.provider_name,
                            cfg.base_url,
                            cfg.api_key,
                            cfg.model_name,
                            cfg.temperature,
                            cfg.max_tokens,
                            cfg.timeout_sec,
                            1 if cfg.enabled else 0,
                            now,
                        ),
                    )

            pb_count = conn.execute("SELECT COUNT(*) AS c FROM playbooks").fetchone()["c"]
            if pb_count == 0:
                starter_rules = [
                    (
                        new_id("pb"),
                        "RULE-001",
                        "ALPHA",
                        "早期低市值社交背离共振",
                        "15分钟内X/TG提及速率 >= 3.0x 且市值 < $5M，同时聪明钱净买入 >= 2笔",
                        "优先纳入Alpha看涨核心证据，权重上调",
                        1.25,
                        4,
                        1,
                        "ACTIVE",
                        None,
                        "初始高频Alpha剧本：捕捉早期讨论量暴增但市值尚未充分定价的背离窗口。",
                    ),
                    (
                        new_id("pb"),
                        "RULE-002",
                        "RUG",
                        "合约隐蔽增发/冻结权限阻断",
                        "合约存在未放弃Mint权限、Freeze权限或可动态修改税率(>15%)",
                        "猎犬一票否决，评级直接降为C级高危",
                        1.80,
                        12,
                        0,
                        "ACTIVE",
                        None,
                        "基础安全铁律：防止貔貅盘与无限增发归零。",
                    ),
                    (
                        new_id("pb"),
                        "RULE-003",
                        "RUG",
                        "水军刷量与低流动性背离",
                        "社媒机器人评分 >= 0.70 且流动性池 < $25,000",
                        "判定为虚假叙事诱多，下调至少两个评级",
                        1.35,
                        6,
                        1,
                        "ACTIVE",
                        None,
                        "识别TG/X买量喊单配合极薄池子出货的经典套路。",
                    ),
                ]
                for row in starter_rules:
                    conn.execute(
                        """
                        INSERT INTO playbooks (
                            id, rule_code, category, title, condition_summary,
                            action_directive, priority_weight, win_count, loss_count,
                            status, source_debate_id, reflection_notes, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (*row, now, now),
                    )

    # --- Model Configs ---
    def get_model_config(self, role: str) -> ModelEndpointConfig:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM model_configs WHERE role = ?", (role,)
            ).fetchone()
            if not row:
                return DEFAULT_MODEL_CONFIGS[role]
            return ModelEndpointConfig(
                role=row["role"],
                provider_name=row["provider_name"],
                base_url=row["base_url"],
                api_key=row["api_key"],
                model_name=row["model_name"],
                temperature=float(row["temperature"]),
                max_tokens=int(row["max_tokens"]),
                timeout_sec=int(row["timeout_sec"]),
                enabled=bool(row["enabled"]),
            )

    def list_model_configs(self) -> List[ModelEndpointConfig]:
        return [
            self.get_model_config("fast_screener"),
            self.get_model_config("deep_reasoner"),
        ]

    def upsert_model_config(self, cfg: ModelEndpointConfig) -> ModelEndpointConfig:
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO model_configs (
                    role, provider_name, base_url, api_key, model_name,
                    temperature, max_tokens, timeout_sec, enabled, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(role) DO UPDATE SET
                    provider_name = excluded.provider_name,
                    base_url = excluded.base_url,
                    api_key = excluded.api_key,
                    model_name = excluded.model_name,
                    temperature = excluded.temperature,
                    max_tokens = excluded.max_tokens,
                    timeout_sec = excluded.timeout_sec,
                    enabled = excluded.enabled,
                    updated_at = excluded.updated_at
                """,
                (
                    cfg.role,
                    cfg.provider_name,
                    cfg.base_url,
                    cfg.api_key,
                    cfg.model_name,
                    cfg.temperature,
                    cfg.max_tokens,
                    cfg.timeout_sec,
                    1 if cfg.enabled else 0,
                    now,
                ),
            )
        return self.get_model_config(cfg.role)

    # --- Playbooks ---
    def get_active_playbooks(self, category: Optional[str] = None, limit: int = 20) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            if category:
                rows = conn.execute(
                    """
                    SELECT * FROM playbooks
                    WHERE status = 'ACTIVE' AND category = ?
                    ORDER BY priority_weight DESC, updated_at DESC
                    LIMIT ?
                    """,
                    (category, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM playbooks
                    WHERE status = 'ACTIVE'
                    ORDER BY priority_weight DESC, updated_at DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
            return [dict(r) for r in rows]

    def list_all_playbooks(self) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM playbooks ORDER BY status ASC, priority_weight DESC, updated_at DESC"
            ).fetchall()
            return [dict(r) for r in rows]

    def next_rule_code(self) -> str:
        with self.connect() as conn:
            rows = conn.execute("SELECT rule_code FROM playbooks").fetchall()
            max_num = 0
            for r in rows:
                code = r["rule_code"]
                if code.startswith("RULE-"):
                    try:
                        max_num = max(max_num, int(code.split("-")[1]))
                    except (ValueError, IndexError):
                        pass
            return f"RULE-{max_num + 1:03d}"

    def create_playbook_rule(
        self,
        category: str,
        title: str,
        condition_summary: str,
        action_directive: str,
        priority_weight: float = 1.5,
        source_debate_id: Optional[str] = None,
        reflection_notes: str = "",
        rule_code: Optional[str] = None,
    ) -> Dict[str, Any]:
        now = utc_now_iso()
        pb_id = new_id("pb")
        code = rule_code or self.next_rule_code()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO playbooks (
                    id, rule_code, category, title, condition_summary,
                    action_directive, priority_weight, win_count, loss_count,
                    status, source_debate_id, reflection_notes, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, 0, 'ACTIVE', ?, ?, ?, ?)
                """,
                (
                    pb_id,
                    code,
                    category,
                    title,
                    condition_summary,
                    action_directive,
                    priority_weight,
                    source_debate_id,
                    reflection_notes,
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM playbooks WHERE id = ?", (pb_id,)).fetchone()
            return dict(row)

    def update_playbook_weight(
        self, rule_code: str, weight_delta: float, is_win: Optional[bool] = None, status: Optional[str] = None
    ) -> None:
        now = utc_now_iso()
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM playbooks WHERE rule_code = ?", (rule_code,)
            ).fetchone()
            if not row:
                return
            new_weight = max(0.1, min(3.0, float(row["priority_weight"]) + weight_delta))
            win_count = int(row["win_count"]) + (1 if is_win is True else 0)
            loss_count = int(row["loss_count"]) + (1 if is_win is False else 0)
            new_status = status or row["status"]
            if new_weight <= 0.25 and status is None:
                new_status = "DECAYED"
            conn.execute(
                """
                UPDATE playbooks
                SET priority_weight = ?, win_count = ?, loss_count = ?, status = ?, updated_at = ?
                WHERE rule_code = ?
                """,
                (new_weight, win_count, loss_count, new_status, now, rule_code),
            )

    def set_playbook_status(self, rule_code: str, status: str) -> Optional[Dict[str, Any]]:
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                "UPDATE playbooks SET status = ?, updated_at = ? WHERE rule_code = ?",
                (status, now, rule_code),
            )
            row = conn.execute("SELECT * FROM playbooks WHERE rule_code = ?", (rule_code,)).fetchone()
            return dict(row) if row else None

    # --- Signals, Debates, Tracking, Reflection ---
    def save_signal(self, signal: Dict[str, Any]) -> Dict[str, Any]:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO token_signals (
                    id, token_address, chain, symbol, name, price_usd, mc_usd,
                    liquidity_usd, volume_5m_usd, smart_money_buys, smart_money_net_usd,
                    top10_holder_pct, same_cex_funding_count, same_cex_min_interval_sec,
                    contract_flags_json, x_kol_mentions_15m, tg_mentions_15m,
                    mention_velocity_ratio, social_bot_score, early_divergence_score,
                    source, screen_status, screen_reason, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    signal["id"],
                    signal["token_address"],
                    signal["chain"],
                    signal["symbol"],
                    signal["name"],
                    signal["price_usd"],
                    signal["mc_usd"],
                    signal["liquidity_usd"],
                    signal["volume_5m_usd"],
                    signal["smart_money_buys"],
                    signal["smart_money_net_usd"],
                    signal["top10_holder_pct"],
                    signal["same_cex_funding_count"],
                    signal["same_cex_min_interval_sec"],
                    json.dumps(signal.get("contract_flags", {}), ensure_ascii=False),
                    signal["x_kol_mentions_15m"],
                    signal["tg_mentions_15m"],
                    signal["mention_velocity_ratio"],
                    signal["social_bot_score"],
                    signal["early_divergence_score"],
                    signal.get("source", "radar"),
                    signal["screen_status"],
                    signal["screen_reason"],
                    signal["created_at"],
                ),
            )
        return signal

    def list_signals(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM token_signals ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["contract_flags"] = json.loads(d.pop("contract_flags_json", "{}"))
                out.append(d)
            return out

    def get_signal(self, signal_id: str) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM token_signals WHERE id = ?", (signal_id,)).fetchone()
            if not row:
                return None
            d = dict(row)
            d["contract_flags"] = json.loads(d.pop("contract_flags_json", "{}"))
            return d

    def save_debate(self, debate: Dict[str, Any]) -> Dict[str, Any]:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO debates (
                    id, signal_id, token_address, symbol, alpha_hunter_json,
                    rug_detector_json, judge_grade, confidence, buy_thesis,
                    invalidation_conditions_json, injected_rule_ids_json,
                    override_triggered, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    debate["id"],
                    debate["signal_id"],
                    debate["token_address"],
                    debate["symbol"],
                    json.dumps(debate["alpha_hunter"], ensure_ascii=False),
                    json.dumps(debate["rug_detector"], ensure_ascii=False),
                    debate["judge_grade"],
                    debate["confidence"],
                    debate["buy_thesis"],
                    json.dumps(debate["invalidation_conditions"], ensure_ascii=False),
                    json.dumps(debate["injected_rule_ids"], ensure_ascii=False),
                    1 if debate.get("override_triggered") else 0,
                    debate["created_at"],
                ),
            )
        return debate

    def list_debates(self, limit: int = 30) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM debates ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
            return [self._decode_debate(r) for r in rows]

    def get_debate(self, debate_id: str) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM debates WHERE id = ?", (debate_id,)).fetchone()
            return self._decode_debate(row) if row else None

    @staticmethod
    def _decode_debate(row: sqlite3.Row) -> Dict[str, Any]:
        d = dict(row)
        d["alpha_hunter"] = json.loads(d.pop("alpha_hunter_json"))
        d["rug_detector"] = json.loads(d.pop("rug_detector_json"))
        d["invalidation_conditions"] = json.loads(d.pop("invalidation_conditions_json"))
        d["injected_rule_ids"] = json.loads(d.pop("injected_rule_ids_json"))
        d["override_triggered"] = bool(d["override_triggered"])
        return d

    def create_tracking_task(self, task: Dict[str, Any]) -> Dict[str, Any]:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO tracking_tasks (
                    id, debate_id, signal_id, token_address, symbol,
                    entry_price_usd, entry_liquidity_usd, grade, horizon,
                    due_at, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
                """,
                (
                    task["id"],
                    task["debate_id"],
                    task["signal_id"],
                    task["token_address"],
                    task["symbol"],
                    task["entry_price_usd"],
                    task["entry_liquidity_usd"],
                    task["grade"],
                    task["horizon"],
                    task["due_at"],
                    task["created_at"],
                ),
            )
        return task

    def list_tracking_tasks(self, status: Optional[str] = None, limit: int = 60) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM tracking_tasks WHERE status = ? ORDER BY due_at ASC LIMIT ?",
                    (status, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM tracking_tasks ORDER BY created_at DESC, due_at ASC LIMIT ?",
                    (limit,),
                ).fetchall()
            return [dict(r) for r in rows]

    def complete_tracking_task(
        self,
        tracking_id: str,
        actual_price_usd: float,
        actual_liquidity_usd: float,
        return_pct: float,
        liquidity_change_pct: float,
        outcome_label: str,
    ) -> None:
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE tracking_tasks
                SET status = 'completed',
                    actual_price_usd = ?,
                    actual_liquidity_usd = ?,
                    return_pct = ?,
                    liquidity_change_pct = ?,
                    outcome_label = ?,
                    reflected_at = ?
                WHERE id = ?
                """,
                (
                    actual_price_usd,
                    actual_liquidity_usd,
                    return_pct,
                    liquidity_change_pct,
                    outcome_label,
                    now,
                    tracking_id,
                ),
            )

    def save_reflection_log(self, log: Dict[str, Any]) -> Dict[str, Any]:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO reflection_logs (
                    id, tracking_id, debate_id, token_address, symbol,
                    outcome_label, missed_signal, extracted_features_json,
                    playbook_action, affected_rule_code, raw_reflection, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    log["id"],
                    log["tracking_id"],
                    log["debate_id"],
                    log["token_address"],
                    log["symbol"],
                    log["outcome_label"],
                    log["missed_signal"],
                    json.dumps(log.get("extracted_features", []), ensure_ascii=False),
                    log["playbook_action"],
                    log["affected_rule_code"],
                    log["raw_reflection"],
                    log["created_at"],
                ),
            )
        return log

    def list_reflection_logs(self, limit: int = 30) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM reflection_logs ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["extracted_features"] = json.loads(d.pop("extracted_features_json", "[]"))
                out.append(d)
            return out

    def get_dashboard_stats(self) -> Dict[str, Any]:
        with self.connect() as conn:
            total_signals = conn.execute("SELECT COUNT(*) AS c FROM token_signals").fetchone()["c"]
            passed_signals = conn.execute(
                "SELECT COUNT(*) AS c FROM token_signals WHERE screen_status = 'PASS_TOP5'"
            ).fetchone()["c"]
            total_debates = conn.execute("SELECT COUNT(*) AS c FROM debates").fetchone()["c"]
            sa_debates = conn.execute(
                "SELECT COUNT(*) AS c FROM debates WHERE judge_grade IN ('S', 'A')"
            ).fetchone()["c"]
            active_rules = conn.execute(
                "SELECT COUNT(*) AS c FROM playbooks WHERE status = 'ACTIVE'"
            ).fetchone()["c"]
            reflections = conn.execute("SELECT COUNT(*) AS c FROM reflection_logs").fetchone()["c"]
            pending_tracks = conn.execute(
                "SELECT COUNT(*) AS c FROM tracking_tasks WHERE status = 'pending'"
            ).fetchone()["c"]
            return {
                "total_signals": total_signals,
                "passed_signals": passed_signals,
                "filter_rate_pct": round((1 - passed_signals / total_signals) * 100, 1) if total_signals else 0.0,
                "total_debates": total_debates,
                "sa_debates": sa_debates,
                "active_rules": active_rules,
                "reflections": reflections,
                "pending_tracks": pending_tracks,
            }
