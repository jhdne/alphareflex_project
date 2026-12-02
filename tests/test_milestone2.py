import os
import tempfile
import unittest

from alphareflex.db import Database
from alphareflex.layer1_radar import RawRadarEvent
from alphareflex.pipeline import AlphaReflexPipeline


class TestMilestone2(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        self.db = Database(self.tmp.name)
        self.pipeline = AlphaReflexPipeline(self.db)

    def tearDown(self) -> None:
        if os.path.exists(self.tmp.name):
            os.unlink(self.tmp.name)

    def test_adversarial_veto_on_mintable_contract(self) -> None:
        event = RawRadarEvent(
            token_address="0xMINTABLE",
            chain="ethereum",
            symbol="TRAP",
            name="Trap Token",
            price_usd=0.02,
            mc_usd=1_500_000,
            liquidity_usd=120_000,
            volume_5m_usd=65_000,
            smart_money_buys=5,
            smart_money_net_usd=35_000,
            x_kol_mentions_15m=6,
            tg_mentions_15m=35,
            mention_velocity_ratio=4.0,
            contract_flags={"mintable": True},
        )
        res = self.pipeline.process_event(event)
        self.assertEqual(res["signal"]["screen_status"], "PASS_TOP5")
        self.assertEqual(res["debate"]["judge_grade"], "C")
        self.assertTrue(res["debate"]["override_triggered"])
        self.assertIn("RULE-002", res["debate"]["rug_detector"]["matched_rules"])

    def test_alpha_surge_reinforces_playbook(self) -> None:
        initial_rule1 = next(
            r for r in self.db.get_active_playbooks() if r["rule_code"] == "RULE-001"
        )
        initial_w1 = initial_rule1["priority_weight"]

        gem = RawRadarEvent(
            token_address="So111PUREGEM",
            chain="solana",
            symbol="PUREAI",
            name="Pure AI",
            price_usd=0.01,
            mc_usd=1_400_000,
            liquidity_usd=150_000,
            volume_5m_usd=95_000,
            smart_money_buys=7,
            smart_money_net_usd=50_000,
            x_kol_mentions_15m=8,
            tg_mentions_15m=50,
            mention_velocity_ratio=5.0,
            social_bot_score=0.1,
        )
        res = self.pipeline.process_event(gem)
        self.assertIn(res["debate"]["judge_grade"], ("S", "A"))

        self.pipeline.reflexio.run_evolution_cycle(
            market_overrides={"So111PUREGEM": {"price_usd": 0.025, "liquidity_usd": 220_000}},
            force_all=True,
        )
        updated_rule1 = next(
            r for r in self.db.get_active_playbooks() if r["rule_code"] == "RULE-001"
        )
        self.assertGreater(updated_rule1["priority_weight"], initial_w1)

    def test_full_reflexio_self_evolution_loop(self) -> None:
        out = self.pipeline.run_demo_evolution_scenario()

        # 1. Junk was dropped at Layer 1
        self.assertEqual(out["junk_filtered"]["signal"]["screen_status"], "DROP_JUNK")
        self.assertIsNone(out["junk_filtered"]["debate"])

        # 2. Before evolution, sneaky_rug_1 passed Layer 2 as S or A (no CEX cluster rule yet)
        self.assertIn(out["first_rug_before_evolution"]["debate"]["judge_grade"], ("S", "A"))

        # 3. Alpha gem got S or A
        self.assertIn(out["alpha_gem"]["debate"]["judge_grade"], ("S", "A"))

        # 4. Reflexio processed 6 tracking tasks and created exactly 1 deduplicated CEX-cluster RUG rule
        self.assertEqual(len(out["reflexio_evolutions"]), 6)
        new_rules = [
            r for r in self.db.get_active_playbooks("RUG")
            if "交易所提现" in r["condition_summary"]
        ]
        self.assertEqual(len(new_rules), 1)
        self.assertGreaterEqual(new_rules[0]["priority_weight"], 2.1)

        # 5. Second CEX-cluster copycat is IMMEDIATELY blocked as Grade C by the evolved rule!
        second_debate = out["second_rug_after_evolution"]["debate"]
        self.assertEqual(second_debate["judge_grade"], "C")
        self.assertTrue(second_debate["override_triggered"])
        self.assertIn(new_rules[0]["rule_code"], second_debate["rug_detector"]["matched_rules"])


if __name__ == "__main__":
    unittest.main()
