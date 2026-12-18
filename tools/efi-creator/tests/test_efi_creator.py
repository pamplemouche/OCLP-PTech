"""Tests PTech EFI Creator : mapping, parsing WMI simulé, catalogue, garde-fous."""
import json
import sys
import os
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import efi_creator as ec  # noqa: E402

CATALOG = ec.load_catalog()


def hw(**kwargs):
    base = dict(available=True)
    base.update(kwargs)
    return ec.Hardware(**base)


class TestCatalogue(unittest.TestCase):
    def test_catalogue_valide(self):
        models = [e["model"] for e in CATALOG["models"]]
        self.assertEqual(len(models), len(set(models)), "modèles en double")
        for entry in CATALOG["models"]:
            self.assertRegex(entry["model"], ec.MAC_MODEL_RE)
            self.assertIn(entry["status"], ("proven", "untested", "blocked"))
            self.assertTrue(entry["name"] and entry["family"] and entry["gpu"])

    def test_une_seule_cible_prouvee(self):
        proven = [e["model"] for e in CATALOG["models"] if e["status"] == "proven"]
        self.assertEqual(proven, ["MacBookPro9,2"])

    def test_board_id_jamais_invente(self):
        for entry in CATALOG["models"]:
            if entry["model"] != "MacBookPro9,2":
                self.assertIsNone(entry["board_id"], entry["model"])


class TestParsingWmi(unittest.TestCase):
    def test_boot_camp_mbp92(self):
        parsed = ec.parse_wmi_json(json.dumps({
            "smbios_name": "MacBookPro9,2", "smbios_version": "1.0",
            "manufacturer": "Apple Inc.", "model": "MacBookPro9,2",
            "cpu": "Intel(R) Core(TM) i5-3210M CPU @ 2.50GHz",
            "gpus": ["Intel(R) HD Graphics 4000"],
            "motherboard": "Apple Inc. Mac-6F01561E16C75D06",
            "ram_bytes": 8589934592,
        }))
        self.assertTrue(parsed.is_mac)
        self.assertEqual(parsed.smbios_model, "MacBookPro9,2")
        self.assertAlmostEqual(parsed.ram_gb, 8.0)

    def test_pc_non_mac(self):
        parsed = ec.parse_wmi_json(json.dumps({
            "smbios_name": "MS-7C37", "smbios_version": "1.0",
            "manufacturer": "Micro-Star International", "model": "MS-7C37",
            "cpu": "Intel(R) Core(TM) i7-4770K CPU @ 3.50GHz",
            "gpus": "NVIDIA GeForce GTX 780",
            "motherboard": "Micro-Star Z87-G45", "ram_bytes": 17179869184,
        }))
        self.assertFalse(parsed.is_mac)
        self.assertEqual(parsed.gpus, ["NVIDIA GeForce GTX 780"])


class TestMapping(unittest.TestCase):
    def test_exact_proven(self):
        proposal = ec.propose_target(hw(smbios_model="MacBookPro9,2"), CATALOG)
        self.assertEqual(proposal.kind, "exact")
        self.assertEqual(proposal.entry["status"], "proven")
        self.assertEqual(proposal.warning, "")

    def test_exact_untested_avertit(self):
        proposal = ec.propose_target(hw(smbios_model="MacBookPro11,1"), CATALOG)
        self.assertEqual(proposal.entry["model"], "MacBookPro11,1")
        self.assertIn("untested", proposal.warning)

    def test_exact_blocked(self):
        proposal = ec.propose_target(hw(smbios_model="MacBookPro15,1"), CATALOG)
        self.assertEqual(proposal.entry["status"], "blocked")
        self.assertIn("hors périmètre", proposal.warning)

    def test_mac_inconnu(self):
        proposal = ec.propose_target(hw(smbios_model="MacBookPro99,1"), CATALOG)
        self.assertIsNone(proposal.entry)
        self.assertEqual(proposal.kind, "bloque")
        self.assertTrue(proposal.blocked)

    def test_pc_proche_par_generation(self):
        proposal = ec.propose_target(
            hw(smbios_model="MS-7C37", cpu="Intel(R) Core(TM) i7-4770K"), CATALOG)
        self.assertEqual(proposal.kind, "proche")
        self.assertEqual(proposal.entry["family"], "haswell")
        self.assertIn("pas un Mac", proposal.warning)
        self.assertIn("expérimental", proposal.warning)

    def test_cpu_generation(self):
        self.assertEqual(ec.cpu_generation("Intel Core i5-3210M"), "ivy-bridge")
        self.assertEqual(ec.cpu_generation("Intel Core i7-4770K"), "haswell")
        self.assertEqual(ec.cpu_generation("Intel Core i5-6267U"), "skylake")
        self.assertIsNone(ec.cpu_generation("AMD Ryzen 5 5600"))


class TestCibles(unittest.TestCase):
    def test_cible_reelle_mbp92(self):
        entry = ec.find_model(CATALOG, "macbookpro9,2")
        target = ec.target_json_for(entry)
        self.assertEqual(target["model"], "MacBookPro9,2")
        self.assertIn("oclp_hardware_profile", target)

    def test_cible_minimale_generee(self):
        entry = ec.find_model(CATALOG, "MacBookPro11,1")
        target = ec.target_json_for(entry)
        self.assertEqual(target["model"], "MacBookPro11,1")
        self.assertEqual(set(target["efi_build"]["settings"]),
                         set(ec.DEFAULT_EFI_SETTINGS))
        self.assertEqual(target["ptech"]["status"], "untested")


class TestGardeFous(unittest.TestCase):
    def test_boot_efi_apple_refuse(self):
        with tempfile.TemporaryDirectory() as tmp:
            esp = Path(tmp)
            bad = esp / "EFI" / "Apple" / "CoreServices" / "boot.efi"
            bad.parent.mkdir(parents=True)
            bad.write_bytes(b"x")
            with self.assertRaises(RuntimeError):
                ec.check_no_apple_boot_efi(esp)

    def test_efi_normale_acceptee(self):
        with tempfile.TemporaryDirectory() as tmp:
            esp = Path(tmp)
            ok = esp / "EFI" / "BOOT" / "BOOTx64.efi"
            ok.parent.mkdir(parents=True)
            ok.write_bytes(b"x")
            ec.check_no_apple_boot_efi(esp)  # ne lève pas

    def test_detection_hors_windows(self):
        if sys.platform.startswith("win"):
            self.skipTest("sous Windows la détection est réelle")
        detected = ec.detect_hardware()
        self.assertFalse(detected.available)
        self.assertIn("décision automatique est impossible", detected.reason)



class TestPrepare(unittest.TestCase):
    def test_pieces_completes(self):
        self.assertEqual(len(ec.KIT_PIECES), 3)
        for piece in ec.KIT_PIECES:
            self.assertTrue(piece["url"].startswith("https://"))
            self.assertRegex(piece["sha256"], r"^[0-9a-f]{64}$")
            self.assertGreater(piece["size"], 0)

    def test_dry_run_sans_telechargement(self):
        entry = ec.find_model(CATALOG, "MacBookPro9,2")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "kit"
            result = ec.prepare_kit(entry, hw(), out, dry_run=True,
                                    log=lambda *_: None)
            self.assertTrue(result["dry_run"])
            self.assertFalse(out.exists(), "dry-run ne crée rien")
            self.assertEqual(result["plan"]["download_total"],
                             sum(p["size"] for p in ec.KIT_PIECES))

    def test_avertissement_espace(self):
        entry = ec.find_model(CATALOG, "MacBookPro9,2")
        plan = ec.prepare_plan(entry, Path(tempfile.gettempdir()))
        self.assertEqual(plan["space_warning"],
                         plan["free_space"] < ec.KIT_MIN_FREE)
        self.assertEqual(ec.KIT_MIN_FREE, 200 * 1024 ** 3)

    def test_hash_mismatch_rejete(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "piece.bin"
            src = Path(tmp) / "src.bin"
            src.write_bytes(b"contenu de test")
            with self.assertRaises(RuntimeError):
                ec.download_resumable(src.as_uri(), dest, "0" * 64,
                                      src.stat().st_size, log=lambda *_: None)
            self.assertFalse(dest.exists())

    def test_hash_ok(self):
        import hashlib as _h
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src.bin"
            src.write_bytes(b"x" * 100000)
            digest = _h.sha256(src.read_bytes()).hexdigest()
            dest = Path(tmp) / "piece.bin"
            got = ec.download_resumable(src.as_uri(), dest, digest,
                                        src.stat().st_size, log=lambda *_: None)
            self.assertEqual(got.read_bytes(), src.read_bytes())

    def test_ipsw_inventory(self):
        import plistlib
        import zipfile as _z
        with tempfile.TemporaryDirectory() as tmp:
            ipsw = Path(tmp) / "test.ipsw"
            manifest = plistlib.dumps({
                "ProductVersion": "27.2.1", "ProductBuildVersion": "26B131",
                "BuildIdentities": [{"Manifest": {"KernelCache": {},
                                                   "Cryptex1,RosettaOS": {}}}],
            })
            with _z.ZipFile(ipsw, "w") as archive:
                archive.writestr("BuildManifest.plist", manifest)
                archive.writestr("filesystem.dmg.aea", b"x")
            info = ec.ipsw_inventory(ipsw, Path(tmp) / "info")
            self.assertEqual(info["product_build"], "26B131")
            self.assertIn("Cryptex1,RosettaOS", info["components"])

    def test_xar_toc(self):
        import struct
        import zlib
        toc = (b'<?xml version="1.0"?><xar><toc>'
               b'<file id="1"><name>Payload</name></file>'
               b'<file id="2"><name>PackageInfo</name></file>'
               b'</toc></xar>')
        compressed = zlib.compress(toc)
        header = b"xar!" + struct.pack(">HHQQI", 28, 1, len(compressed),
                                       len(toc), 1)
        self.assertEqual(ec.parse_xar_toc(header + compressed),
                         ["Payload", "PackageInfo"])
        with self.assertRaises(ValueError):
            ec.parse_xar_toc(b"pas un xar du tout, vraiment pas")

    def test_script_finition_garde_fous(self):
        entry = ec.find_model(CATALOG, "MacBookPro9,2")
        script = ec.finish_script(entry)
        for piece in ec.KIT_PIECES:
            self.assertIn(piece["sha256"], script)
        self.assertIn(ec.HAO_PIN, script)
        self.assertIn("diskutil list", script)
        self.assertIn("EFFACER $TARGET_DISK", script)
        self.assertIn("read -r TARGET_DISK", script)
        self.assertNotIn("diskutil eraseDisk", script)
        self.assertNotIn("asr restore", script)

    def test_lisez_moi(self):
        entry = ec.find_model(CATALOG, "MacBookPro11,1")
        texte = ec.lisez_moi(entry)
        self.assertIn("finish-on-mac.command", texte)
        self.assertIn("kmutil", texte)
        self.assertIn("untested", texte)


class TestDecisionAutomatique(unittest.TestCase):
    """L'app décide seule : pas de choix manuel par défaut."""

    def test_ivy_hd4000_vers_mbp92_prouvee(self):
        proposal = ec.decide_target(hw(
            smbios_model="MS-7758",
            cpu="Intel(R) Core(TM) i5-3470 CPU @ 3.20GHz",
            gpus=["Intel(R) HD Graphics 4000"]), CATALOG)
        self.assertEqual(proposal.kind, "proche")
        self.assertEqual(proposal.entry["model"], "MacBookPro9,2")
        self.assertEqual(proposal.entry["status"], "proven")
        self.assertIn("Ivy Bridge + HD 4000 → cible MacBookPro9,2",
                      proposal.justification)

    def test_haswell(self):
        proposal = ec.decide_target(hw(
            smbios_model="MS-7C37", cpu="Intel Core i7-4770K",
            gpus=["Intel(R) HD Graphics 4600"]), CATALOG)
        self.assertEqual(proposal.entry["model"], "MacBookPro11,1")
        self.assertIn("Haswell", proposal.justification)
        self.assertIn("untested", proposal.warning)

    def test_haswell_kepler(self):
        proposal = ec.decide_target(hw(
            smbios_model="MS-7C37", cpu="Intel Core i7-4770K",
            gpus=["Intel(R) HD Graphics 4600", "NVIDIA GeForce GTX 780"]),
            CATALOG)
        self.assertEqual(proposal.entry["model"], "MacBookPro11,3")

    def test_skylake(self):
        proposal = ec.decide_target(hw(
            smbios_model="B150M", cpu="Intel Core i5-6500",
            gpus=["Intel(R) HD Graphics 530"]), CATALOG)
        self.assertEqual(proposal.entry["model"], "MacBookPro13,1")
        self.assertIn("Skylake", proposal.justification)

    def test_kaby_et_coffee(self):
        kaby = ec.decide_target(hw(cpu="Intel Core i7-7700",
                                   gpus=["Intel(R) HD Graphics 630"]), CATALOG)
        self.assertEqual(kaby.entry["model"], "MacBookPro14,1")
        coffee = ec.decide_target(hw(cpu="Intel Core i7-8700",
                                     gpus=["Intel(R) UHD Graphics 630"]), CATALOG)
        self.assertEqual(coffee.entry["model"], "iMac19,1")
        self.assertEqual(coffee.entry["status"], "untested")

    def test_vrai_mac_smbios(self):
        proposal = ec.decide_target(hw(smbios_model="MacBookPro11,1",
                                       cpu="Intel Core i5-4258U"), CATALOG)
        self.assertEqual(proposal.kind, "exact")
        self.assertEqual(proposal.entry["model"], "MacBookPro11,1")
        self.assertIn("vrai Mac", proposal.justification)

    def test_mac_t2_bloque(self):
        proposal = ec.decide_target(hw(smbios_model="MacBookPro15,1"), CATALOG)
        self.assertTrue(proposal.blocked)
        self.assertIn("T2", proposal.warning)

    def test_hardware_bloque(self):
        for cpu, gpus, mot in [
            ("Intel Core i5-2500", ["Intel(R) HD Graphics 3000"], "non-Metal"),
            ("Intel Core i7-12700K", ["Intel(R) UHD Graphics 770"], "10e génération"),
            ("AMD Ryzen 5 5600", ["AMD Radeon RX 580"], "AMD"),
            ("Intel Core i7-6700K", ["NVIDIA GeForce GTX 1070"], "NVIDIA"),
        ]:
            proposal = ec.decide_target(hw(cpu=cpu, gpus=gpus), CATALOG)
            self.assertTrue(proposal.blocked, cpu)
            self.assertIsNone(proposal.entry, cpu)
            self.assertIn(mot, proposal.warning, cpu)

    def test_override_manuel(self):
        proposal = ec.decide_target(
            hw(cpu="Intel Core i7-4770K", gpus=["Intel(R) HD Graphics 4600"]),
            CATALOG, override="MacBookPro9,2")
        self.assertEqual(proposal.kind, "manuel")
        self.assertEqual(proposal.entry["model"], "MacBookPro9,2")
        self.assertIn("forcé manuellement", proposal.justification)

    def test_override_introuvable(self):
        proposal = ec.decide_target(hw(), CATALOG, override="MacBookPro99,1")
        self.assertIsNone(proposal.entry)
        self.assertIn("absent du catalogue", proposal.warning)

    def test_gpu_family(self):
        self.assertEqual(ec.gpu_family(["Intel(R) HD Graphics 4000"])[0],
                         "intel-ivb")
        self.assertEqual(ec.gpu_family(["Intel(R) UHD Graphics 630"])[0],
                         "intel-coffee")
        self.assertEqual(ec.gpu_family([]), (None, ""))


if __name__ == "__main__":
    unittest.main()


class TestStubsBuilder(unittest.TestCase):
    """Régression échec Windows : import objc dans build-efi.py."""

    def test_stubs_generes_et_importables(self):
        import importlib
        with tempfile.TemporaryDirectory() as tmp:
            stubs = ec.ensure_builder_stubs(Path(tmp), force_packaging=True)
            for name in ("objc.py", "CoreFoundation.py", "Foundation.py",
                         "py_sip_xnu.py", "PyObjCTools/__init__.py",
                         "PyObjCTools/Conversion.py",
                         "packaging/__init__.py", "packaging/version.py"):
                self.assertTrue((stubs / name).is_file(), name)
            sys.path.insert(0, str(stubs))
            saved = {m: sys.modules.pop(m, None) for m in
                     ("objc", "Foundation", "py_sip_xnu", "packaging",
                      "packaging.version")}
            try:
                objc = importlib.import_module("objc")
                self.assertIsNotNone(objc.quelque_chose().autre(1, x=2))
                foundation = importlib.import_module("Foundation")
                bundle = foundation.NSBundle.bundleWithIdentifier_("com.apple.framework.IOKit")
                self.assertIsNotNone(bundle)
                version = importlib.import_module("packaging.version")
                self.assertLess(version.Version("26.7.3"), version.Version("27.2.1"))
                self.assertEqual(version.parse("1.0.8"), version.Version("1.0.8"))
                self.assertGreater(version.Version("2.0"), version.Version("1.9.9"))
            finally:
                sys.path.remove(str(stubs))
                for name, module in saved.items():
                    if module is not None:
                        sys.modules[name] = module
                    else:
                        sys.modules.pop(name, None)

    def test_environnement_builder_pythonpath(self):
        stubs = Path(tempfile.gettempdir()) / "stubs-test"
        env = ec.builder_environment(stubs)
        self.assertEqual(env["PYTHONPATH"].split(os.pathsep)[0], str(stubs))


class TestOptionsEfi(unittest.TestCase):
    def _esp(self, tmp, boot_args="keepsyms=1"):
        import plistlib
        esp = Path(tmp)
        config = {
            "UEFI": {"Drivers": [{"Path": "OpenRuntime.efi", "Enabled": True},
                                  {"Path": "OpenCanopy.efi", "Enabled": True}]},
            "Misc": {"Boot": {"ShowPicker": False, "Timeout": 0},
                     "Debug": {"AppleDebug": False, "Target": 0},
                     "Security": {"SecureBootModel": "Default", "ScanPolicy": 0}},
            "NVRAM": {"Add": {"7C436110-AB2A-4BBB-A880-FE41995C9F82":
                              {"boot-args": boot_args,
                               "csr-active-config": b"\x00\x00\x00\x00"}}},
        }
        path = esp / "EFI" / "OC" / "config.plist"
        path.parent.mkdir(parents=True)
        path.write_bytes(plistlib.dumps(config))
        return esp, path

    def test_verbose_sans_doublon_et_hideverbose(self):
        import plistlib
        with tempfile.TemporaryDirectory() as tmp:
            esp, path = self._esp(tmp, boot_args="-v keepsyms=1")
            ec.apply_efi_options(esp, ec.EfiOptions(verbose=True))
            config = plistlib.loads(path.read_bytes())
            args = config["NVRAM"]["Add"]["7C436110-AB2A-4BBB-A880-FE41995C9F82"]["boot-args"]
            self.assertEqual(args.split().count("-v"), 1)
            for driver in config["UEFI"]["Drivers"]:
                self.assertIs(driver["HideVerbose"], False)
            ec.apply_efi_options(esp, ec.EfiOptions(verbose=False,
                                                    hide_verbose=True))
            config = plistlib.loads(path.read_bytes())
            args = config["NVRAM"]["Add"]["7C436110-AB2A-4BBB-A880-FE41995C9F82"]["boot-args"]
            self.assertNotIn("-v", args.split())
            for driver in config["UEFI"]["Drivers"]:
                self.assertIs(driver["HideVerbose"], True)

    def test_picker_debug_sip_scan(self):
        import plistlib
        with tempfile.TemporaryDirectory() as tmp:
            esp, path = self._esp(tmp)
            ec.apply_efi_options(esp, ec.EfiOptions(
                debug=True, show_picker=True, picker_timeout=7,
                sip="disabled", secure_boot_model="Disabled",
                scan_policy="external"))
            config = plistlib.loads(path.read_bytes())
            self.assertTrue(config["Misc"]["Boot"]["ShowPicker"])
            self.assertEqual(config["Misc"]["Boot"]["Timeout"], 7)
            self.assertTrue(config["Misc"]["Debug"]["AppleDebug"])
            self.assertEqual(config["Misc"]["Security"]["SecureBootModel"],
                             "Disabled")
            self.assertEqual(config["Misc"]["Security"]["ScanPolicy"],
                             ec.SCAN_POLICIES["external"])
            nvram = config["NVRAM"]["Add"]["7C436110-AB2A-4BBB-A880-FE41995C9F82"]
            self.assertIn("debug=0x100", nvram["boot-args"].split())
            self.assertEqual(nvram["csr-active-config"],
                             (0xFFF).to_bytes(4, "little"))

    def test_defauts_ne_touchent_pas_au_builder(self):
        import plistlib
        with tempfile.TemporaryDirectory() as tmp:
            esp, path = self._esp(tmp)
            ec.apply_efi_options(esp)
            config = plistlib.loads(path.read_bytes())
            self.assertFalse(config["Misc"]["Boot"]["ShowPicker"])
            self.assertEqual(config["Misc"]["Security"]["SecureBootModel"],
                             "Default")

    def test_strip_binaires_apple(self):
        with tempfile.TemporaryDirectory() as tmp:
            esp = Path(tmp)
            (esp / "EFI" / "APPLE" / "EXTENSIONS").mkdir(parents=True)
            (esp / "EFI" / "APPLE" / "EXTENSIONS" / "Firmware.scap").write_bytes(b"x")
            (esp / "EFI" / "APPLE" / "FIRMWARE").mkdir(parents=True)
            (esp / "EFI" / "APPLE" / "FIRMWARE" / "boot.efi").write_bytes(b"x")
            (esp / "System" / "Library" / "CoreServices").mkdir(parents=True)
            (esp / "System" / "Library" / "CoreServices" / "boot.efi").write_bytes(b"x")
            (esp / "EFI" / "BOOT").mkdir(parents=True)
            (esp / "EFI" / "BOOT" / "BOOTx64.efi").write_bytes(b"x")
            removed = ec.strip_apple_binaries(esp)
            self.assertEqual(len(removed), 2)
            self.assertFalse((esp / "EFI" / "APPLE").exists())
            self.assertFalse((esp / "System").exists())
            self.assertTrue((esp / "EFI" / "BOOT" / "BOOTx64.efi").is_file())
            ec.check_no_apple_boot_efi(esp)

    def test_cli_options(self):
        args = ec.build_parser().parse_args(
            ["--verbose", "--debug", "--show-picker", "--picker-timeout", "9",
             "--sip", "partial", "--secure-boot-model", "Disabled",
             "--scan-policy", "internal", "--hide-verbose"])
        options = ec.options_from_args(args)
        self.assertTrue(options.verbose)
        self.assertTrue(options.debug)
        self.assertTrue(options.show_picker)
        self.assertEqual(options.picker_timeout, 9)
        self.assertEqual(options.sip, "partial")
        self.assertEqual(options.secure_boot_model, "Disabled")
        self.assertEqual(options.scan_policy, "internal")
        self.assertTrue(options.hide_verbose)
        defaults = ec.options_from_args(ec.build_parser().parse_args([]))
        self.assertIsNone(defaults.verbose)
        self.assertIsNone(defaults.show_picker)
        self.assertEqual(defaults.sip, "unchanged")
        no_picker = ec.options_from_args(
            ec.build_parser().parse_args(["--no-picker", "--no-verbose"]))
        self.assertFalse(no_picker.show_picker)
        self.assertFalse(no_picker.verbose)
        with self.assertRaises(ValueError):
            ec.EfiOptions(picker_timeout=9999).validate()


class TestMacosKextsInjecteur(unittest.TestCase):
    def test_catalogue_versions(self):
        ids = [e["id"] for e in ec.MACOS_VERSIONS]
        self.assertEqual(ids, ["13.7", "14.8", "15.7", "26.7", "27.2.1"])
        self.assertFalse(ec.find_macos("27.2.1")["basesystem"])
        self.assertEqual(ec.find_macos("tahoe")["id"], "26.7")
        self.assertIsNone(ec.find_macos("10.15"))

    def test_requete_macrecovery_dry_run(self):
        entry = ec.find_macos("15.7")
        req = ec.macrecovery_request(entry)
        self.assertEqual(req["body"]["bid"], "Mac-7BA5B2D9E42DDD94")
        self.assertEqual(req["body"]["os"], "latest")
        self.assertIn("osrecovery.apple.com", req["url"])
        result = ec.download_basesystem(entry, Path("/tmp/bs-test"),
                                        log=lambda m: None, dry_run=True)
        self.assertTrue(result["dry_run"])
        with self.assertRaises(ValueError):
            ec.macrecovery_request(ec.find_macos("27.2.1"))

    def test_parse_reponse_macrecovery(self):
        info = ec.parse_macrecovery_response(
            "AP: 041-00000\nAU: http://oscdn.apple.com/x/BaseSystem.dmg\n"
            "AH: " + "A" * 64 + "\nCU: http://oscdn.apple.com/x/BaseSystem.chunklist\n")
        self.assertTrue(info["dmg_url"].endswith("BaseSystem.dmg"))
        self.assertEqual(info["dmg_sha256"], "a" * 64)

    def test_selection_kexts_par_version(self):
        sonoma = [k["name"] for k in ec.kexts_for_macos(
            ec.find_macos("14.8"), wifi=True)]
        self.assertIn("AirportItlwm", sonoma)
        self.assertIn("AppleALC", sonoma)
        tahoe = [k["name"] for k in ec.kexts_for_macos(
            ec.find_macos("26.7"), wifi=True)]
        self.assertIn("itlwm", tahoe)
        self.assertNotIn("AirportItlwm", tahoe)
        self.assertNotIn("AppleALC", tahoe)  # AppleHDA retiré
        self.assertEqual(tahoe[0], "Lilu")
        sans_wifi = [k["name"] for k in ec.kexts_for_macos(ec.find_macos("15.7"))]
        self.assertNotIn("itlwm", sans_wifi)

    def test_injecteur_celeron_1000m(self):
        import plistlib
        with tempfile.TemporaryDirectory() as tmp:
            bundle = ec.make_gpu_injector(Path(tmp), log=lambda m: None)
            plist = bundle / "Contents" / "Info.plist"
            info = plistlib.loads(plist.read_bytes())
            self.assertEqual(info["CFBundleIdentifier"],
                             "com.pamplemouche.PTechIntelHDInjector")
            self.assertNotIn("CFBundleExecutable", info)  # codeless
            perso = info["IOKitPersonalities"]["PTechIntelHD"]
            self.assertEqual(perso["IOPCIPrimaryMatch"], "0x01568086")
            self.assertEqual(int.from_bytes(perso["device-id"], "little"),
                             0x0166)
            self.assertEqual(
                int.from_bytes(perso["AAPL,ig-platform-id"], "little"),
                0x01660003)

    def test_celeron_1000m_mapping(self):
        catalog = ec.load_catalog()
        hw = ec.Hardware(available=True, smbios_model="Aspire E1-571",
                         cpu="Intel(R) Celeron(R) CPU 1000M @ 1.80GHz",
                         gpus=["Intel(R) HD Graphics"])
        proposal = ec.decide_target(hw, catalog)
        self.assertFalse(proposal.blocked)
        self.assertEqual(proposal.entry["model"], "MacBookPro9,2")
        self.assertIn("injecteur", proposal.warning)
        self.assertIn("Metal", proposal.warning)

    def test_config_kernel_add(self):
        import plistlib
        with tempfile.TemporaryDirectory() as tmp:
            esp = Path(tmp)
            oc = esp / "EFI" / "OC"
            (oc / "Kexts" / "Lilu.kext" / "Contents" / "MacOS").mkdir(parents=True)
            (oc / "Kexts" / "Lilu.kext" / "Contents" / "MacOS" / "Lilu").write_bytes(b"x")
            (oc / "config.plist").write_bytes(plistlib.dumps(
                {"Kernel": {"Add": [{"BundlePath": "WhateverGreen.kext"}]}}))
            ec.add_kext_to_config(esp, "Lilu.kext", "8.0.0", "")
            config = plistlib.loads((oc / "config.plist").read_bytes())
            adds = config["Kernel"]["Add"]
            self.assertEqual(adds[0]["BundlePath"], "Lilu.kext")
            self.assertEqual(adds[0]["ExecutablePath"], "Contents/MacOS/Lilu")
            self.assertEqual(adds[0]["MinKernel"], "8.0.0")
            # ré-ajout = remplacement, pas doublon
            ec.add_kext_to_config(esp, "Lilu.kext", "8.0.0", "")
            config = plistlib.loads((oc / "config.plist").read_bytes())
            self.assertEqual(len(config["Kernel"]["Add"]), 2)

    def test_cli_macos(self):
        args = ec.build_parser().parse_args(
            ["--macos", "15.7", "--kexts", "--wifi", "--injector", "gpu",
             "--download-basesystem"])
        self.assertEqual(args.macos, "15.7")
        self.assertTrue(args.kexts and args.wifi and args.download_basesystem)
        self.assertEqual(args.injector, "gpu")


class TestKextsAutomatiques(unittest.TestCase):
    def _names(self, hw, macos="15.7", **kw):
        return [d.name for d in ec.decide_kexts(hw, ec.find_macos(macos), **kw)]

    def test_mapping_hardware_complet(self):
        h = hw(cpu="Intel(R) Core(TM) i5-4300U", gpus=["Intel(R) HD Graphics 4400"],
               audio_devices=["Realtek High Definition Audio"],
               network_devices=["Intel(R) Ethernet Connection I218-LM",
                                "Intel(R) Dual Band Wireless-AC 7260"])
        decisions = ec.decide_kexts(h, ec.find_macos("14.8"))
        names = [d.name for d in decisions]
        self.assertEqual(names[:3], ["Lilu", "VirtualSMC", "WhateverGreen"])
        for expected in ("AppleALC", "IntelMausi", "AirportItlwm"):
            self.assertIn(expected, names)
        reasons = {d.name: d.reason for d in decisions}
        self.assertIn("Wi-Fi Intel détecté", reasons["AirportItlwm"])
        self.assertIn("Ethernet Intel détecté", reasons["IntelMausi"])
        self.assertIn("audio détecté", reasons["AppleALC"])
        # Sequoia : itlwm au lieu d'AirportItlwm
        self.assertIn("itlwm", self._names(h, "15.7"))
        # Tahoe : AppleALC exclu (AppleHDA retiré), itlwm présent
        tahoe = self._names(h, "26.7")
        self.assertNotIn("AppleALC", tahoe)
        self.assertIn("itlwm", tahoe)

    def test_non_intel_et_aucun_audio(self):
        h = hw(audio_devices=[],
               network_devices=["Realtek PCIe GbE Family Controller",
                                "Broadcom 802.11ac Network Adapter"])
        names = self._names(h)
        self.assertEqual(names, ["Lilu", "VirtualSMC", "WhateverGreen"])

    def test_inconnu_prudent_sans_wifi_devine(self):
        names = self._names(hw())  # audio/réseau inconnus (None)
        self.assertIn("AppleALC", names)
        self.assertIn("IntelMausi", names)
        self.assertNotIn("itlwm", names)
        self.assertNotIn("AirportItlwm", names)

    def test_injecteur_automatique_celeron(self):
        h = hw(cpu="Intel(R) Celeron(R) CPU 1000M @ 1.80GHz",
               gpus=["Intel(R) HD Graphics"], audio_devices=[],
               network_devices=[])
        decisions = ec.decide_kexts(h, ec.find_macos("15.7"))
        injector = [d for d in decisions if d.injector]
        self.assertEqual(len(injector), 1)
        self.assertEqual(injector[0].name, "PTechIntelHDInjector")
        self.assertIn("automatique", injector[0].reason)

    def test_disabled_override_avance(self):
        h = hw(audio_devices=["Realtek High Definition Audio"],
               network_devices=["Intel(R) Ethernet Connection I219-V"])
        names = self._names(h, disabled=["AppleALC", "intelmausi"])
        self.assertNotIn("AppleALC", names)
        self.assertNotIn("IntelMausi", names)
        self.assertIn("Lilu", names)

    def test_golden_gate_aucun_acidanthera(self):
        self.assertEqual(self._names(hw(), "27.2.1"), [])

    def test_parse_wmi_audio_reseau(self):
        parsed = ec.parse_wmi_json(json.dumps({
            "smbios_name": "Aspire E1-571", "cpu": "Celeron 1000M",
            "gpus": ["Intel(R) HD Graphics"],
            "audio_devices": "Realtek High Definition Audio",
            "network_devices": ["Intel(R) Centrino(R) Wireless-N 2230",
                                "Broadcom NetLink (TM) Gigabit Ethernet"],
            "ram_bytes": 4294967296}))
        self.assertEqual(parsed.audio_devices,
                         ["Realtek High Definition Audio"])
        self.assertEqual(len(parsed.network_devices), 2)
        names = self._names(parsed, "14.8")
        self.assertIn("AirportItlwm", names)      # Wi-Fi Intel détecté
        self.assertNotIn("IntelMausi", names)     # Ethernet Broadcom
        self.assertIn("PTechIntelHDInjector", names)

    def test_cli_kexts_defaut_et_no_kexts(self):
        self.assertTrue(ec.build_parser().parse_args([]).kexts)
        self.assertTrue(ec.build_parser().parse_args(["--kexts"]).kexts)
        self.assertFalse(ec.build_parser().parse_args(["--no-kexts"]).kexts)
        args = ec.build_parser().parse_args(
            ["--disable-kext", "AppleALC", "--disable-kext", "itlwm"])
        self.assertEqual(args.disable_kext, ["AppleALC", "itlwm"])
