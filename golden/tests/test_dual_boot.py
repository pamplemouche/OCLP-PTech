import plistlib, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import dual_boot

def fake_oc(root, marker):
    root.mkdir(parents=True)
    (root / "OpenCore.efi").write_bytes(b"MZ" + marker)
    (root / "config.plist").write_bytes(plistlib.dumps({"marker": marker.decode()}))
    return root

class DualBoot(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); b = Path(self.tmp.name)
        self.classic = fake_oc(b / "classic", b"classic")
        self.ptech = fake_oc(b / "ptech", b"ptech")
        self.boot = b / "BOOTx64.efi"; self.boot.write_bytes(b"MZboot")
        self.picker = b / "picker.efi"; self.picker.write_bytes(b"MZpicker")
        self.built = b / "built"
        dual_boot.build_tree(self.built, self.classic, self.ptech,
                             self.boot, self.picker)
    def tearDown(self): self.tmp.cleanup()
    def test_structure_and_entries(self):
        v = dual_boot.verify_tree(self.built); self.assertTrue(v["ok"], v)
        cfg = plistlib.loads((self.built / "EFI/OC/config.plist").read_bytes())
        paths = [e["Path"] for e in cfg["Misc"]["Entries"]]
        self.assertEqual(paths, [r"\EFI\OCLP\OpenCore.efi", r"\EFI\PTech\OpenCore.efi"])
    def test_classic_unchanged(self):
        self.assertEqual((self.built / "EFI/OCLP/OpenCore.efi").read_bytes(), b"MZclassic")
    def test_refuses_overwrite_and_missing(self):
        with self.assertRaises(FileExistsError):
            dual_boot.build_tree(self.built, self.classic, self.ptech, self.boot, self.picker)
        with self.assertRaises(FileNotFoundError):
            dual_boot.build_tree(Path(self.tmp.name) / "x", self.classic,
                                 Path(self.tmp.name) / "nope", self.boot, self.picker)
    def test_install_requires_confirm_backup_rollback(self):
        esp = Path(self.tmp.name) / "ESP"; fake_oc(esp / "EFI/OC", b"classic")
        (esp / "EFI/BOOT").mkdir(parents=True)
        (esp / "EFI/BOOT/BOOTx64.efi").write_bytes(b"MZboot")
        with self.assertRaises(PermissionError):
            dual_boot.install(esp, self.built, Path(self.tmp.name) / "bk", "oui")
        r = dual_boot.install(esp, self.built, Path(self.tmp.name) / "bk",
                              "DOUBLE-PICKER ESP")
        self.assertTrue(r["verify"]["ok"])
        self.assertTrue((Path(r["backup"]) / "OC/OpenCore.efi").is_file())
        rb = dual_boot.rollback(esp, Path(self.tmp.name) / "bk", "ROLLBACK ESP")
        self.assertTrue(rb["classic_present"])
        self.assertFalse((esp / "EFI/PTech").exists())
    def test_refused_install_leaves_no_backup(self):
        # EFI/PTech déjà présent : refus AVANT sauvegarde, sinon le
        # EFI-backup orphelin bloque toute nouvelle tentative.
        esp = Path(self.tmp.name) / "ESP2"; fake_oc(esp / "EFI/OC", b"classic")
        (esp / "EFI/PTech").mkdir(parents=True)
        bk = Path(self.tmp.name) / "bk2"
        with self.assertRaises(FileExistsError):
            dual_boot.install(esp, self.built, bk, "DOUBLE-PICKER ESP2")
        self.assertFalse((bk / "EFI-backup").exists())

if __name__ == "__main__": unittest.main()
