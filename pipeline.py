from __future__ import annotations

from typing import Any, Dict, List

from alphareflex.db import Database, new_id
from alphareflex.layer1_radar import DualStreamRadar, RawRadarEvent
from alphareflex.layer2_agents import AdversarialDebateEngine
from alphareflex.layer3_reflexio import ReflexioEngine
from alphareflex.llm_client import HeterogeneousLLMRouter


class AlphaReflexPipeline:
    """End-to-end 3-Layer Pipeline Orchestrator."""

    def __init__(self, db: Database) -> None:
        self.db = db
        self.llm = HeterogeneousLLMRouter()
        self.radar = DualStreamRadar(db, self.llm)
        self.debate_engine = AdversarialDebateEngine(db, self.llm)
        self.reflexio = ReflexioEngine(db, self.llm)

    def process_event(self, event: RawRadarEvent) -> Dict[str, Any]:
        signal = self.radar.ingest_and_screen(event)
        debate = None
        if signal["screen_status"] == "PASS_TOP5":
            debate = self.debate_engine.analyze_signal(signal["id"])
        return {"signal": signal, "debate": debate}

    def run_demo_evolution_scenario(self) -> Dict[str, Any]:
        """Simulates the complete 3-layer lifecycle including self-evolution:
        1. Junk token filtered at Layer 1
        2. Deceptive CEX-cluster token initially passes -> crashes -> Reflexio creates a new RUG rule
        3. Second CEX-cluster token arrives -> immediately blocked by the newly evolved Playbook rule!
        4. Genuine early-divergence gem -> surges -> reinforces Alpha Playbook weight.
        """
        junk = RawRadarEvent(
            token_address=new_id("0xJUNK"),
            chain="base",
            symbol="FAKEPEPE",
            name="Fake Pepe",
            price_usd=0.0001,
            mc_usd=80_000,
            liquidity_usd=3_200,
            volume_5m_usd=900,
            source="demo_sim",
        )
        res_junk = self.process_event(junk)

        # Token A: high social divergence + 5 wallets funded from same CEX within 90s (before rule exists)
        sneaky_rug_1 = RawRadarEvent(
            token_address=new_id("So111RUG1"),
            chain="solana",
            symbol="LUNARX",
            name="LunarX AI",
            price_usd=0.0040,
            mc_usd=2_100_000,
            liquidity_usd=95_000,
            volume_5m_usd=72_000,
            smart_money_buys=4,
            smart_money_net_usd=28_000,
            top10_holder_pct=42.0,
            same_cex_funding_count=6,
            same_cex_min_interval_sec=90,
            x_kol_mentions_15m=7,
            tg_mentions_15m=42,
            mention_velocity_ratio=4.2,
            social_bot_score=0.22,
            source="demo_sim",
        )
        res_rug1 = self.process_event(sneaky_rug_1)

        # Genuine Alpha Gem
        alpha_gem = RawRadarEvent(
            token_address=new_id("So111GEM1"),
            chain="solana",
            symbol="SYNAPSE",
            name="Synapse Protocol",
            price_usd=0.0120,
            mc_usd=1_600_000,
            liquidity_usd=160_000,
            volume_5m_usd=110_000,
            smart_money_buys=7,
            smart_money_net_usd=54_000,
            top10_holder_pct=21.0,
            same_cex_funding_count=1,
            same_cex_min_interval_sec=3600,
            x_kol_mentions_15m=9,
            tg_mentions_15m=55,
            mention_velocity_ratio=5.1,
            social_bot_score=0.12,
            source="demo_sim",
        )
        res_gem = self.process_event(alpha_gem)

        # Trigger Reflexio Evolution with simulated 1h/6h/24h outcomes
        overrides = {
            sneaky_rug_1.token_address: {"price_usd": 0.0004, "liquidity_usd": 12_000},  # -90% rug
            alpha_gem.token_address: {"price_usd": 0.0264, "liquidity_usd": 240_000},    # +120% surge
        }
        reflections = self.reflexio.run_evolution_cycle(
            market_overrides=overrides, force_all=True
        )

        # Now a second CEX-cluster copycat arrives -> should be caught by the newly evolved Playbook rule!
        sneaky_rug_2 = RawRadarEvent(
            token_address=new_id("So111RUG2"),
            chain="solana",
            symbol="SOLARAI",
            name="Solar AI",
            price_usd=0.0050,
            mc_usd=2_300_000,
            liquidity_usd=105_000,
            volume_5m_usd=80_000,
            smart_money_buys=4,
            smart_money_net_usd=30_000,
            top10_holder_pct=41.0,
            same_cex_funding_count=5,
            same_cex_min_interval_sec=110,
            x_kol_mentions_15m=8,
            tg_mentions_15m=48,
            mention_velocity_ratio=4.5,
            social_bot_score=0.20,
            source="demo_sim",
        )
        res_rug2 = self.process_event(sneaky_rug_2)

        return {
            "junk_filtered": res_junk,
            "first_rug_before_evolution": res_rug1,
            "alpha_gem": res_gem,
            "reflexio_evolutions": reflections,
            "second_rug_after_evolution": res_rug2,
        }
