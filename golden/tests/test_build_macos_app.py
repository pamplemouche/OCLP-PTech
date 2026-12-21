import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "build_macos_app", ROOT / "scripts" / "build_macos_app.py")
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)


def make_app(base):
    app = Path(base) / "OCLP-PTech.app"
    (app / "Contents/MacOS").mkdir(parents=True)
    (app / "Contents/MacOS/OCLP-PTech").write_bytes(b"\xcf\xfa\xed\xfe")
    plist_dir = app / "Contents/Resources/payloads/Kexts/Plists/PlatformPlugin/MacBookPro9,2"
    plist_dir.mkdir(parents=True)
    (plist_dir / "Info.plist").write_text("<plist/>")
    macosx = app / "Contents/Resources/payloads/Kexts/Plists/__MACOSX/PlatformPlugin/MacBookPro9,2"
    macosx.mkdir(parents=True)
    (macosx / "._Info.plist").write_bytes(b"appledouble")
    (plist_dir / "._Info.plist").write_bytes(b"appledouble")
    (app / "Contents/Resources/._.DS_Store").write_bytes(b"appledouble")
    return app


class CleanAppleDoubleTests(unittest.TestCase):
    def test_removes_macosx_dirs_and_dot_underscore_files(self):
        with tempfile.TemporaryDirectory() as td:
            app = make_app(td)
            removed = build.clean_appledouble(app)
            self.assertEqual(build.find_appledouble(app), [])
            self.assertTrue(any("__MACOSX" in str(p) for p in removed))
            # Real payload files survive.
            self.assertTrue((app / "Contents/Resources/payloads/Kexts/Plists/"
                             "PlatformPlugin/MacBookPro9,2/Info.plist").exists())
            self.assertTrue((app / "Contents/MacOS/OCLP-PTech").exists())

    def test_clean_is_idempotent(self):
        with tempfile.TemporaryDirectory() as td:
            app = make_app(td)
            build.clean_appledouble(app)
            self.assertEqual(build.clean_appledouble(app), [])


class SignAndVerifyTests(unittest.TestCase):
    def test_cleans_before_signing_then_strict_verifies(self):
        with tempfile.TemporaryDirectory() as td:
            app = make_app(td)
            calls = []

            def fake_check_call(cmd, **kw):
                # At signing time no AppleDouble may remain in the bundle.
                self.assertEqual(build.find_appledouble(app), [])
                calls.append(cmd)

            with mock.patch.object(build.subprocess, "check_call", fake_check_call):
                build.sign_and_verify(app)
            self.assertEqual(calls[0][:4], ["codesign", "--force", "--deep", "--sign"])
            self.assertEqual(calls[1][:5],
                             ["codesign", "--verify", "--deep", "--strict", "--verbose=2"])


class WorkflowTests(unittest.TestCase):
    def test_workflow_cleans_and_strict_verifies_everywhere(self):
        wf = (ROOT / "workflows" / "oclp-ptech-macos.yml").read_text()
        self.assertIn('find "$APP" -name "__MACOSX"', wf)
        self.assertIn('find "$APP" -name "._*"', wf)
        # ad-hoc branch, Developer ID branch, packaged copy, smoke step
        self.assertGreaterEqual(wf.count("codesign --verify --deep --strict"), 4)
        self.assertIn("smoke launch", wf)
        self.assertIn("Traceback|ModuleNotFoundError|ImportError", wf)


if __name__ == "__main__":
    unittest.main()
