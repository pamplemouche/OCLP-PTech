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


WORKFLOW_CANDIDATES = (
    # Real repo layout (GitHub Actions).
    Path(".github/workflows/oclp-ptech-macos.yml"),
    # Local staging layout: workflows are kept at the staging root because
    # the GitHub connector cannot write .github/workflows/.
    Path("workflows/oclp-ptech-macos.yml"),
)


def find_workflow(root):
    for rel in WORKFLOW_CANDIDATES:
        candidate = Path(root) / rel
        if candidate.is_file():
            return candidate
    return None


class WorkflowTests(unittest.TestCase):
    def test_find_workflow_searches_both_layouts(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self.assertIsNone(find_workflow(root))
            staging_wf = root / "workflows/oclp-ptech-macos.yml"
            staging_wf.parent.mkdir(parents=True)
            staging_wf.write_text("staging")
            self.assertEqual(find_workflow(root), staging_wf)
            repo_wf = root / ".github/workflows/oclp-ptech-macos.yml"
            repo_wf.parent.mkdir(parents=True)
            repo_wf.write_text("repo")
            # The real repo workflow wins when both exist.
            self.assertEqual(find_workflow(root), repo_wf)

    def test_workflow_and_build_script_clean_and_strict_verify(self):
        # The workflow on GitHub today is older than the staging one (no
        # Developer ID branch, no find-based cleanup in the YAML): the
        # AppleDouble cleanup + strict verify live in the build script,
        # which the workflow runs. Assert the combined guarantee so the
        # test passes in the repo layout and in the staging layout alike.
        wf_path = find_workflow(ROOT)
        self.assertIsNotNone(
            wf_path,
            "oclp-ptech-macos.yml not found in .github/workflows/ or workflows/")
        wf = wf_path.read_text()
        script = (ROOT / "scripts" / "build_macos_app.py").read_text()

        # The workflow builds through the script and runs these tests.
        self.assertIn("scripts/build_macos_app.py", wf)
        self.assertIn("golden/tests", wf)

        # Build script: strips AppleDouble before signing, strict-verifies.
        self.assertIn("clean_appledouble", script)
        self.assertIn('"__MACOSX"', script)
        self.assertIn('startswith("._")', script)
        self.assertIn('"--verify", "--deep", "--strict"', script)

        # Combined: cleanup and strict verify are enforced somewhere in
        # the pipeline (script today, plus the YAML once it is pushed).
        combined = wf + script
        self.assertTrue('find "$APP" -name "__MACOSX"' in wf
                        or "clean_appledouble" in script)
        self.assertGreaterEqual(
            combined.count("codesign --verify --deep --strict")
            + combined.count('"--verify", "--deep", "--strict"'), 1)

        # Real launch smoke: silent early exit 0 must fail, marker required.
        self.assertIn("smoke launch", script)
        self.assertIn("PTECH_MAIN_STARTED", script)
        self.assertIn("exited early", script)
        self.assertNotIn("clean headless exit 0", wf + script)
        # Launcher must CALL main(), not just import the module.
        self.assertIn("from oclp_r.application_entry import main", script)
        self.assertIn("sys.exit(main())", script)
        self.assertNotIn("application_entry import *", script.replace(
            "``from oclp_r.application_entry import *``", ""))



class SmokeLaunchTests(unittest.TestCase):
    def test_early_silent_exit_zero_fails(self):
        with tempfile.TemporaryDirectory() as td:
            app = make_app(td)
            class FakeProc:
                returncode = 0
                def poll(self): return 0
            with mock.patch.object(build.sys, "platform", "darwin"), \
                 mock.patch.object(build.subprocess, "Popen", return_value=FakeProc()):
                with self.assertRaises(RuntimeError):
                    build.smoke_launch(app, seconds=1)


if __name__ == "__main__":
    unittest.main()
