import plistlib
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import make_injector


class TestInjector(unittest.TestCase):
    def test_profiles_spoof_0156_to_0166(self):
        for profile in make_injector.PROFILES.values():
            self.assertEqual(profile["device_id"], 0x0156)
            self.assertEqual(profile["spoof_id"], 0x0166)

    def test_bundle_plist(self):
        with tempfile.TemporaryDirectory() as tmp:
            bundle = make_injector.make_injector(tmp, "celeron-1366")
            info = plistlib.loads(
                (bundle / "Contents" / "Info.plist").read_bytes())
            pers = info["IOKitPersonalities"]["PTechIntelHD"]
            self.assertEqual(pers["IOPCIPrimaryMatch"], "0x01568086")
            self.assertEqual(
                int.from_bytes(pers["AAPL,ig-platform-id"], "little"),
                0x01660003)
            self.assertNotIn("CFBundleExecutable", info)

    def test_minimal_has_no_memory_patch(self):
        props = make_injector.device_properties(
            make_injector.PROFILES["celeron-minimal"])
        self.assertNotIn("framebuffer-stolenmem", props)


if __name__ == "__main__":
    unittest.main()
