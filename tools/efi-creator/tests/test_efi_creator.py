"""Tests PTech EFI Creator : mapping, parsing WMI simulé, catalogue, garde-fous."""
import json
import sys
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
