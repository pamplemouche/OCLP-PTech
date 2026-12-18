import hashlib
import json
import os
import plistlib
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import netinst  # noqa: E402


def fake_runner_factory(disk=None):
    calls = []

    def runner(argv, cwd=None, check=True):
        calls.append((argv, cwd))
        if argv[:2] == ["sysctl", "-n"]:
            return 0, "MacBookPro9,2\n"
        if argv[:3] == ["diskutil", "info", "-plist"]:
            return 0, plistlib.dumps(disk or {}).decode()
        if argv[:2] == ["git", "-C"] and "rev-parse" in argv:
            return 0, netinst.load_pins()["hao"]["commit"] + "\n"
        return 0, ""
    runner.calls = calls
    return runner


class TestNetinst(unittest.TestCase):
    def test_inventory_reports_missing_critical(self):
        inv = netinst.inventory_tools(which=lambda n: None)
        self.assertIn("kmutil", inv["critical_missing"])
        self.assertFalse(inv["can_construct"])

    def test_target_proven_only_mbp92(self):
        self.assertTrue(netinst.target_for_model(
            "MacBookPro9,2")["destructive_allowed"])
        self.assertFalse(netinst.target_for_model(
            "MacBookPro9,1")["destructive_allowed"])

    def test_state_resume_sessions(self):
        with tempfile.TemporaryDirectory() as d:
            orch = netinst.Orchestrator(d, log=lambda *a: None)
            orch.begin_session()
            orch.mark("fetch", "done", {"ready_to_build": True})
            again = netinst.Orchestrator(d, log=lambda *a: None)
            self.assertTrue(again.stage_done("fetch"))
            self.assertEqual(len(again.state["sessions"]), 1)

    def test_prefilled_linux_cache_skips_network(self):
        with tempfile.TemporaryDirectory() as d:
            cache = os.path.join(d, "linux-cache")
            os.makedirs(os.path.join(cache, "ipsw-members"))
            for i in range(4):
                with open(os.path.join(
                        cache, "ipsw-members",
                        "m%d.verified.json" % i), "w") as f:
                    f.write("{}")
            inputs = {}
            for row_id, name in (("installer", "InstallAssistant.pkg"),
                                 ("oclp_support", "Universal-Binaries.dmg"),
                                 ("kdk", "KDK.dmg"),
                                 ("opencore", "OpenCore.zip")):
                data = row_id.encode()
                with open(os.path.join(cache, name), "wb") as f:
                    f.write(data)
                inputs[row_id] = {
                    "id": row_id, "file": name, "url": "https://x/" + name,
                    "size": len(data),
                    "sha256": hashlib.sha256(data).hexdigest()}
            inputs["ipsw_27_0"] = {
                "id": "ipsw_27_0", "file": "x.ipsw",
                "url": "https://x/x.ipsw", "size": 1, "sha256": "0" * 64}

            def boom(*a, **k):
                raise AssertionError("reseau interdit: cache pre-rempli")
            orch = netinst.Orchestrator(d, cache=cache,
                                        log=lambda *a: None)
            result = netinst.fetch_pieces(
                orch, inputs=inputs, downloader=boom, partial=boom)
            self.assertEqual(result["ipsw_27_0"]["status"],
                             "partial-verified")
            self.assertTrue(orch.state["stages"]["fetch"]["detail"]
                            ["ready_to_build"])

    def test_build_blocked_without_kmutil(self):
        with tempfile.TemporaryDirectory() as d:
            orch = netinst.Orchestrator(d, log=lambda *a: None)
            inv = netinst.inventory_tools(which=lambda n: None)
            with self.assertRaises(netinst.NetinstError):
                netinst.build_image(orch, inventory=inv, pieces={})
            self.assertEqual(orch.state["stages"]["build"]["status"],
                             "blocked")

    def test_restore_requires_exact_confirmation(self):
        with tempfile.TemporaryDirectory() as d:
            runner = fake_runner_factory()
            orch = netinst.Orchestrator(d, runner=runner,
                                        log=lambda *a: None)
            with self.assertRaises(netinst.NetinstError):
                netinst.restore_image(orch, d, "disk4s2", "oui")
            self.assertEqual(runner.calls, [])

    def test_restore_refuses_internal_and_whole_disk(self):
        info = {"WholeDisk": False, "Internal": True,
                "TotalSize": 250 * 1000 ** 3}
        with self.assertRaises(netinst.NetinstError):
            netinst.validate_restore_target(info, "disk0s2")
        info["WholeDisk"] = True
        with self.assertRaises(netinst.NetinstError):
            netinst.validate_restore_target(info, "disk4",
                                            allow_internal=True)

    def test_restore_command_and_flow(self):
        with tempfile.TemporaryDirectory() as d:
            image = os.path.join(d, "golden.dmg")
            with open(image, "wb") as f:
                f.write(b"x")
            disk = {"WholeDisk": False, "Internal": False,
                    "TotalSize": 250 * 1000 ** 3,
                    "VolumeName": "GoldenGate"}
            runner = fake_runner_factory(disk)
            orch = netinst.Orchestrator(d, runner=runner,
                                        log=lambda *a: None)
            netinst.restore_image(orch, image, "disk4s2",
                                  "EFFACER disk4s2")
            argv = [c[0] for c in runner.calls
                    if c[0] and c[0][0] == "asr"][0]
            self.assertEqual(argv, netinst.restore_command(
                image, "disk4s2"))
            self.assertTrue(orch.stage_done("restore"))

    def test_make_key_layout(self):
        with tempfile.TemporaryDirectory() as d:
            efi = os.path.join(d, "efi-src")
            os.makedirs(os.path.join(efi, "EFI", "BOOT"))
            with open(os.path.join(efi, "EFI", "BOOT",
                                   "BOOTx64.efi"), "wb") as f:
                f.write(b"MZ")
            recovery = os.path.join(d, "recovery")
            os.makedirs(recovery)
            for name in ("BaseSystem.dmg", "BaseSystem.chunklist"):
                with open(os.path.join(recovery, name), "wb") as f:
                    f.write(b"x")
            dest = os.path.join(d, "key")
            manifest = netinst.prepare_key(dest, efi, recovery)
            self.assertFalse(manifest["apple_binaries_hosted_by_ptech"])
            for rel in ("EFI/BOOT/BOOTx64.efi",
                        "com.apple.recovery.boot/BaseSystem.dmg",
                        "com.apple.recovery.boot/BaseSystem.chunklist",
                        "PTech/golden/netinst.py",
                        "PTech/golden/netinst.command",
                        "PTech/LISEZ-MOI.txt"):
                self.assertTrue(os.path.exists(os.path.join(dest, rel)),
                                rel)
            self.assertTrue(os.access(os.path.join(
                dest, "PTech/golden/netinst.command"), os.X_OK))

    def test_make_key_refuses_incomplete_recovery(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(netinst.NetinstError):
                netinst.prepare_key(os.path.join(d, "key"), d, d)


if __name__ == "__main__":
    unittest.main()
