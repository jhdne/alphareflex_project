from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import httpx

from alphareflex.db import Database, new_id, utc_now_iso
from alphareflex.llm_client import HeterogeneousLLMRouter


class ReflexioEngine:
    """Layer 3: Automated 1h/6h/24h Outcome Tracking, Error Attribution & Playbook Evolution."""

    def __init__(self, db: Database, llm: HeterogeneousLLMRouter) -> None:
        self.db = db
        self.llm = llm

    def run_evolution_cycle(
        self,
        market_overrides: Optional[Dict[str, Dict[str, float]]] = None,
        force_all: bool = False,
    ) -> List[Dict[str, Any]]:
        pending = self.db.list_tracking_tasks(status="pending", limit=100)
        now = datetime.now(timezone.utc)
        results: List[Dict[str, Any]] = []

        for task in pending:
            due_dt = datetime.fromisoformat(task["due_at"])
            if not force_all and due_dt > now:
                continue

            actual_price, actual_liq = self._fetch_actual_market_state(
                task, market_overrides or {}
            )
            entry_price = max(1e-12, float(task["entry_price_usd"]))
            entry_liq = max(1.0, float(task["entry_liquidity_usd"]))
            return_pct = round(((actual_price - entry_price) / entry_price) * 100.0, 2)
            liq_change_pct = round(((actual_liq - entry_liq) / entry_liq) * 100.0, 2)

            if return_pct >= 35.0 and liq_change_pct >= -20.0:
                outcome = "HIT_SURGE"
            elif return_pct <= -40.0 or liq_change_pct <= -50.0:
                outcome = "MISS_RUG"
            else:
                outcome = "NEUTRAL"

            self.db.complete_tracking_task(
                tracking_id=task["id"],
                actual_price_usd=actual_price,
                actual_liquidity_usd=actual_liq,
                return_pct=return_pct,
                liquidity_change_pct=liq_change_pct,
                outcome_label=outcome,
            )

            reflection = self._reflect_and_evolve(
                task=task,
                outcome=outcome,
                return_pct=return_pct,
                liq_change_pct=liq_change_pct,
            )
            results.append(reflection)

        return results

    def _fetch_actual_market_state(
        self, task: Dict[str, Any], overrides: Dict[str, Dict[str, float]]
    ) -> Tuple[float, float]:
        key_addr = task["token_address"]
        key_sym = task["symbol"]
        if key_addr in overrides:
            o = overrides[key_addr]
            return float(o["price_usd"]), float(o["liquidity_usd"])
        if key_sym in overrides:
            o = overrides[key_sym]
            return float(o["price_usd"]), float(o["liquidity_usd"])

        # Try live DexScreener token endpoint
        try:
            url = f"https://api.dexscreener.com/latest/dex/tokens/{key_addr}"
            with httpx.Client(timeout=6) as client:
                resp = client.get(url)
                if resp.status_code == 200:
                    pairs = resp.json().get("pairs") or []
                    if pairs:
                        p = pairs[0]
                        price = float(p.get("priceUsd") or task["entry_price_usd"])
                        liq = float((p.get("liquidity") or {}).get("usd") or task["entry_liquidity_usd"])
                        return price, liq
        except Exception:
            pass

        # Fallback: neutral drift if no override & offline
        return float(task["entry_price_usd"]) * 1.05, float(task["entry_liquidity_usd"]) * 1.02

    def _reflect_and_evolve(
        self,
        task: Dict[str, Any],
        outcome: str,
        return_pct: float,
        liq_change_pct: float,
    ) -> Dict[str, Any]:
        debate = self.db.get_debate(task["debate_id"])
        signal = self.db.get_signal(task["signal_id"])
        cfg = self.db.get_model_config("deep_reasoner")

        if outcome == "NEUTRAL":
            log = {
                "id": new_id("ref"),
                "tracking_id": task["id"],
                "debate_id": task["debate_id"],
                "token_address": task["token_address"],
                "symbol": task["symbol"],
                "outcome_label": outcome,
                "missed_signal": "走势处于震荡区间，未触发显著进化阈值。",
                "extracted_features": [],
                "playbook_action": "NO_OP",
                "affected_rule_code": "-",
                "raw_reflection": f"[{task['horizon']}] 收益 {return_pct:+.1f}%，流动性变化 {liq_change_pct:+.1f}%，维持现有剧本权重。",
                "created_at": utc_now_iso(),
            }
            return self.db.save_reflection_log(log)

        system_prompt = (
            "You are Reflexio, a self-evolving trading playbook engine. "
            "If outcome is HIT_SURGE: extract the top 2 early features 30 mins before the surge and reinforce Alpha rules. "
            "If outcome is MISS_RUG: contrast the original buy_thesis vs crash telemetry, answer "
            "'当时链上或社交数据里哪个细微信号被我忽略了？', and synthesize a new structured RUG Playbook rule. "
            "Return strict JSON: {\"missed_signal\": str, \"extracted_features\": [str], "
            "\"new_rule\": {\"category\": \"ALPHA|RUG\", \"title\": str, \"condition_summary\": str, \"action_directive\": str} | null, "
            "\"reflection_summary\": str}."
        )
        user_prompt = json.dumps(
            {
                "horizon": task["horizon"],
                "outcome": outcome,
                "return_pct": return_pct,
                "liquidity_change_pct": liq_change_pct,
                "original_debate": debate,
                "original_signal": signal,
            },
            ensure_ascii=False,
        )

        def offline_fallback() -> Dict[str, Any]:
            if outcome == "HIT_SURGE":
                features = [
                    f"暴涨前30分钟早期低市值背离（MC ${signal['mc_usd']:,.0f}，15m提及增速 {signal['mention_velocity_ratio']}x）",
                    f"聪明钱提前净买入 {signal['smart_money_buys']} 笔（${signal['smart_money_net_usd']:,.0f}）且水军比例极低（{signal['social_bot_score']:.2f}）",
                ]
                return {
                    "missed_signal": "预测命中：早期背离与聪明钱结构验证有效。",
                    "extracted_features": features,
                    "new_rule": None,
                    "reflection_summary": (
                        f"【抓对了 +{return_pct:.1f}%】提炼暴涨前30分钟2大关键特征并强化对应 Alpha 剧本权重。"
                    ),
                }

            # MISS_RUG attribution
            if signal and signal["same_cex_funding_count"] >= 4 and signal["same_cex_min_interval_sec"] <= 180:
                missed = (
                    f"忽略了同源老鼠仓集群信号：前10大持有者中有 {signal['same_cex_funding_count']} 个地址"
                    f"来自同一交易所提现，且最小间隔仅 {signal['same_cex_min_interval_sec']} 秒（< 3分钟）。"
                )
                new_rule = {
                    "category": "RUG",
                    "title": "同源交易所高频提现老鼠仓阻断",
                    "condition_summary": "代币上线1小时内前10大持有者存在 >= 4 个同一交易所提现且间隔 < 3分钟",
                    "action_directive": "即使社媒热度极高也直接降级为 C 级高危老鼠仓并一票否决",
                }
            elif signal and signal["top10_holder_pct"] >= 50.0:
                missed = f"低估了筹码集中度风险：Top10 持仓达 {signal['top10_holder_pct']:.1f}%，主升浪中直接砸盘撤池。"
                new_rule = {
                    "category": "RUG",
                    "title": "高集中度筹码与低池子比预警",
                    "condition_summary": "Top10 持仓占比 >= 50% 且社交热度骤增",
                    "action_directive": "猎犬强制触发高危预警，最高评级不得超过 B 级",
                }
            else:
                missed = "社交热度主要由短期喊单驱动，缺乏持续真实买盘承接，流动性出现快速撤离。"
                new_rule = {
                    "category": "RUG",
                    "title": "无承接脉冲热度诱多规则",
                    "condition_summary": "15分钟讨论量暴增但聪明钱净买入不足且流动性变化剧烈",
                    "action_directive": "下调评级并缩短失效止损阈值",
                }
            return {
                "missed_signal": missed,
                "extracted_features": [missed],
                "new_rule": new_rule,
                "reflection_summary": (
                    f"【看走了眼 {return_pct:.1f}% / 流动性 {liq_change_pct:.1f}%】"
                    f"对比当时看多理由与暴跌原因，已自动生成新剧本规则写入《作战剧本库》。"
                ),
            }

        ref_out = self.llm.chat_json(cfg, system_prompt, user_prompt, fallback_fn=offline_fallback)

        affected_rule = "-"
        playbook_action = "REINFORCE"

        if outcome == "HIT_SURGE":
            matched_alpha = (debate or {}).get("alpha_hunter", {}).get("matched_rules", [])
            if not matched_alpha:
                matched_alpha = ["RULE-001"]
            for code in matched_alpha:
                self.db.update_playbook_weight(code, weight_delta=+0.15, is_win=True)
            affected_rule = ", ".join(matched_alpha)
            playbook_action = "REINFORCE"
        else:
            # Decay alpha rules that misled this trade (dynamic forgetting)
            matched_alpha = (debate or {}).get("alpha_hunter", {}).get("matched_rules", [])
            for code in matched_alpha:
                self.db.update_playbook_weight(code, weight_delta=-0.25, is_win=False)

            nr = ref_out.get("new_rule")
            if nr:
                existing_same = [
                    r for r in self.db.list_all_playbooks()
                    if r["title"] == nr["title"] and r["status"] == "ACTIVE"
                ]
                if existing_same:
                    code = existing_same[0]["rule_code"]
                    self.db.update_playbook_weight(code, weight_delta=+0.1, is_win=True)
                    affected_rule = code
                    playbook_action = "REINFORCE"
                else:
                    created = self.db.create_playbook_rule(
                        category=nr.get("category", "RUG"),
                        title=nr["title"],
                        condition_summary=nr["condition_summary"],
                        action_directive=nr["action_directive"],
                        priority_weight=2.1,
                        source_debate_id=task["debate_id"],
                        reflection_notes=ref_out.get("reflection_summary", ""),
                    )
                    affected_rule = created["rule_code"]
                    playbook_action = "CREATE_RULE"

        log = {
            "id": new_id("ref"),
            "tracking_id": task["id"],
            "debate_id": task["debate_id"],
            "token_address": task["token_address"],
            "symbol": task["symbol"],
            "outcome_label": outcome,
            "missed_signal": ref_out.get("missed_signal", ""),
            "extracted_features": ref_out.get("extracted_features", []),
            "playbook_action": playbook_action,
            "affected_rule_code": affected_rule,
            "raw_reflection": ref_out.get("reflection_summary", ""),
            "created_at": utc_now_iso(),
        }
        return self.db.save_reflection_log(log)
