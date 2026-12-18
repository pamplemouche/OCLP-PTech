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
        self.assertEqual(proposal.kind, "aucune")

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
        self.assertIn("manuel", detected.reason)


if __name__ == "__main__":
    unittest.main()
