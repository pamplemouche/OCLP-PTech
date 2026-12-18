import json
import os
import plistlib
import struct
import sys
import tempfile
import unittest
import zipfile
import zlib

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import linux_prepare as lp


class TestLinuxPrepare(unittest.TestCase):
    def test_plan_honest(self):
        p = lp.plan()
        self.assertTrue(any("kmutil" in m["step"]
                            for m in p["macos_only"]))
        self.assertIn("pas d'image bootable", p["promise"])

    def test_preflight(self):
        pf = lp.preflight(".")
        self.assertIn("disk_free_gb", pf)
        self.assertIn("python3", pf["tools"])

    def test_ipsw_inventory(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "x.ipsw")
            manifest = plistlib.dumps(
                {"ProductVersion": "27.2.1",
                 "ProductBuildVersion": "26B131"})
            with zipfile.ZipFile(path, "w") as z:
                z.writestr("BuildManifest.plist", manifest)
                z.writestr("kernelcache", b"x" * 10)
            inv = lp.ipsw_inventory(path)
            self.assertEqual(inv["product_build"], "26B131")
            self.assertEqual(inv["member_count"], 2)

    def test_xar_inventory(self):
        toc = (b'<?xml version="1.0"?><xar><toc><file id="1">'
               b'<name>SharedSupport.dmg</name><data>'
               b'<size>123</size></data></file></toc></xar>')
        comp = zlib.compress(toc)
        header = struct.pack(">IHHQQI", 0x78617221, 28, 1,
                             len(comp), len(toc), 1)
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "x.pkg")
            with open(path, "wb") as f:
                f.write(header + comp)
            inv = lp.xar_inventory(path)
            self.assertEqual(inv["files"][0]["name"],
                             "SharedSupport.dmg")
            self.assertEqual(inv["files"][0]["size"], 123)

    def test_dmg_not_udif(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "x.dmg")
            with open(path, "wb") as f:
                f.write(b"\0" * 1024)
            self.assertFalse(lp.dmg_inventory(path)["udif"])

    def test_kit(self):
        with tempfile.TemporaryDirectory() as d:
            m = lp.make_kit(d, [], [])
            self.assertEqual(m["prepared_on"], "linux")
            self.assertTrue(os.access(
                os.path.join(d, "finish-on-mac.command"), os.X_OK))
            with open(os.path.join(d, "kit-manifest.json")) as f:
                self.assertIn("macos_only_remaining", json.load(f))


if __name__ == "__main__":
    unittest.main()
