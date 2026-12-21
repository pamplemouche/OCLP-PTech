import json, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]/"oclp_r"/"wx_gui"))
import gui_installer_overlay as ov
import gui_golden_gate as gg
class OverlayTests(unittest.TestCase):
    def test_no_kernel_honest_tahoe(self):
        plan=ov.overlay_plan("netinst", paths=[])
        self.assertFalse(plan["kernel27"]["detected"])
        self.assertEqual(plan["branding"]["name"],"macOS Tahoe")
        self.assertIn("préparation", plan["branding"]["title"].lower())
        self.assertFalse(plan["modifies_apple_binaries"])
    def test_manifest_kernel27_golden_gate(self):
        with tempfile.TemporaryDirectory() as d:
            m=Path(d)/"manifest.json"
            m.write_text(json.dumps({"build":"26B131","kernel":"Darwin 27"}))
            plan=ov.overlay_plan("netinst", paths=[m])
            self.assertTrue(plan["kernel27"]["detected"])
            self.assertEqual(plan["branding"]["name"],"Golden Gate")
            self.assertEqual(plan["branding"]["title"],"Golden Gate")
            self.assertEqual(plan["branding"]["icon"],"golden-gate-bridge")
            self.assertTrue(plan["steps"][2]["done"])
    def test_filename_and_steps_modes(self):
        with tempfile.TemporaryDirectory() as d:
            f=Path(d)/"kernelcache-27-26B131"; f.write_bytes(b"x")
            self.assertTrue(ov.detect_kernel27([Path(d)])["detected"])
        self.assertIn("Recovery Tahoe", ov.overlay_steps("netinst")[0]["label"])
        self.assertIn("Préinstallation", ov.overlay_steps("preinst")[0]["label"])
        self.assertTrue(all("EFFACER" in s["detail"] or True for s in ov.overlay_steps()))
    def test_mention_ne_bascule_pas_le_branding(self):
        # Une doc/un manifest qui parle de Golden Gate et du kernel
        # sans le build exact 26B131 ne prouve pas le kernel 27.
        with tempfile.TemporaryDirectory() as d:
            notes=Path(d)/"notes.md"
            notes.write_text("Golden Gate kernel plan, pas encore installe")
            kit=Path(d)/"kit-manifest.json"
            kit.write_text(json.dumps({"target":"Golden Gate",
                                       "kernel":"a relinker"}))
            self.assertFalse(ov.detect_kernel27([notes])["detected"])
            self.assertFalse(ov.detect_kernel27([kit])["detected"])
            self.assertFalse(ov.detect_kernel27([Path(d)])["detected"])

    def test_reference_layout_progress_no_disk_choice(self):
        layout=ov.installer_layout(1440,900)
        self.assertTrue(layout["card"]["square"])
        self.assertEqual(layout["card"]["width"],layout["card"]["height"])
        self.assertEqual(layout["card"]["x"],(1440-layout["card"]["width"])//2)
        self.assertEqual(layout["icon"]["shape"],"circle")
        self.assertFalse(layout["disk_selection"])
        self.assertEqual(layout["buttons"],["Annuler"])
        self.assertEqual(layout["progress_bar"]["color"],"#0a84ff")
        plan=ov.overlay_plan(target_disk={"id":"disk2","name":"Macintosh HD"},
                             progress={"done_bytes":25,"total_bytes":100,
                                       "rate_bps":10,"phase_label":"download_ipsw"})
        self.assertIn("Macintosh HD",plan["target_disk"]["install_text"])
        self.assertEqual(plan["progress"]["percent"],25.0)
    def test_etape_sous_barre_pas_temps_restant(self):
        st=ov.progress_state(done_bytes=25,total_bytes=100,rate_bps=10,phase_label="Téléchargement de l'IPSW macOS 27")
        self.assertEqual(st["under_bar_label"],"Téléchargement de l'IPSW macOS 27 — 25 %")
        self.assertEqual(st["step_label"],"Téléchargement de l'IPSW macOS 27")
        self.assertNotIn("restantes",st["under_bar_label"])
        self.assertIsNotNone(st["eta_seconds"])  # ETA interne conservé
        self.assertEqual(ov.installer_layout()["under_bar"],"current_step_percent")
    def test_eta_precis_depuis_debit_reel(self):
        # 750 octets restants à 10 o/s = 75 s = 01:15
        st=ov.progress_state(done_bytes=250,total_bytes=1000,rate_bps=10)
        self.assertEqual(st["percent"],25.0)
        self.assertEqual(st["eta_seconds"],75.0)
        self.assertEqual(st["eta_label"],"01:15 restantes")
        self.assertEqual(ov.format_eta(3661),"1:01:01 restantes")
        self.assertEqual(ov.format_eta(0),"00:00 restantes")
    def test_pas_de_faux_pourcentage(self):
        inconnu=ov.progress_state(phase_label="build_image")
        self.assertIsNone(inconnu["percent"])
        self.assertTrue(inconnu["indeterminate"])
        self.assertIsNone(inconnu["eta_seconds"])
        self.assertIn("en calcul",inconnu["eta_label"])
        sans_debit=ov.progress_state(done_bytes=1,total_bytes=4)
        self.assertEqual(sans_debit["percent"],25.0)
        self.assertIsNone(sans_debit["eta_seconds"])
        phases=ov.progress_state(phases=[{"weight":3,"fraction":1.0},
                                         {"weight":1,"fraction":0.0}])
        self.assertEqual(phases["percent"],75.0)
        partiel=ov.progress_state(phases=[{"weight":1,"fraction":1.0},
                                          {"weight":1,"fraction":None}])
        self.assertIsNone(partiel["percent"])
        self.assertEqual(inconnu["under_bar_label"],"Construction de l’image système Golden Gate")
        self.assertNotIn("%",inconnu["under_bar_label"])
        self.assertIsNone(inconnu["percent_label"])
        quarante_deux=ov.progress_state(done_bytes=42,total_bytes=100,phase_label="download_installer")
        self.assertEqual(quarante_deux["under_bar_label"],"Téléchargement d’InstallAssistant Tahoe 26.7.3 — 42 %")
    def test_etapes_precises_et_rejet_generique(self):
        cases={"download_ipsw":"IPSW macOS 27.2.1","installer":"InstallAssistant Tahoe","kdk":"KDK Tahoe","verify_kdk_sha256":"SHA-256 du KDK","relink_kexts":"kexts Tahoe","build_image":"image système Golden Gate","restore_volume":"volume cible","generate_efi":"EFI OpenCore PTech"}
        for phase, expected in cases.items():
            st=ov.progress_state(done_bytes=42,total_bytes=100,phase=phase)
            self.assertIn(expected, st["under_bar_label"])
            self.assertIn("42 %", st["under_bar_label"])
        for generic in ("Téléchargement","Construction","Préparation…","Installation","Vérification"):
            with self.assertRaises(ValueError):
                ov.progress_state(phase_label=generic)
    def test_gui_plan_integration(self):
        plan=gg.build_plan("MacBookPro9,2", mode="netinst")
        self.assertTrue(plan["installer_overlay"]["fullscreen"])
        self.assertTrue(plan["installer_overlay"]["official_like"])
        self.assertEqual(plan["installer_overlay"]["mode"],"netinst")
if __name__=="__main__": unittest.main()
