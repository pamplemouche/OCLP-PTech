import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import analyze_panic
import gt1_profiles


class TestProfiles(unittest.TestCase):
    def test_escalier_une_variable(self):
        # VA bloqué partout sauf C et E ; Metal coupé en B et C.
        for pid in ("A-framebuffer-seul", "B-accel-sans-metal-sans-va",
                    "D-accel-metal"):
            ids = [b["Identifier"] for b in
                   gt1_profiles.fragment(pid)["Kernel"]["Block"]]
            self.assertIn("com.apple.driver.AppleIntelIVBVA", ids)
        for pid in ("B-accel-sans-metal-sans-va", "C-accel-avec-va"):
            args = gt1_profiles.fragment(pid)["NVRAM"]["Add"][
                "7C436110-AB2A-4BBB-A880-FE41995C9F82"]["boot-args"]
            self.assertIn("igfxgl=1", args)

    def test_spoof_et_platform(self):
        props = gt1_profiles.fragment("B-accel-sans-metal-sans-va")[
            "DeviceProperties"]["Add"][gt1_profiles.IGPU_PATH]
        self.assertEqual(props["device-id"], "66010000")
        self.assertEqual(props["AAPL,ig-platform-id"], "03006601")
        props4 = gt1_profiles.fragment(
            "A-framebuffer-seul", "04006601")[
            "DeviceProperties"]["Add"][gt1_profiles.IGPU_PATH]
        self.assertEqual(props4["AAPL,ig-platform-id"], "04006601")

    def test_pas_de_guc_gen7(self):
        for pid in gt1_profiles.PROFILES:
            frag = str(gt1_profiles.fragment(pid))
            self.assertNotIn("igfxfw=2", frag.replace(
                "igfxfw sans objet", ""))


class TestPanic(unittest.TestCase):
    def test_classe_mfx(self):
        hits = analyze_panic.analyze(
            "panic: AppleIntelIVBVA MFX init failed")
        self.assertTrue(any("MFX" in h["cause"] for h in hits))

    def test_classe_framebuffer(self):
        hits = analyze_panic.analyze(
            "AppleIntelFramebufferCapri connector LVDS stolen")
        self.assertTrue(any("Framebuffer" in h["cause"] for h in hits))

    def test_inconnu(self):
        self.assertEqual(analyze_panic.analyze("rien de connu"), [])


if __name__ == "__main__":
    unittest.main()
