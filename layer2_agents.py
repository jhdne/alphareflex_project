from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

from alphareflex.db import Database, new_id, utc_now_iso
from alphareflex.llm_client import HeterogeneousLLMRouter


class AdversarialDebateEngine:
    """Layer 2: Fast/Slow Dual-Brain Adversarial Analysis (Alpha Hunter vs Rug Detector + Judge)."""

    def __init__(self, db: Database, llm: HeterogeneousLLMRouter) -> None:
        self.db = db
        self.llm = llm

    def analyze_signal(self, signal_id: str) -> Dict[str, Any]:
        signal = self.db.get_signal(signal_id)
        if not signal:
            raise ValueError(f"Signal not found: {signal_id}")

        alpha_rules = self.db.get_active_playbooks(category="ALPHA", limit=10)
        rug_rules = self.db.get_active_playbooks(category="RUG", limit=10)
        cfg = self.db.get_model_config("deep_reasoner")

        alpha_out = self._run_alpha_hunter(cfg, signal, alpha_rules)
        rug_out = self._run_rug_detector(cfg, signal, rug_rules)
        judge_out = self._run_judge(cfg, signal, alpha_out, rug_out, alpha_rules + rug_rules)

        injected_ids = [r["rule_code"] for r in (alpha_rules + rug_rules)]
        debate = {
            "id": new_id("deb"),
            "signal_id": signal["id"],
            "token_address": signal["token_address"],
            "symbol": signal["symbol"],
            "alpha_hunter": alpha_out,
            "rug_detector": rug_out,
            "judge_grade": judge_out["grade"],
            "confidence": float(judge_out["confidence"]),
            "buy_thesis": judge_out["buy_thesis"],
            "invalidation_conditions": judge_out["invalidation_conditions"],
            "injected_rule_ids": injected_ids,
            "override_triggered": bool(judge_out.get("override_triggered", False)),
            "created_at": utc_now_iso(),
        }
        self.db.save_debate(debate)

        # Auto-schedule 1h, 6h, 24h tracking tasks for S/A rated signals
        if debate["judge_grade"] in ("S", "A"):
            self._schedule_tracking_windows(debate, signal)

        return debate

    def _run_alpha_hunter(
        self, cfg: Any, signal: Dict[str, Any], alpha_rules: List[Dict[str, Any]]
    ) -> Dict[str, Any]:
        system_prompt = (
            "You are Alpha Hunter (猎手 Agent) in a crypto multi-agent trading desk. "
            "Focus strictly on bullish catalysts: narrative fit, early smart-money accumulation, "
            "organic social divergence (15m mention spike while MC < $5M), and matching Alpha Playbooks. "
            "Return strict JSON: {\"bull_score\": 0-100, \"catalysts\": [str], \"matched_rules\": [str], \"summary\": str}."
        )
        user_prompt = json.dumps(
            {"signal": signal, "active_alpha_playbooks": alpha_rules}, ensure_ascii=False
        )

        def offline_fallback() -> Dict[str, Any]:
            catalysts: List[str] = []
            matched: List[str] = []
            score = 35.0
            if signal["mc_usd"] < 5_000_000 and signal["mention_velocity_ratio"] >= 2.5:
                catalysts.append(
                    f"早期低市值背离：市值 ${signal['mc_usd']:,.0f} (<$5M) 下15分钟讨论速率达 {signal['mention_velocity_ratio']}x"
                )
                score += 22.0
            if signal["smart_money_buys"] >= 3:
                catalysts.append(
                    f"聪明钱结构健康：近5分钟 {signal['smart_money_buys']} 笔聪明钱净买入 ${signal['smart_money_net_usd']:,.0f}"
                )
                score += 20.0
            if signal["x_kol_mentions_15m"] >= 3 and signal["social_bot_score"] < 0.5:
                catalysts.append(
                    f"自然社区传播：{signal['x_kol_mentions_15m']} 位核心KOL提及且水军比例低 ({signal['social_bot_score']:.2f})"
                )
                score += 15.0
            for r in alpha_rules:
                if r["rule_code"] == "RULE-001" and signal["mention_velocity_ratio"] >= 3.0 and signal["mc_usd"] < 5_000_000:
                    matched.append(r["rule_code"])
                    score += 5.0 * r["priority_weight"]
            if not catalysts:
                catalysts.append("存在基础流动性与初期交易活跃度，但缺乏强叙事催化。")
            return {
                "bull_score": round(min(98.0, score), 1),
                "catalysts": catalysts,
                "matched_rules": matched,
                "summary": f"猎手研判：${signal['symbol']} 具备早期资金与叙事共振特征，看涨动能评分 {round(min(98.0, score), 1)}。",
            }

        return self.llm.chat_json(cfg, system_prompt, user_prompt, fallback_fn=offline_fallback)

    def _run_rug_detector(
        self, cfg: Any, signal: Dict[str, Any], rug_rules: List[Dict[str, Any]]
    ) -> Dict[str, Any]:
        system_prompt = (
            "You are Rug Detector (猎犬 Agent), an adversarial risk auditor. "
            "Execute malicious hypothesis verification: inspect same-CEX funding clusters (insider wallets), "
            "hidden contract permissions, bot-driven social shills, and active Rug Playbooks. "
            "Return strict JSON: {\"risk_score\": 0-100, \"red_flags\": [str], \"matched_rules\": [str], \"veto\": bool, \"summary\": str}."
        )
        user_prompt = json.dumps(
            {"signal": signal, "active_rug_playbooks": rug_rules}, ensure_ascii=False
        )

        def offline_fallback() -> Dict[str, Any]:
            red_flags: List[str] = []
            matched: List[str] = []
            risk = 10.0
            veto = False
            flags = signal.get("contract_flags") or {}

            if flags.get("mintable") or flags.get("freeze_auth") or float(flags.get("sell_tax_pct", 0)) > 15:
                red_flags.append("合约隐蔽权限风险：存在未放弃增发/冻结权限或高额卖出税")
                matched.append("RULE-002")
                risk += 55.0
                veto = True

            if signal["social_bot_score"] >= 0.70 and signal["liquidity_usd"] < 25_000:
                red_flags.append(
                    f"社媒刷量诱多风险：水军评分 {signal['social_bot_score']:.2f} 且池子仅 ${signal['liquidity_usd']:,.0f}"
                )
                matched.append("RULE-003")
                risk += 35.0

            # Dynamic check against evolved Reflexio rules (e.g. same-CEX funding cluster < 180s)
            has_cex_cluster_rule = any(
                "交易所提现" in (r["condition_summary"] + r["title"])
                or "同源" in (r["condition_summary"] + r["title"])
                for r in rug_rules
            )
            cex_cluster_hit = (
                signal["same_cex_funding_count"] >= 4
                and signal["same_cex_min_interval_sec"] <= 180
            )
            if cex_cluster_hit and has_cex_cluster_rule:
                for r in rug_rules:
                    if "交易所提现" in (r["condition_summary"] + r["title"]) or "同源" in (r["condition_summary"] + r["title"]):
                        matched.append(r["rule_code"])
                red_flags.append(
                    f"触发进化剧本硬阻断：前10大持有者中有 {signal['same_cex_funding_count']} 个地址来自同一交易所提现，"
                    f"最小间隔仅 {signal['same_cex_min_interval_sec']} 秒，判定为高危老鼠仓！"
                )
                risk = max(risk + 60.0, 88.0)
                veto = True
            elif signal["top10_holder_pct"] >= 55.0:
                red_flags.append(f"筹码高度集中：Top10 持仓占比 {signal['top10_holder_pct']:.1f}%")
                risk += 22.0

            if not red_flags:
                red_flags.append("未检出同源老鼠仓集群或合约恶意后门，筹码分布处于正常区间。")

            return {
                "risk_score": round(min(99.0, risk), 1),
                "red_flags": red_flags,
                "matched_rules": list(dict.fromkeys(matched)),
                "veto": veto,
                "summary": f"猎犬审计：风险评分 {round(min(99.0, risk), 1)}，{'触发一票否决' if veto else '未触发硬阻断'}。",
            }

        return self.llm.chat_json(cfg, system_prompt, user_prompt, fallback_fn=offline_fallback)

    def _run_judge(
        self,
        cfg: Any,
        signal: Dict[str, Any],
        alpha_out: Dict[str, Any],
        rug_out: Dict[str, Any],
        all_rules: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        system_prompt = (
            "You are the Chief Judge (裁判) synthesizing Alpha Hunter and Rug Detector reports. "
            "Respect Playbook override rules strictly. Assign grade S, A, B, or C. "
            "Return strict JSON: {\"grade\": \"S|A|B|C\", \"confidence\": 0-1, \"buy_thesis\": str, "
            "\"invalidation_conditions\": [str], \"override_triggered\": bool}."
        )
        user_prompt = json.dumps(
            {
                "symbol": signal["symbol"],
                "alpha_hunter": alpha_out,
                "rug_detector": rug_out,
                "playbooks": all_rules,
            },
            ensure_ascii=False,
        )

        def offline_fallback() -> Dict[str, Any]:
            bull = float(alpha_out.get("bull_score", 50))
            risk = float(rug_out.get("risk_score", 30))
            veto = bool(rug_out.get("veto", False))

            if veto or risk >= 75:
                grade = "C"
                conf = round(max(0.75, risk / 100.0), 2)
                thesis = (
                    f"【高危预警降级】尽管存在部分看涨信号，但猎犬检出致命风险（{'; '.join(rug_out.get('red_flags', []))}），"
                    "遵循《作战剧本库》强约束直接降级为 C 级观察/回避。"
                )
            else:
                net_edge = bull - risk * 0.75
                if net_edge >= 62 and bull >= 78:
                    grade = "S"
                elif net_edge >= 45 and bull >= 65:
                    grade = "A"
                elif net_edge >= 25:
                    grade = "B"
                else:
                    grade = "C"
                conf = round(max(0.45, min(0.95, (bull - risk * 0.4) / 100.0 + 0.3)), 2)
                thesis = (
                    f"综合研判 {grade} 级：{'；'.join(alpha_out.get('catalysts', [])[:2])}。"
                    f"风险侧已验证无致命后门（风险分 {risk}）。"
                )

            invalidation = [
                f"流动性池跌破 ${max(8000, signal['liquidity_usd'] * 0.6):,.0f}（撤池预警）",
                "前10大持有者出现连续大额集中抛售或同源交易所归集",
                "15分钟社交讨论热度回落 > 60% 且无新聪明钱接力",
            ]
            return {
                "grade": grade,
                "confidence": conf,
                "buy_thesis": thesis,
                "invalidation_conditions": invalidation,
                "override_triggered": veto,
            }

        return self.llm.chat_json(cfg, system_prompt, user_prompt, fallback_fn=offline_fallback)

    def _schedule_tracking_windows(self, debate: Dict[str, Any], signal: Dict[str, Any]) -> None:
        now = datetime.now(timezone.utc)
        horizons = [("1h", 1), ("6h", 6), ("24h", 24)]
        for label, hours in horizons:
            self.db.create_tracking_task(
                {
                    "id": new_id("trk"),
                    "debate_id": debate["id"],
                    "signal_id": signal["id"],
                    "token_address": signal["token_address"],
                    "symbol": signal["symbol"],
                    "entry_price_usd": signal["price_usd"],
                    "entry_liquidity_usd": signal["liquidity_usd"],
                    "grade": debate["judge_grade"],
                    "horizon": label,
                    "due_at": (now + timedelta(hours=hours)).isoformat(),
                    "created_at": now.isoformat(),
                }
            )
