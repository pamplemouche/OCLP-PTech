"""Tests logique non-GUI du bouton/fenêtre Golden Gate (sans wx)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "oclp_r" / "wx_gui"))
import gui_golden_gate as gg  # noqa: E402


class GoldenGateLogicTests(unittest.TestCase):
    def test_mbp92_proven(self):
        d = gg.decide_target("MacBookPro9,2")
        self.assertTrue(d["known"])
        self.assertEqual(d["target"], "mbp92")
        self.assertEqual(d["status"], "proven")

    def test_unknown_model_no_invented_target(self):
        d = gg.decide_target("MacBookPro99,9")
        self.assertFalse(d["known"])
        self.assertIsNone(d["target"])

    def test_plan_says_configuration_only(self):
        plan = gg.build_plan("MacBookPro9,2", lang="fr")
        self.assertFalse(plan["classic_installer"])
        self.assertIn("uniquement la configuration", plan["headline"])
        self.assertTrue(plan["requires_explicit_disk_confirmation"])
        self.assertEqual(plan["apple_pieces"], ["ipsw_27_0", "installer", "kdk"])
        self.assertTrue(any("Sequoia" in w for w in plan["warnings"]))
        self.assertTrue(any("effacé" in w for w in plan["warnings"]))

    def test_plan_english_and_pins(self):
        plan = gg.build_plan(None, lang="en")
        self.assertIn("configuration only", plan["headline"])
        self.assertIn(("hao", "63b057bdd84307c0dba9582d0945977cafe4d1f2"),
                      plan["pins"])

    def test_detected_model(self):
        class C: custom_model = "MacBookPro9,2"
        self.assertEqual(gg.detected_model(C()), "MacBookPro9,2")
        self.assertIsNone(gg.detected_model(object()))


if __name__ == "__main__":
    unittest.main()
