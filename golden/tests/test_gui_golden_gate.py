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

    def test_detected_model_real_mac_nested_computer(self):
        # Vrai MacBookPro9,2 : custom_model None, modèle réel imbriqué
        # dans constants.computer.real_model (bug « ? aucune cible »).
        class Computer: real_model = "MacBookPro9,2"
        class C:
            custom_model = None
            computer = Computer()
        self.assertEqual(gg.detected_model(C()), "MacBookPro9,2")
        self.assertTrue(gg.decide_target(gg.detected_model(C()))["known"])

    def test_window_fits_1280x800_and_scrolls(self):
        w, h = gg.window_size_for_display(1280, 800)
        self.assertLessEqual(w, 1240)
        self.assertLessEqual(h, 710)
        src = Path(gg.__file__).read_text()
        self.assertIn("wx.ScrolledWindow", src)
        self.assertIn("wx.RESIZE_BORDER", src)
        self.assertIn("footer = wx.Panel", src)  # boutons toujours visibles


if __name__ == "__main__":
    unittest.main()


class PreflightResumeTests(unittest.TestCase):
    def test_parse_pmset_and_diskutil(self):
        self.assertEqual(
            gg.parse_pmset("Now drawing from 'AC Power'\n -InternalBattery-0 87%"),
            {"ac": True, "percent": 87})
        self.assertFalse(gg.parse_pmset(
            "Now drawing from 'Battery Power'\n 42%")["ac"])
        disks = gg.parse_diskutil_external(
            "/dev/disk0 (internal, physical):\n"
            "/dev/disk2 (external, physical):\n"
            "   0:      GUID_partition_scheme                        *500.1 GB\n")
        self.assertEqual(len(disks), 1)
        self.assertIn("/dev/disk2", disks[0])

    def test_session_resume_visible_and_eta(self):
        import json, tempfile
        with tempfile.TemporaryDirectory() as d:
            cache = Path(d)
            row = gg.load_rows()["installer"]
            (cache / "InstallAssistant.pkg.part.json").write_text(json.dumps(
                {"size": row["size"], "done": list(range(100))}))
            state = gg.session_state(cache)
            piece = [p for p in state["pieces"]
                     if p["id"] == "installer"][0]
            self.assertEqual(piece["state"], "partial")
            self.assertEqual(piece["done"], 100 * 8 * 1024 * 1024)
            self.assertTrue(state["resumable"])
            self.assertGreater(state["eta_seconds"], 0)
            self.assertAlmostEqual(state["saved_vs_full_ipsw"] / 1e9,
                                   6.27, delta=0.01)

    def test_cached_verified_skipped_instantly(self):
        import json, tempfile
        with tempfile.TemporaryDirectory() as d:
            cache = Path(d)
            row = gg.load_rows()["oclp_support"]
            f = cache / row["file"]
            f.write_bytes(b"x" * 10)
            Path(str(f) + ".verified.json").write_text(json.dumps(
                {"size": 10, "sha256": row["sha256"]}))
            piece = gg.piece_status({**row, "size": 10}, cache)
            self.assertEqual(piece["state"], "cached")
            self.assertEqual(piece["percent"], 100.0)

    def test_preflight_instant_no_disk_write(self):
        import tempfile
        def runner(cmd):
            if cmd[0] == "pmset":
                return "Now drawing from 'AC Power'\n 90%"
            return ("/dev/disk2 (external, physical):\n"
                    "   0: GUID_partition_scheme *500.1 GB\n")
        with tempfile.TemporaryDirectory() as d:
            checks = gg.preflight("MacBookPro9,2", cache=Path(d),
                                  runner=runner)
            by_name = {c["name"]: c for c in checks}
            self.assertTrue(by_name["modèle"]["ok"])
            self.assertTrue(by_name["disque externe"]["ok"])
            self.assertTrue(by_name["alimentation"]["ok"])
            self.assertIn("reste", by_name["reprise"]["detail"])
            self.assertEqual(list(Path(d).iterdir()), [])  # zéro écriture

    def test_format_eta_bytes(self):
        self.assertEqual(gg.format_eta(31 * 60), "31 min 00 s")
        self.assertIn("Go", gg.format_bytes(19_330_000_000))

    def test_engine_parallel_manual_and_log(self):
        import tempfile, threading
        barrier = threading.Barrier(3, timeout=5)
        seen = []

        class FakeFast:
            @staticmethod
            def download(url, path, **kw):
                barrier.wait()  # prouve le lancement ensemble
                kw["progress"](kw["size"] or 1, kw["size"] or 1)
                return path

        class FakeRanged:
            @staticmethod
            def download_wanted(url, out_dir, **kw):
                barrier.wait()
                kw["progress"](gg.IPSW_PARTIAL_BYTES,
                               gg.IPSW_PARTIAL_BYTES)
                return {}

        original = gg._load_golden_module
        gg._load_golden_module = lambda name, golden_dir=gg.GOLDEN_DIR: \
            FakeFast if name == "fast_fetch" else FakeRanged
        try:
            with tempfile.TemporaryDirectory() as d:
                engine = gg.DownloadEngine(cache=Path(d),
                                           log=seen.append)
                results = engine.run()
        finally:
            gg._load_golden_module = original
        self.assertEqual(results["kdk"], "manual")
        self.assertEqual(results["opencore"], "manual")
        self.assertTrue(any("IPSW partiel" in m for m in seen))


class ModeChoiceTests(unittest.TestCase):
    def test_netinst_vs_preinst_plans(self):
        net = gg.build_plan("MacBookPro9,2", mode="netinst")
        pre = gg.build_plan("MacBookPro9,2", mode="preinst")
        self.assertEqual(net["mode"], "netinst")
        self.assertIn("4 Go", net["mode_label"])
        self.assertTrue(any("recovery" in s for s in net["steps"]))
        self.assertTrue(any("EFFACER" in s for s in net["steps"]))
        self.assertIn("netinst.py", " ".join(net["mode_command"]))
        self.assertIn("make-key", net["mode_command"])
        self.assertEqual(pre["mode"], "preinst")
        self.assertTrue(any("ce Mac" in s for s in pre["steps"]))
        self.assertIn("reprendre.command", " ".join(pre["mode_command"]))
        self.assertNotEqual(net["steps"], pre["steps"])
        for plan in (net, pre):
            self.assertTrue(plan["requires_explicit_disk_confirmation"])
            self.assertEqual([m["mode"] for m in plan["modes"]],
                             ["netinst", "preinst"])

    def test_unknown_mode_falls_back_preinst(self):
        self.assertEqual(gg.build_plan(None, mode="nimporte")["mode"],
                         "preinst")
        self.assertEqual(gg.mode_info("netinst")["action"],
                         "Préparer la clé netinst")


class AllowInternalTests(unittest.TestCase):
    def test_allow_internal_visible_plan_and_command(self):
        off = gg.build_plan("MacBookPro9,2", mode="netinst")
        on = gg.build_plan("MacBookPro9,2", mode="netinst", allow_internal=True)
        self.assertFalse(off["allow_internal"]["enabled"])
        self.assertNotIn("--allow-internal", off["mode_command"])
        self.assertTrue(on["allow_internal"]["enabled"])
        self.assertIn("--allow-internal", on["mode_command"])
        self.assertIn("partition interne", on["allow_internal"]["label"])
        self.assertTrue(any("diskXsY" in w for w in on["warnings"]))
        self.assertTrue(any("EFFACER" in s for s in on["steps"]))
        self.assertTrue(on["requires_explicit_disk_confirmation"])
        self.assertIn("--allow-internal", on["netinst_restore_command"])


class CacheChoiceTests(unittest.TestCase):
    def _usage(self, frees):
        from collections import namedtuple
        Usage = namedtuple("Usage", "total used free")
        return lambda path: Usage(0, 0, frees[Path(path).name])

    def test_external_hdd_chosen_without_env_var(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            root, home = Path(d) / "Volumes", Path(d) / "home"
            (root / "HDD-externe").mkdir(parents=True)
            (root / "Petite-cle").mkdir()
            (root / "TimeMachine").mkdir()
            (root / "TimeMachine" / "Backups.backupdb").mkdir()
            home.mkdir()
            got = gg.resolve_cache_dir(
                env={}, home=home, volumes_root=root,
                required=100, same_device_ok=True,
                usage=self._usage({"HDD-externe": 200,
                                   "Petite-cle": 50,
                                   "TimeMachine": 999}))
            self.assertEqual(got["path"],
                             root / "HDD-externe"
                             / "PTech-GoldenGate-cache")
            self.assertIn("externe", got["source"])

    def test_env_override_and_home_fallback(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            home = Path(d) / "home"; home.mkdir()
            got = gg.resolve_cache_dir(
                env={"PTECH_CACHE": "/Volumes/X/cache"}, home=home,
                volumes_root=Path(d) / "absent")
            self.assertEqual(str(got["path"]), "/Volumes/X/cache")
            got = gg.resolve_cache_dir(
                env={}, home=home, volumes_root=Path(d) / "absent")
            self.assertEqual(got["path"],
                             home / "PTech-GoldenGate-cache")
            self.assertIn("interne", got["source"])

    def test_existing_partial_cache_never_orphaned(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            root, home = Path(d) / "Volumes", Path(d) / "home"
            (root / "HDD").mkdir(parents=True)
            cache = home / "PTech-GoldenGate-cache"
            cache.mkdir(parents=True)
            (cache / "x.part.json").write_text("{}")
            got = gg.resolve_cache_dir(
                env={}, home=home, volumes_root=root, required=1,
                same_device_ok=True,
                usage=self._usage({"HDD": 10 ** 12}))
            self.assertEqual(got["path"], cache)
            self.assertIn("reprise", got["source"])
