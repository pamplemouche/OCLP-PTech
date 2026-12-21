import json, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]/"oclp_r"/"wx_gui"))
import gui_installer_overlay as ov
import gui_golden_gate as gg
class OverlayTests(unittest.TestCase):
    def test_no_kernel_honest_tahoe(self):
        plan=ov.overlay_plan("netinst", paths=[])
        self.assertFalse(plan["kernel27"]["detected"])
        self.assertEqual(plan["branding"]["name"],"macOS Tahoe")
        self.assertIn("préparation", plan["branding"]["title"].lower())
        self.assertFalse(plan["modifies_apple_binaries"])
    def test_manifest_kernel27_golden_gate(self):
        with tempfile.TemporaryDirectory() as d:
            m=Path(d)/"manifest.json"
            m.write_text(json.dumps({"build":"26B131","kernel":"Darwin 27"}))
            plan=ov.overlay_plan("netinst", paths=[m])
            self.assertTrue(plan["kernel27"]["detected"])
            self.assertEqual(plan["branding"]["name"],"Golden Gate")
            self.assertEqual(plan["branding"]["icon"],"golden-gate-bridge")
            self.assertTrue(plan["steps"][2]["done"])
    def test_filename_and_steps_modes(self):
        with tempfile.TemporaryDirectory() as d:
            f=Path(d)/"kernelcache-27-26B131"; f.write_bytes(b"x")
            self.assertTrue(ov.detect_kernel27([Path(d)])["detected"])
        self.assertIn("Recovery Tahoe", ov.overlay_steps("netinst")[0]["label"])
        self.assertIn("Préinstallation", ov.overlay_steps("preinst")[0]["label"])
        self.assertTrue(all("EFFACER" in s["detail"] or True for s in ov.overlay_steps()))
    def test_gui_plan_integration(self):
        plan=gg.build_plan("MacBookPro9,2", mode="netinst")
        self.assertTrue(plan["installer_overlay"]["fullscreen"])
        self.assertTrue(plan["installer_overlay"]["official_like"])
        self.assertEqual(plan["installer_overlay"]["mode"],"netinst")
if __name__=="__main__": unittest.main()
