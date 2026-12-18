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

    def test_detection_hors_windows_linux(self):
        # Windows (WMI) et Linux (/proc + sysfs) détectent ; macOS non.
        import unittest.mock as mock
        with mock.patch.object(ec.platform, "system", return_value="Darwin"):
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
        # Board-ids et os selon recovery_urls.txt OpenCorePkg 1.0.8.
        expected = {
            "13.7": ("Mac-B4831CEBD52A0C4C", "default"),
            "14.8": ("Mac-827FAC58A8FDFA22", "default"),
            "15.7": ("Mac-7BA5B2D9E42DDD94", "default"),
            "26.7": ("Mac-CFF7D910A743CAAF", "latest"),
        }
        for version, (bid, os_type) in expected.items():
            req = ec.macrecovery_request(ec.find_macos(version))
            self.assertEqual(req["body"]["bid"], bid, version)
            self.assertEqual(req["body"]["os"], os_type, version)
            self.assertEqual(len(req["body"]["cid"]), 16)
            self.assertEqual(len(req["body"]["k"]), 64)
            self.assertEqual(len(req["body"]["fg"]), 64)
            self.assertEqual(req["headers"]["Content-Type"], "text/plain")
        entry = ec.find_macos("15.7")
        req = ec.macrecovery_request(entry)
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
        self.assertNotIn("AppleALC", names)
        self.assertNotIn("IntelMausi", names)
        self.assertIn("RealtekRTL8111", names)
        self.assertIn("AirportBrcmFixup", names)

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
        injector = [d for d in decisions if d.injector == "celeron-1000m"]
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


class TestKextsConfigAmdIntel(unittest.TestCase):
    def _decisions(self, h, macos="15.7"):
        return ec.decide_kexts(h, ec.find_macos(macos))

    def _names(self, h, macos="15.7"):
        return [d.name for d in self._decisions(h, macos)]

    def test_amd_ryzen_realtek_pas_intel(self):
        h = hw(cpu="AMD Ryzen 5 5600", cpu_cores=6,
               gpus=["AMD Radeon RX 580"],
               audio_devices=["Realtek High Definition Audio"],
               network_devices=["Realtek PCIe GbE Family Controller"])
        names = self._names(h)
        for expected in ("Lilu", "VirtualSMC", "AMDRyzenCPUPowerManagement",
                         "SMCAMDProcessor", "AppleMCEReporterDisabler",
                         "RestrictEvents", "WhateverGreen", "RealtekRTL8111"):
            self.assertIn(expected, names)
        self.assertNotIn("IntelMausi", names)
        self.assertNotIn("itlwm", names)
        self.assertNotIn("AirportItlwm", names)
        warnings = [d for d in self._decisions(h) if d.warning]
        self.assertTrue(any("AMD Vanilla" in d.name for d in warnings))
        # ordre : AMDRyzenCPUPowerManagement avant SMCAMDProcessor
        self.assertLess(names.index("AMDRyzenCPUPowerManagement"),
                        names.index("SMCAMDProcessor"))

    def test_amd_wifi_intel_detecte(self):
        h = hw(cpu="AMD Ryzen 7 5800X", cpu_cores=8,
               gpus=["AMD Radeon RX 6600"], audio_devices=[],
               network_devices=["Intel(R) Wi-Fi 6 AX200",
                                "Realtek Gaming 2.5GbE Family Controller"])
        names = self._names(h)
        self.assertIn("itlwm", names)               # carte Intel reelle
        self.assertIn("LucyRTL8125Ethernet", names)
        self.assertNotIn("IntelMausi", names)       # pas d'Ethernet Intel
        profile = ec.decide_config(h, ec.find_macos("15.7"))
        self.assertIn("agdpmod=pikera", profile.boot_args)

    def test_nvidia_pascal_rtx_avertissement(self):
        for gpu in ("NVIDIA GeForce GTX 1070", "NVIDIA GeForce RTX 4070"):
            h = hw(cpu="Intel Core i7-6700K", gpus=[gpu],
                   audio_devices=[], network_devices=[])
            decisions = self._decisions(h)
            names = [d.name for d in decisions]
            self.assertNotIn("WhateverGreen", names, gpu)
            self.assertTrue(any(d.warning and "NVIDIA" in d.name
                                for d in decisions), gpu)
        kepler = hw(cpu="Intel Core i7-4770K",
                    gpus=["NVIDIA GeForce GTX 780"],
                    audio_devices=[], network_devices=[])
        decisions = self._decisions(kepler, "14.8")
        self.assertIn("WhateverGreen", [d.name for d in decisions])
        self.assertTrue(any(d.warning and "Kepler" in d.name
                            for d in decisions))

    def test_config_intel_vs_amd_differente(self):
        intel = hw(cpu="Intel(R) Core(TM) i5-4300U",
                   gpus=["Intel(R) HD Graphics 4400"],
                   audio_devices=["Realtek High Definition Audio"],
                   network_devices=[])
        amd = hw(cpu="AMD Ryzen 5 5600", cpu_cores=6,
                 gpus=["AMD Radeon RX 580"], audio_devices=[],
                 network_devices=[])
        pi = ec.decide_config(intel, ec.find_macos("15.7"))
        pa = ec.decide_config(amd, ec.find_macos("15.7"))
        self.assertEqual(pi.smbios, "MacBookPro11,1")
        self.assertEqual(pa.smbios, "MacPro7,1")
        self.assertIn("igfxonln=1", pi.boot_args)
        self.assertIn("alcid=1", pi.boot_args)
        self.assertTrue(pa.amd_kernel_patches)
        self.assertFalse(pi.amd_kernel_patches)
        self.assertTrue(pa.kernel_quirks["ProvideCurrentCpuInfo"])
        self.assertFalse(pi.kernel_quirks["ProvideCurrentCpuInfo"])
        self.assertTrue(pa.kernel_quirks["CustomSMBIOSGuid"])
        self.assertIn("SSDT-CPUR.aml", pa.ssdt)
        self.assertIn("SSDT-PNLF.aml", pi.ssdt)
        self.assertNotEqual(pi.to_dict(), pa.to_dict())

    def test_apply_config_amd_patches_et_ssdt(self):
        import plistlib
        with tempfile.TemporaryDirectory() as tmp:
            esp = Path(tmp) / "esp"
            oc = esp / "EFI" / "OC"
            oc.mkdir(parents=True)
            with (oc / "config.plist").open("wb") as fh:
                plistlib.dump({"PlatformInfo": {"Generic": {}},
                               "Kernel": {"Quirks": {}, "Patch": []},
                               "NVRAM": {"Add": {}}}, fh)
            amd_patches = {"Kernel": {"Patch": [
                {"Comment": "algrey | Force cpuid_cores_per_package to "
                            "constant (user-specified) | 13.3+",
                 "Find": bytes.fromhex("c1e81a0000"),
                 "Replace": bytes.fromhex("ba00000000"),
                 "Enabled": True, "Count": 1, "Arch": "x86_64",
                 "MinKernel": "22.4.0", "MaxKernel": "25.99.99"},
                {"Comment": "algrey | autre patch", "Find": b"\x00",
                 "Replace": b"\x90", "Enabled": True, "Count": 1,
                 "Arch": "x86_64", "MinKernel": "17.0.0",
                 "MaxKernel": "25.99.99"}]}}
            def fetcher(url):
                if url.endswith("patches.plist"):
                    return plistlib.dumps(amd_patches)
                return b"SSDT" + b"\x00" * 32
            h = hw(cpu="AMD Ryzen 5 5600", cpu_cores=6,
                   gpus=["AMD Radeon RX 580"], audio_devices=[],
                   network_devices=[])
            profile = ec.decide_config(h, ec.find_macos("15.7"))
            result = ec.apply_config_profile(
                esp, profile, h, log=lambda *a: None, fetcher=fetcher)
            self.assertEqual(result["amd_patches"], 2)
            self.assertIn("SSDT-CPUR.aml", result["ssdt"])
            with (oc / "config.plist").open("rb") as fh:
                cfg = plistlib.load(fh)
            self.assertEqual(cfg["PlatformInfo"]["Generic"]
                             ["SystemProductName"], "MacPro7,1")
            self.assertEqual(cfg["PlatformInfo"]["UpdateSMBIOSMode"],
                             "Custom")
            core_patch = cfg["Kernel"]["Patch"][0]
            self.assertEqual(core_patch["Replace"][1], 6)  # coeurs injectes
            self.assertTrue(cfg["Kernel"]["Quirks"]["ProvideCurrentCpuInfo"])
            self.assertTrue((oc / "ACPI" / "SSDT-CPUR.aml").is_file())

    def test_mce_disabler_codeless(self):
        with tempfile.TemporaryDirectory() as tmp:
            bundle = ec.make_mce_disabler(Path(tmp), log=lambda *a: None)
            self.assertTrue((bundle / "Contents" / "Info.plist").is_file())
            self.assertFalse((bundle / "Contents" / "MacOS").exists())



class TestSelectionAssetKext(unittest.TestCase):
    """Motif exact par kext/macOS : jamais le zip source (bug itlwm)."""

    def _opener(self, names):
        payload = json.dumps({"assets": [
            {"name": n, "browser_download_url": f"https://x/{n}"}
            for n in names]}).encode()
        class Resp:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self): return payload
        return lambda request: Resp()

    def _kext(self, name):
        return next(k for k in ec.KEXT_CATALOG if k["name"] == name)

    ITLWM_ASSETS = [
        "itlwm-v2.3.0.zip",
        "AirportItlwm_v2.3.0_stable_Ventura.kext.zip",
        "AirportItlwm_v2.3.0_stable_Sonoma14.0.kext.zip",
        "AirportItlwm_v2.3.0_stable_Sonoma14.4.kext.zip",
        "itlwm_v2.3.0_stable.kext.zip",
    ]

    def test_itlwm_asset_stable_pas_source(self):
        url = ec.resolve_kext_asset(
            self._kext("itlwm"), macos=ec.find_macos("15.7"),
            opener=self._opener(self.ITLWM_ASSETS))
        self.assertTrue(url.endswith("itlwm_v2.3.0_stable.kext.zip"))

    def test_airportitlwm_selon_macos(self):
        for version, suffix in (("13.7", "Ventura"), ("14.8", "Sonoma14.4")):
            url = ec.resolve_kext_asset(
                self._kext("AirportItlwm"), macos=ec.find_macos(version),
                opener=self._opener(self.ITLWM_ASSETS))
            self.assertIn(suffix, url)

    def test_acidanthera_release_pas_debug(self):
        url = ec.resolve_kext_asset(
            self._kext("Lilu"), opener=self._opener(
                ["Lilu-1.7.2-DEBUG.zip", "Lilu-1.7.2-RELEASE.zip"]))
        self.assertTrue(url.endswith("Lilu-1.7.2-RELEASE.zip"))

    def test_smcamdprocessor_release(self):
        url = ec.resolve_kext_asset(
            self._kext("SMCAMDProcessor"), opener=self._opener(
                ["SMCAMDProcessor-0.7.2f1-DEBUG.zip",
                 "SMCAMDProcessor-0.7.2f1-RELEASE.zip"]))
        self.assertIn("RELEASE", url)

    def test_intel_bluetooth_asset_exact_partage(self):
        assets = ["IntelBluetooth-v2.4.0.zip",
                  "IntelBluetoothFirmware-v2.4.0.zip"]
        for name in ("IntelBluetoothFirmware", "IntelBTPatcher"):
            kext = self._kext(name)
            self.assertEqual(kext["version"], "v2.4.0")
            url = ec.resolve_kext_asset(kext, opener=self._opener(assets))
            self.assertTrue(url.endswith("IntelBluetooth-v2.4.0.zip"))

    def test_bluetoolfixup_asset_brcmpatchram_exact(self):
        kext = self._kext("BlueToolFixup")
        self.assertEqual(kext["version"], "2.7.2")
        url = ec.resolve_kext_asset(kext, opener=self._opener(
            ["BrcmPatchRAM-2.7.2-DEBUG.zip",
             "BrcmPatchRAM-2.7.2-RELEASE.zip"]))
        self.assertTrue(url.endswith("BrcmPatchRAM-2.7.2-RELEASE.zip"))

    def test_404_erreur_explicite_avec_url(self):
        import urllib.error
        def opener(request):
            raise urllib.error.HTTPError(
                request.full_url, 404, "Not Found", None, None)
        with self.assertRaises(RuntimeError) as ctx:
            ec.resolve_kext_asset(self._kext("IntelBluetoothFirmware"),
                                  opener=opener)
        message = str(ctx.exception)
        self.assertIn("404", message)
        self.assertIn("IntelBluetoothFirmware", message)
        self.assertIn("api.github.com/repos/OpenIntelWireless/"
                      "IntelBluetoothFirmware/releases/tags/v2.4.0", message)

    def test_aucun_motif_erreur_explicite(self):
        with self.assertRaises(RuntimeError):
            ec.resolve_kext_asset(
                self._kext("itlwm"), macos=ec.find_macos("15.7"),
                opener=self._opener(["itlwm-v2.3.0.zip"]))


class TestDriversAcpiAutomatiques(unittest.TestCase):
    """Drivers UEFI + SSDT décidés comme les kexts, selon hardware."""

    def _intel_laptop(self):
        return hw(cpu="Intel(R) Core(TM) i5-4300U",
                  gpus=["Intel(R) HD Graphics 4400"],
                  audio_devices=["Realtek High Definition Audio"],
                  network_devices=["Intel(R) Dual Band Wireless-AC 7260"],
                  chassis_types=[10],
                  input_devices=["Clavier PS/2 standard",
                                 "Souris PS/2 Synaptics"])

    def _amd_desktop(self):
        return hw(cpu="AMD Ryzen 5 5600", cpu_cores=6,
                  gpus=["AMD Radeon RX 580"], audio_devices=[],
                  network_devices=["Realtek Gaming GbE Family Controller"],
                  chassis_types=[3], input_devices=["Clavier USB HID"])

    def test_drivers_intel_portable(self):
        d = ec.decide_drivers(self._intel_laptop(), ec.find_macos("15.7"),
                              ec.EfiOptions(show_picker=True))
        names = [x.name for x in d]
        for expected in ("OpenRuntime.efi", "HfsPlus.efi", "OpenCanopy.efi",
                         "ResetNvramEntry.efi", "ToggleSipEntry.efi",
                         "AudioDxe.efi", "Ps2KeyboardDxe.efi",
                         "Ps2MouseDxe.efi", "UsbMouseDxe.efi"):
            self.assertIn(expected, names)
        self.assertNotIn("CrScreenshotDxe.efi", names)
        self.assertTrue(d[0].load_early)
        hfs = next(x for x in d if x.name == "HfsPlus.efi")
        self.assertEqual(hfs.source, "ocbinarydata")
        self.assertTrue(all(x.reason for x in d))

    def test_drivers_amd_desktop_sans_picker_ni_audio(self):
        d = ec.decide_drivers(self._amd_desktop(), ec.find_macos("15.7"),
                              ec.EfiOptions(show_picker=False, debug=True))
        names = [x.name for x in d]
        self.assertIn("OpenRuntime.efi", names)
        self.assertIn("CrScreenshotDxe.efi", names)      # debug
        self.assertNotIn("OpenCanopy.efi", names)        # picker masqué
        self.assertNotIn("AudioDxe.efi", names)          # pas d'audio
        self.assertNotIn("Ps2KeyboardDxe.efi", names)    # USB seulement
        self.assertNotIn("UsbMouseDxe.efi", names)       # desktop

    def test_hfs_legacy_celeron_et_openhfs_golden(self):
        celeron = hw(cpu="Intel(R) Celeron(R) CPU 1000M",
                     gpus=["Intel(R) HD Graphics"], chassis_types=[10])
        names = [x.name for x in ec.decide_drivers(
            celeron, ec.find_macos("13.7"))]
        self.assertIn("HfsPlusLegacy.efi", names)
        self.assertNotIn("HfsPlus.efi", names)
        golden = [x.name for x in ec.decide_drivers(
            self._intel_laptop(), ec.find_macos("27.2.1"))]
        self.assertIn("OpenHfsPlus.efi", golden)
        self.assertNotIn("HfsPlus.efi", golden)

    def test_acpi_intel_portable_vs_amd_desktop(self):
        intel = ec.decide_acpi(self._intel_laptop(), ec.find_macos("15.7"))
        inames = [x.name for x in intel if not x.warning]
        for expected in ("SSDT-EC-USBX-LAPTOP.aml", "SSDT-PNLF.aml",
                         "SSDT-PLUG-DRTNIA.aml"):
            self.assertIn(expected, inames)
        self.assertNotIn("SSDT-CPUR.aml", inames)
        amd = ec.decide_acpi(self._amd_desktop(), ec.find_macos("15.7"))
        anames = [x.name for x in amd if not x.warning]
        self.assertIn("SSDT-EC-USBX-DESKTOP.aml", anames)
        self.assertIn("SSDT-CPUR.aml", anames)
        self.assertNotIn("SSDT-PNLF.aml", anames)
        self.assertNotIn("SSDT-PLUG-DRTNIA.aml", anames)
        # HPET/RTC : avertissement, jamais inventé
        self.assertTrue(any(x.warning and "HPET" in x.name for x in amd))
        # decide_config partage la même source SSDT
        profile = ec.decide_config(self._amd_desktop(),
                                   ec.find_macos("15.7"))
        self.assertEqual(profile.ssdt, anames)

    def test_acpi_generations_intel(self):
        coffee = hw(cpu="Intel(R) Core(TM) i7-8700K",
                    gpus=["Intel(R) UHD Graphics 630"], chassis_types=[3])
        names = [x.name for x in ec.decide_acpi(
            coffee, ec.find_macos("15.7")) if not x.warning]
        self.assertIn("SSDT-AWAC.aml", names)
        self.assertIn("SSDT-PMC.aml", names)
        ivy = hw(cpu="Intel(R) Core(TM) i5-3210M",
                 gpus=["Intel(R) HD Graphics 4000"], chassis_types=[9])
        names = [x.name for x in ec.decide_acpi(
            ivy, ec.find_macos("13.7")) if not x.warning]
        self.assertIn("SSDT-IMEI.aml", names)

    def test_desactivation_drivers_et_ssdt(self):
        d = ec.decide_drivers(self._intel_laptop(), ec.find_macos("15.7"),
                              ec.EfiOptions(show_picker=True),
                              disabled=["OpenCanopy", "AudioDxe.efi"])
        names = [x.name for x in d]
        self.assertNotIn("OpenCanopy.efi", names)
        self.assertNotIn("AudioDxe.efi", names)
        a = ec.decide_acpi(self._intel_laptop(), ec.find_macos("15.7"),
                           disabled=["SSDT-PNLF"])
        self.assertNotIn("SSDT-PNLF.aml", [x.name for x in a])
        args = ec.build_parser().parse_args(
            ["--no-drivers", "--disable-driver", "OpenCanopy",
             "--no-acpi", "--disable-ssdt", "SSDT-PNLF"])
        self.assertFalse(args.drivers)
        self.assertFalse(args.acpi)
        self.assertEqual(args.disable_driver, ["OpenCanopy"])
        self.assertEqual(args.disable_ssdt, ["SSDT-PNLF"])

    def test_install_drivers_fusion_config(self):
        import plistlib
        import zipfile as zf
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            esp = tmp / "esp"
            oc = esp / "EFI" / "OC"
            (oc / "Drivers").mkdir(parents=True)
            (oc / "Drivers" / "OpenCanopy.efi").write_bytes(b"MZold")
            with (oc / "config.plist").open("wb") as fh:
                plistlib.dump({"UEFI": {"Drivers": [
                    {"Path": "OpenCanopy.efi", "Enabled": True},
                    {"Path": "HaoDriver.efi", "Enabled": True}]}}, fh)
            oc_zip = tmp / "OpenCore.zip"
            with zf.ZipFile(oc_zip, "w") as archive:
                for name in ("OpenRuntime.efi", "ResetNvramEntry.efi"):
                    archive.writestr(f"X64/EFI/OC/Drivers/{name}", b"MZ" + name.encode())
            decisions = [
                ec.DriverDecision("OpenRuntime.efi", "toujours",
                                  load_early=True),
                ec.DriverDecision("HfsPlus.efi", "hfs",
                                  source="ocbinarydata"),
                ec.DriverDecision("ResetNvramEntry.efi", "picker"),
            ]
            installed = ec.install_drivers(
                esp, decisions, oc_zip, log=lambda *a: None,
                fetcher=lambda url: b"MZhfsplus",
                disabled=["OpenCanopy"])
            self.assertEqual(len(installed), 3)
            self.assertTrue((oc / "Drivers" / "HfsPlus.efi").is_file())
            self.assertFalse((oc / "Drivers" / "OpenCanopy.efi").exists())
            with (oc / "config.plist").open("rb") as fh:
                cfg = plistlib.load(fh)
            entries = cfg["UEFI"]["Drivers"]
            paths = [e["Path"] for e in entries]
            self.assertEqual(paths[0], "OpenRuntime.efi")
            self.assertIn("HaoDriver.efi", paths)      # existant conservé
            self.assertNotIn("OpenCanopy.efi", paths)  # désactivé retiré
            runtime = entries[0]
            self.assertTrue(runtime["LoadEarly"])
            self.assertIn("HideVerbose", runtime)

    def test_wmi_chassis_et_entrees(self):
        parsed = ec.parse_wmi_json(json.dumps({
            "cpu": "Intel(R) Core(TM) i5-4300U", "gpus": [],
            "chassis_types": [10],
            "input_devices": ["Clavier PS/2 standard"]}))
        self.assertEqual(parsed.chassis_types, [10])
        self.assertTrue(ec._is_laptop(parsed))
        self.assertIsNotNone(ec._ps2_input(parsed))


class TestCompletHackintosh(unittest.TestCase):
    def test_smbios_genere(self):
        import random
        a = ec.generate_smbios("MacBookPro9,2", rng=random.Random(1))
        b = ec.generate_smbios("MacBookPro9,2", rng=random.Random(2))
        self.assertEqual(len(a["serial"]), 12)
        self.assertTrue(a["serial"].endswith("DTY3"))
        self.assertEqual(len(a["mlb"]), 17)
        self.assertNotEqual(a["serial"], b["serial"])
        self.assertEqual(len(bytes.fromhex(a["rom"])), 6)
        self.assertIn("checkcoverage", a["warning"])

    def test_kexts_complement_intel_portable(self):
        h = hw(cpu="Intel(R) Core(TM) i5-8250U",
               gpus=["Intel(R) UHD Graphics 620"],
               audio_devices=["Realtek Audio"],
               network_devices=["Intel(R) Wireless-AC 8265"],
               chassis_types=[10])
        names = [d.name for d in ec.decide_kexts(h, ec.find_macos("15.7"))]
        for expected in ("NVMeFix", "CPUFriend", "CPUFriendDataProvider",
                         "SMCProcessor", "BrightnessKeys",
                         "IntelBluetoothFirmware", "IntelBTPatcher",
                         "BlueToolFixup", "USBToolBox", "UTBDefault"):
            self.assertIn(expected, names)
        self.assertNotIn("SMCSuperIO", names)  # portable

    def test_kexts_complement_amd_desktop(self):
        h = hw(cpu="AMD Ryzen 5 5600", gpus=["AMD Radeon RX 6600"],
               audio_devices=[], network_devices=[], chassis_types=[3])
        names = [d.name for d in ec.decide_kexts(h, ec.find_macos("15.7"))]
        self.assertIn("SMCSuperIO", names)
        self.assertIn("NVMeFix", names)
        self.assertNotIn("CPUFriend", names)
        self.assertNotIn("BrightnessKeys", names)
        self.assertNotIn("IntelBluetoothFirmware", names)

    def test_verification_efi(self):
        import plistlib
        with tempfile.TemporaryDirectory() as tmp:
            esp = Path(tmp)
            oc = esp / "EFI" / "OC"
            (esp / "EFI" / "BOOT").mkdir(parents=True)
            (esp / "EFI" / "BOOT" / "BOOTx64.efi").write_bytes(b"MZ")
            (oc / "Drivers").mkdir(parents=True)
            (oc / "OpenCore.efi").write_bytes(b"MZ")
            (oc / "Drivers" / "OpenRuntime.efi").write_bytes(b"MZ")
            for name in ("Lilu", "VirtualSMC"):
                bundle = oc / "Kexts" / f"{name}.kext" / "Contents"
                bundle.mkdir(parents=True)
                with (bundle / "Info.plist").open("wb") as fh:
                    plistlib.dump({"CFBundleName": name}, fh)
            config = {
                "UEFI": {"Drivers": [{"Path": "OpenRuntime.efi"}]},
                "Kernel": {"Add": [
                    {"BundlePath": "Lilu.kext", "Enabled": True},
                    {"BundlePath": "VirtualSMC.kext", "Enabled": True},
                    {"BundlePath": "Absent.kext", "Enabled": True}]},
                "ACPI": {"Add": []},
                "PlatformInfo": {"Generic": {}},
            }
            with (oc / "config.plist").open("wb") as fh:
                plistlib.dump(config, fh)
            report = ec.verify_efi(esp)
            self.assertFalse(report["ready"])
            self.assertTrue(any("Absent" in e for e in report["errors"]))
            ec.apply_smbios(esp, ec.generate_smbios("iMac19,1"),
                            log=lambda *a: None)
            config["Kernel"]["Add"] = config["Kernel"]["Add"][:2]
            with (oc / "config.plist").open("rb") as fh:
                config = plistlib.load(fh)
            config["Kernel"]["Add"] = config["Kernel"]["Add"][:2]
            with (oc / "config.plist").open("wb") as fh:
                plistlib.dump(config, fh)
            report = ec.verify_efi(esp)
            self.assertTrue(report["ready"], report)

    def test_cpufriend_data_codeless(self):
        with tempfile.TemporaryDirectory() as tmp:
            bundle = ec.make_cpufriend_data(Path(tmp), log=lambda *a: None)
            self.assertTrue((bundle / "Contents" / "Info.plist").is_file())
            self.assertFalse((bundle / "Contents" / "MacOS").exists())


class TestDetectionLinux(unittest.TestCase):
    """Portable Celeron 1000M de Noam, sources Linux simulées."""

    CPUINFO = "\n\n".join(
        f"processor\t: {i}\nmodel name\t: Intel(R) Celeron(R) CPU 1000M "
        f"@ 1.80GHz\nphysical id\t: 0\ncore id\t\t: {i}"
        for i in range(2))
    MEMINFO = "MemTotal:        8145628 kB\nMemFree:         1024000 kB\n"
    DMI = {"product_name": "Aspire E1-531", "sys_vendor": "Acer",
           "board_vendor": "Acer", "board_name": "EA50_HC_CR",
           "chassis_type": "10"}
    PCI = [
        {"vendor": 0x8086, "device": 0x0156, "class": 0x030000},  # HD Celeron
        {"vendor": 0x8086, "device": 0x1E20, "class": 0x040300},  # audio HD
        {"vendor": 0x10EC, "device": 0x8168, "class": 0x020000},  # RTL8111
        {"vendor": 0x8086, "device": 0x0887, "class": 0x028000},  # Centrino
        {"vendor": 0x8086, "device": 0x1E3A, "class": 0x078000},  # MEI, ignoré
    ]
    INPUTS = (
        'I: Bus=0011 Vendor=0001 Product=0001\n'
        'N: Name="AT Translated Set 2 keyboard"\n'
        'P: Phys=isa0060/serio0/input0\nH: Handlers=sysrq kbd event3\n\n'
        'I: Bus=0011 Vendor=0002 Product=0007\n'
        'N: Name="SynPS/2 Synaptics TouchPad"\n'
        'P: Phys=isa0060/serio1/input0\nH: Handlers=mouse0 event5\n')

    def parsed(self):
        return ec.parse_linux_hardware(self.CPUINFO, self.MEMINFO,
                                       self.DMI, self.PCI, self.INPUTS)

    def test_celeron_1000m_detecte(self):
        hw = self.parsed()
        self.assertTrue(hw.available)
        self.assertIn("Celeron(R) CPU 1000M", hw.cpu)
        self.assertEqual(hw.cpu_cores, 2)
        self.assertAlmostEqual(hw.ram_gb, 7.77, places=1)
        self.assertEqual(ec.cpu_generation(hw.cpu), "ivy-bridge")
        self.assertEqual(ec.gpu_family(hw.gpus)[0], "intel-hd-ivy")
        self.assertTrue(ec._is_laptop(hw))
        self.assertIsNotNone(ec._ps2_input(hw))

    def test_cible_et_kexts_celeron(self):
        hw = self.parsed()
        proposal = ec.decide_target(hw, CATALOG)
        self.assertEqual(proposal.entry["model"], "MacBookPro9,2")
        self.assertIn("injecteur", proposal.warning)
        names = [d.name for d in ec.decide_kexts(hw, ec.find_macos("15.7"))]
        for expected in ("Lilu", "WhateverGreen", "AppleALC",
                         "RealtekRTL8111", "itlwm",
                         "IntelBluetoothFirmware", "BrightnessKeys",
                         "PTechIntelHDInjector"):
            self.assertIn(expected, names)
        self.assertNotIn("IntelMausi", names)  # Ethernet Realtek, pas Intel
        drivers = [d.name for d in ec.decide_drivers(
            hw, ec.find_macos("15.7"))]
        self.assertIn("Ps2KeyboardDxe.efi", drivers)
        self.assertIn("HfsPlusLegacy.efi", drivers)

    def test_hd4000_et_mac_linux(self):
        hw = ec.parse_linux_hardware(
            "processor : 0\nmodel name : Intel(R) Core(TM) i5-3210M CPU\n"
            "physical id : 0\ncore id : 0\n",
            self.MEMINFO,
            {"product_name": "MacBookPro9,2", "sys_vendor": "Apple Inc.",
             "chassis_type": "10"},
            [{"vendor": 0x8086, "device": 0x0166, "class": 0x030000}])
        self.assertTrue(hw.is_mac)
        self.assertEqual(ec.gpu_family(hw.gpus)[0], "intel-ivb")
        self.assertEqual(ec.decide_target(hw, CATALOG).kind, "exact")

    def test_pci_inconnu_pas_invente(self):
        self.assertIsNone(ec._pci_canonical(0x8086, 0x1E3A, 0x078000))
        label = ec._pci_canonical(0x8086, 0x9999, 0x030000)
        self.assertEqual(ec.gpu_family([label]), (None, ""))

    def test_cache_xdg_linux(self):
        import unittest.mock as mock
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(ec.platform, "system",
                                  return_value="Linux"), \
                mock.patch.dict(os.environ, {"XDG_CACHE_HOME": tmp}):
            self.assertEqual(ec.cache_dir(),
                             Path(tmp) / "ptech-efi-creator")
