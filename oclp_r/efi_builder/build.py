"""
build.py: Class for generating OpenCore Configurations tailored for Macs
"""

import copy
import pickle
import shutil
import logging
import zipfile
import plistlib

from pathlib import Path
from datetime import date

# Importation de constants depuis sucatalog/
from .. import constants

# Imports depuis les autres modules de oclp_r
from ..datasets import os_data
from ..support import utilities

from .networking import (
    wired,
    wireless
)
from . import (
    bluetooth,
    firmware,
    graphics_audio,
    support,
    storage,
    smbios,
    security,
    misc
)
from ..support.translate_language import TranslateLanguage_efi_builder


def rmtree_handler(func, path, exc_info) -> None:
    if exc_info[0] == FileNotFoundError:
        return
    raise  # pylint: disable=misplaced-bare-raise


class BuildOpenCore:
    """
    Core Build Library for generating and validating OpenCore EFI Configurations
    compatible with genuine Macs
    """

    def __init__(self, model: str, global_constants: constants.Constants) -> None:
        self.trans = TranslateLanguage_efi_builder(global_constants=global_constants).build()
        self.model: str = model
        self.config: dict = None
        self.constants: constants.Constants = global_constants

        self._build_opencore()


    def _inject_ptech_background(self) -> None:
        """
        Injecte l'arrière-plan PTech (Background.png / Background.icns)
        dans le répertoire de thème OpenCanopy actif de l'EFI.
        """
        # 1. Recherche du fichier source dans payloads/OpenCore/
        bg_source = self.constants.payload_path / "OpenCore" / "Background.png"
        if not bg_source.exists():
            bg_source = self.constants.payload_path / "OpenCore" / "Background.icns"

        if not bg_source.exists():
            logging.warning("- [PTech] Aucun fichier Background.png ou Background.icns trouvé dans payloads/OpenCore/")
            return

        # 2. Récupération du thème actif configuré par misc.py (ex: Acidanthera/GoldenGate)
        raw_variant = "Acidanthera\\GoldenGate"
        if self.config and "Misc" in self.config and "Boot" in self.config["Misc"]:
            variant = self.config["Misc"]["Boot"].get("PickerVariant", "Auto")
            if variant and variant != "Auto":
                raw_variant = variant

        # Conversion du séparateur de chemin OpenCore (\) vers le format Unix (/)
        theme_subpath = raw_variant.replace("\\", "/")

        # 3. Répertoire de destination dans la structure EFI
        target_dir = Path(self.constants.oc_folder) / "Resources" / "Image" / theme_subpath
        target_dir.mkdir(parents=True, exist_ok=True)

        # 4. Copie de l'arrière-plan
        shutil.copy(bg_source, target_dir / bg_source.name)
        logging.info(f"- [PTech] Arrière-plan {bg_source.name} injecté avec succès dans : {theme_subpath}")


    def _build_efi(self) -> None:
        """
        Build EFI folder
        """

        utilities.cls()
        logging.info(self.trans["Building Configuration {0} model: {1}"].format('for external' if self.constants.custom_model else 'on model', self.model))

        self._generate_base()
        self._set_revision()

        # Set Lilu and co.
        support.BuildSupport(self.model, self.constants, self.config).enable_kext("Lilu.kext", self.constants.lilu_version, self.constants.lilu_path)
        self.config["Kernel"]["Quirks"]["DisableLinkeditJettison"] = True

        # Injection de ForceX86Exec.kext pour macOS 27 (Golden Gate)
        self._inject_force_x86_exec()

        # macOS Sequoia support for Lilu plugins
        self.config["NVRAM"]["Add"]["7C436110-AB2A-4BBB-A880-FE41995C9F82"]["boot-args"] += " -lilubetaall"

        # Call support functions
        for function in [
            firmware.BuildFirmware,
            wired.BuildWiredNetworking,
            wireless.BuildWirelessNetworking,
            graphics_audio.BuildGraphicsAudio,
            bluetooth.BuildBluetooth,
            storage.BuildStorage,
            smbios.BuildSMBIOS,
            security.BuildSecurity,
            misc.BuildMiscellaneous
        ]:
            function(self.model, self.constants, self.config)

        # Injection de l'arrière-plan personnalisé PTech
        self._inject_ptech_background()

        # Work-around ocvalidate
        if self.constants.validate is False:
            logging.info(self.trans["- Adding bootmgfw.efi BlessOverride"])
            self.config["Misc"]["BlessOverride"] += ["\\EFI\\Microsoft\\Boot\\bootmgfw.efi"]


    def _inject_force_x86_exec(self) -> None:
        """
        Injecte ForceX86Exec.kext dans la config OpenCore generee.

        Corrige deux problemes de l'ancienne condition
        `detected_os >= golden_gate` :
        - elle testait l'OS HOTE : en preparant l'EFI depuis Tahoe/Sequoia
          (le seul scenario realiste) le kext n'etait jamais injecte.
          Desormais l'injection depend du mode experimental explicite, et
          c'est MinKernel=26.0.0 qui decide au boot : le kext ne se charge
          que sous Darwin 26 (macOS 27), jamais sous Tahoe ou avant.
        - l'entree Kernel>Add n'existait pas dans le template
          payloads/Config/config.plist : enable_kext() aurait leve
          IndexError. On l'ajoute ici si elle est absente (le template
          corrige la contient deja, juste apres Lilu).

        AVERTISSEMENT : ForceX86Exec ne debloque PAS le boot de macOS 27.
        Retourner 0 apres EBADARCH dans _mac_execve ne charge aucun
        binaire et ne cree pas de slice x86_64 dans l'userspace ARM64.
        C'est un placebo experimental, garde derriere le flag
        golden_gate_experimental (defaut False) a des fins de test.
        """
        if getattr(self.constants, "golden_gate_experimental", False) is not True:
            return

        kext_zip = self.constants.payload_path / "Kexts" / "Acidanthera" / "ForceX86Exec-v1.0.0-RELEASE.zip"
        if not kext_zip.exists():
            logging.warning(f"- [Golden Gate] ForceX86Exec ignore : payload absent ({kext_zip})")
            return

        logging.warning("- [Golden Gate] ForceX86Exec injecte (MinKernel 26.0.0) : experimental, ne rend pas macOS 27 bootable")

        # S'assurer que l'entree existe dans Kernel>Add, apres Lilu
        # (plugin Lilu : l'ordre de chargement compte).
        kernel_add = self.config["Kernel"]["Add"]
        if not any(entry.get("BundlePath") == "ForceX86Exec.kext" for entry in kernel_add):
            lilu_index = next(
                (i for i, entry in enumerate(kernel_add) if entry.get("BundlePath") == "Lilu.kext"),
                len(kernel_add) - 1,
            )
            kernel_add.insert(lilu_index + 1, {
                "Arch":           "x86_64",
                "BundlePath":     "ForceX86Exec.kext",
                "Comment":        "Golden Gate experimental (placebo, voir build.py)",
                "Enabled":        False,
                "ExecutablePath": "Contents/MacOS/ForceX86Exec",
                "MaxKernel":      "",
                "MinKernel":      "26.0.0",
                "PlistPath":      "Contents/Info.plist",
            })

        build_support = support.BuildSupport(self.model, self.constants, self.config)
        build_support.enable_kext("ForceX86Exec.kext", "1.0.0", kext_zip)
        # Ceinture et bretelles si le template portait un autre MinKernel.
        build_support.get_kext_by_bundle_path("ForceX86Exec.kext")["MinKernel"] = "26.0.0"


    def _generate_base(self) -> None:
        """
        Generate OpenCore base folder and config
        """

        if not Path(self.constants.build_path).exists():
            logging.info(self.trans["Creating build folder"])
            Path(self.constants.build_path).mkdir()
        else:
            logging.info(self.trans["Build folder already present, skipping"])

        if Path(self.constants.opencore_zip_copied).exists():
            logging.info(self.trans["Deleting old copy of OpenCore zip"])
            Path(self.constants.opencore_zip_copied).unlink()
        if Path(self.constants.opencore_release_folder).exists():
            logging.info(self.trans["Deleting old copy of OpenCore folder"])
            shutil.rmtree(self.constants.opencore_release_folder, onerror=rmtree_handler, ignore_errors=True)

        logging.info("")
        logging.info(self.trans["- Adding OpenCore v{0} {1}"].format(self.constants.opencore_version, 'DEBUG' if self.constants.opencore_debug is True else 'RELEASE'))
        shutil.copy(self.constants.opencore_zip_source, self.constants.build_path)
        zipfile.ZipFile(self.constants.opencore_zip_copied).extractall(self.constants.build_path)

        # Setup config.plist for editing
        logging.info(self.trans["- Adding config.plist for OpenCore"])
        shutil.copy(self.constants.plist_template, self.constants.oc_folder)
        self.config = plistlib.load(Path(self.constants.plist_path).open("rb"))


    def _set_revision(self) -> None:
        """
        Set revision information in config.plist
        """

        self.config["#Revision"]["Build-Version"] = f"{self.constants.patcher_version} - {date.today()}"
        if not self.constants.custom_model:
            self.config["#Revision"]["Build-Type"] = "OpenCore Built on Target Machine"
            computer_copy = copy.copy(self.constants.computer)
            computer_copy.ioregistry = None
            self.config["#Revision"]["Hardware-Probe"] = pickle.dumps(computer_copy)
        else:
            self.config["#Revision"]["Build-Type"] = "OpenCore Built for External Machine"
        self.config["#Revision"]["OpenCore-Version"] = f"{self.constants.opencore_version} - {'DEBUG' if self.constants.opencore_debug is True else 'RELEASE'}"
        self.config["#Revision"]["Original-Model"] = self.model
        self.config["NVRAM"]["Add"]["4D1FDA02-38C7-4A6A-9CC6-4BCCA8B30102"]["OCLP-Version"] = f"{self.constants.patcher_version}"
        self.config["NVRAM"]["Add"]["4D1FDA02-38C7-4A6A-9CC6-4BCCA8B30102"]["OCLP-Model"] = self.model


    def _save_config(self) -> None:
        """
        Save config.plist to disk
        """

        plistlib.dump(self.config, Path(self.constants.plist_path).open("wb"), sort_keys=True)


    def _build_opencore(self) -> None:
        """
        Kick off the build process

        This is the main function:
        - Generates the OpenCore configuration
        - Cleans working directory
        - Signs files
        - Validates generated EFI
        """

        # Generate OpenCore Configuration
        self._build_efi()
        if self.constants.allow_oc_everywhere is False or self.constants.allow_native_spoofs is True or (self.constants.custom_serial_number != "" and self.constants.custom_board_serial_number != ""):
            smbios.BuildSMBIOS(self.model, self.constants, self.config).set_smbios()
        support.BuildSupport(self.model, self.constants, self.config).cleanup()
        self._save_config()

        # Post-build handling
        support.BuildSupport(self.model, self.constants, self.config).sign_files()
        support.BuildSupport(self.model, self.constants, self.config).validate_pathing()

        logging.info("")
        logging.info(self.trans["Your OpenCore EFI for {0} has been built at:"].format(self.model))
        logging.info(self.trans["    {0}"].format(self.constants.opencore_release_folder))
        logging.info("")
