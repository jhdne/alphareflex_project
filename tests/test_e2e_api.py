import os
import tempfile
import unittest

from fastapi.testclient import TestClient

from alphareflex.api import create_app


class TestE2EAPI(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        self.app = create_app(db_path=self.tmp.name)
        self.client = TestClient(self.app)

    def tearDown(self) -> None:
        if os.path.exists(self.tmp.name):
            os.unlink(self.tmp.name)

    def test_ui_homepage_and_dashboard_api(self) -> None:
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("AlphaReflex", resp.text)
        self.assertIn("自定义模型配置", resp.text)

        dash = self.client.get("/api/dashboard")
        self.assertEqual(dash.status_code, 200)
        data = dash.json()
        self.assertIn("stats", data)
        self.assertEqual(len(data["model_configs"]), 2)
        self.assertGreaterEqual(len(data["playbooks"]), 3)

    def test_model_config_update_and_test(self) -> None:
        put_resp = self.client.put(
            "/api/models/deep_reasoner",
            json={
                "provider_name": "Gemini Pro Custom",
                "base_url": "builtin://offline",
                "api_key": "",
                "model_name": "gemini-2.5-pro",
                "temperature": 0.25,
                "max_tokens": 2048,
                "timeout_sec": 40,
                "enabled": True,
            },
        )
        self.assertEqual(put_resp.status_code, 200)
        self.assertEqual(put_resp.json()["provider_name"], "Gemini Pro Custom")

        test_resp = self.client.post("/api/models/deep_reasoner/test")
        self.assertEqual(test_resp.status_code, 200)
        self.assertTrue(test_resp.json()["ok"])

    def test_e2e_ingest_simulate_and_playbook_lifecycle(self) -> None:
        # 1. Ingest a strong Alpha signal via API
        ing = self.client.post(
            "/api/radar/ingest",
            json={
                "token_address": "So111APIAlpha",
                "chain": "solana",
                "symbol": "APIGEM",
                "name": "API Gem",
                "price_usd": 0.008,
                "mc_usd": 1_500_000,
                "liquidity_usd": 150_000,
                "volume_5m_usd": 90_000,
                "smart_money_buys": 6,
                "smart_money_net_usd": 45_000,
                "x_kol_mentions_15m": 7,
                "tg_mentions_15m": 40,
                "mention_velocity_ratio": 4.4,
                "social_bot_score": 0.15,
            },
        )
        self.assertEqual(ing.status_code, 200)
        ing_data = ing.json()
        self.assertEqual(ing_data["signal"]["screen_status"], "PASS_TOP5")
        self.assertIn(ing_data["debate"]["judge_grade"], ("S", "A"))

        # 2. Run full demo evolution simulation via API
        sim = self.client.post("/api/demo/simulate")
        self.assertEqual(sim.status_code, 200)
        sim_data = sim.json()
        self.assertEqual(sim_data["second_rug_after_evolution"]["debate"]["judge_grade"], "C")

        # 3. Create & toggle a custom Playbook rule
        pb = self.client.post(
            "/api/playbooks",
            json={
                "category": "RUG",
                "title": "测试自定义风控规则",
                "condition_summary": "测试条件",
                "action_directive": "降级为C级",
                "priority_weight": 1.6,
            },
        )
        self.assertEqual(pb.status_code, 200)
        rule_code = pb.json()["rule_code"]

        tog = self.client.patch(
            f"/api/playbooks/{rule_code}/status",
            json={"status": "DECAYED"},
        )
        self.assertEqual(tog.status_code, 200)
        self.assertEqual(tog.json()["status"], "DECAYED")

        # 4. Verify dashboard reflects all evolved state
        dash = self.client.get("/api/dashboard").json()
        self.assertGreater(dash["stats"]["reflections"], 0)
        self.assertGreater(dash["stats"]["total_debates"], 1)


if __name__ == "__main__":
    unittest.main()
