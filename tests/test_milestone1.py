import os
import tempfile
import unittest

from alphareflex.config import ModelEndpointConfig
from alphareflex.db import Database
from alphareflex.layer1_radar import DualStreamRadar, RawRadarEvent
from alphareflex.llm_client import HeterogeneousLLMRouter


class TestMilestone1(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        self.db = Database(self.tmp.name)
        self.llm = HeterogeneousLLMRouter()
        self.radar = DualStreamRadar(self.db, self.llm)

    def tearDown(self) -> None:
        if os.path.exists(self.tmp.name):
            os.unlink(self.tmp.name)

    def test_seed_model_configs_and_playbooks(self) -> None:
        configs = self.db.list_model_configs()
        self.assertEqual(len(configs), 2)
        roles = {c.role for c in configs}
        self.assertEqual(roles, {"fast_screener", "deep_reasoner"})

        rules = self.db.get_active_playbooks()
        self.assertGreaterEqual(len(rules), 3)

    def test_custom_model_config_update(self) -> None:
        updated = self.db.upsert_model_config(
            ModelEndpointConfig(
                role="fast_screener",
                provider_name="NVIDIA NIM",
                base_url="https://integrate.api.nvidia.com/v1",
                api_key="nvapi-test-1234567890",
                model_name="meta/llama-3.1-8b-instruct",
                temperature=0.1,
                max_tokens=512,
                timeout_sec=20,
                enabled=True,
            )
        )
        self.assertEqual(updated.provider_name, "NVIDIA NIM")
        self.assertFalse(updated.is_offline_mode())
        safe = updated.to_safe_dict()
        self.assertTrue(safe["api_key_masked"].startswith("nvap"))

    def test_layer1_hard_filter_drops_honeypot_and_low_liq(self) -> None:
        honeypot = RawRadarEvent(
            token_address="0xHONEY",
            chain="base",
            symbol="SCAM",
            name="Scam Coin",
            price_usd=0.01,
            mc_usd=100_000,
            liquidity_usd=50_000,
            volume_5m_usd=10_000,
            contract_flags={"honeypot": True},
        )
        res = self.radar.ingest_and_screen(honeypot)
        self.assertEqual(res["screen_status"], "DROP_JUNK")
        self.assertIn("Honeypot", res["screen_reason"])

        low_liq = RawRadarEvent(
            token_address="0xLOWLIQ",
            chain="solana",
            symbol="DUST",
            name="Dust Coin",
            price_usd=0.0001,
            mc_usd=20_000,
            liquidity_usd=2_500,
            volume_5m_usd=3_000,
        )
        res2 = self.radar.ingest_and_screen(low_liq)
        self.assertEqual(res2["screen_status"], "DROP_JUNK")

    def test_layer1_passes_early_divergence_gem(self) -> None:
        gem = RawRadarEvent(
            token_address="So111AlphaGem",
            chain="solana",
            symbol="NEURAL",
            name="Neural Agent",
            price_usd=0.0025,
            mc_usd=1_800_000,
            liquidity_usd=145_000,
            volume_5m_usd=88_000,
            smart_money_buys=6,
            smart_money_net_usd=42_000,
            x_kol_mentions_15m=8,
            tg_mentions_15m=45,
            mention_velocity_ratio=4.6,
            social_bot_score=0.15,
        )
        res = self.radar.ingest_and_screen(gem)
        self.assertEqual(res["screen_status"], "PASS_TOP5")
        self.assertGreaterEqual(res["early_divergence_score"], 70.0)


if __name__ == "__main__":
    unittest.main()
