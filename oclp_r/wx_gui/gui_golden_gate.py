"""
gui_golden_gate.py: Golden Gate (macOS 27) frame for OCLP-PTech

Garde l'interface mythique d'OCLP : un bouton "Golden Gate" dans le
menu principal ouvre cette fenêtre. Message central, concis :

    Pas d'installation classique à faire. Golden Gate arrive comme une
    image système préconstruite ; il ne reste que la configuration.

La logique pure (cible, plan, textes) est testable sans wxPython ;
wx n'est importé que si disponible. Aucune écriture disque ici :
la fenêtre prépare et explique, la construction/restauration reste
dans golden/ (bootstrap, verify_inputs) avec confirmation explicite.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

try:
    import wx
except ImportError:  # tests / CI sans wxPython
    wx = None

# golden/ est à la racine du repo, oclp_r/wx_gui/ deux niveaux plus bas.
REPO_ROOT = Path(__file__).resolve().parents[2]
GOLDEN_DIR = REPO_ROOT / "golden"

# Les 3 pièces Apple (rows de golden/inputs.json), dans l'ordre.
APPLE_PIECES = ("ipsw_27_0", "installer", "kdk")

TEXTS = {
    "fr": {
        "title": "Golden Gate — macOS 27 (expérimental)",
        "headline": "Pas d'installation à faire : uniquement la configuration.",
        "body": (
            "Golden Gate n'utilise pas l'installeur classique d'Apple "
            "(il est ARM uniquement). OCLP-PTech construit à l'avance une "
            "image système complète, puis la restaure sur le disque cible. "
            "Vous configurez, l'app fait le reste."
        ),
        "steps": [
            "Modèle détecté et cible Golden Gate choisie automatiquement",
            "Disque cible externe choisi par vous (il sera effacé)",
            "Téléchargement des 3 pièces Apple, hash vérifiés",
            "Construction de l'image système préconstruite (~80 Go)",
            "Génération de l'EFI OpenCore adaptée à votre Mac",
            "Restauration de l'image sur le disque cible",
            "Redémarrage : choix de Golden Gate dans le boot picker",
        ],
        "warnings": [
            "Sauvegardez vos données : le disque cible sera effacé.",
            "Votre macOS actuel (ex. Sequoia) reste intact sur le disque interne.",
            "Expérimental : sécurité réduite, aucune mise à jour macOS normale.",
            "Mac de test recommandé ; ~160 Go d'espace de travail requis.",
        ],
        "button": "Golden Gate (expérimental)",
        "start": "Configurer Golden Gate",
        "close": "Retour au menu principal",
        "proven": "Cible prouvée (bureau atteint par le projet hao)",
        "untested": "Cible non testée : prudence, résultat non garanti",
        "unknown": "Modèle sans cible Golden Gate connue",
    },
    "en": {
        "title": "Golden Gate — macOS 27 (experimental)",
        "headline": "No installation to run: configuration only.",
        "body": (
            "Golden Gate does not use Apple's classic installer "
            "(it is ARM-only). OCLP-PTech builds a complete system image "
            "up front, then restores it to the target disk. "
            "You configure, the app does the rest."
        ),
        "steps": [
            "Detected model and Golden Gate target chosen automatically",
            "External target disk chosen by you (it will be erased)",
            "Download of the 3 Apple pieces, hashes verified",
            "Build of the prebuilt system image (~80 GB)",
            "OpenCore EFI generated for your Mac",
            "Image restored to the target disk",
            "Reboot: pick Golden Gate in the boot picker",
        ],
        "warnings": [
            "Back up your data: the target disk will be erased.",
            "Your current macOS (e.g. Sequoia) stays untouched on the internal disk.",
            "Experimental: reduced security, no normal macOS updates.",
            "Test Mac recommended; ~160 GB of workspace required.",
        ],
        "button": "Golden Gate (experimental)",
        "start": "Configure Golden Gate",
        "close": "Return to Main Menu",
        "proven": "Proven target (desktop reached by the hao project)",
        "untested": "Untested target: caution, result not guaranteed",
        "unknown": "Model with no known Golden Gate target",
    },
}


def _load_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logging.warning("Golden Gate: %s illisible (%s)", path, exc)
        return {}


def load_targets(golden_dir: Path = GOLDEN_DIR) -> dict:
    """Cibles golden/targets/*.json indexées par modèle."""
    targets = {}
    for path in sorted((golden_dir / "targets").glob("*.json")):
        data = _load_json(path)
        model = data.get("model")
        if model:
            targets[model] = {"name": path.stem, "data": data,
                              "status": (data.get("ptech") or {}).get("status", "unknown")}
    return targets


def load_apple_pieces(golden_dir: Path = GOLDEN_DIR) -> list:
    """Les 3 pièces Apple depuis golden/inputs.json (URL + sha256)."""
    rows = {r.get("id"): r for r in _load_json(golden_dir / "inputs.json").get("rows", [])}
    return [rows[i] for i in APPLE_PIECES if i in rows]


def load_pins(golden_dir: Path = GOLDEN_DIR) -> list:
    return _load_json(golden_dir / "pins.json").get("pins", [])


def decide_target(model: str | None, golden_dir: Path = GOLDEN_DIR) -> dict:
    """Cible pour le modèle détecté ; jamais de cible inventée."""
    targets = load_targets(golden_dir)
    if model and model in targets:
        t = targets[model]
        return {"model": model, "target": t["name"], "status": t["status"],
                "known": True}
    return {"model": model, "target": None, "status": "unknown", "known": False}


def build_plan(model: str | None, lang: str = "fr",
               golden_dir: Path = GOLDEN_DIR) -> dict:
    """Plan de configuration affiché à l'utilisateur (aucune action)."""
    texts = TEXTS.get(lang, TEXTS["fr"])
    decision = decide_target(model, golden_dir)
    status_text = texts.get(decision["status"], texts["unknown"])
    return {
        "title": texts["title"],
        "headline": texts["headline"],
        "body": texts["body"],
        "steps": list(texts["steps"]),
        "warnings": list(texts["warnings"]),
        "decision": decision,
        "status_text": status_text,
        "apple_pieces": [p.get("id") for p in load_apple_pieces(golden_dir)],
        "pins": [(p.get("name"), p.get("commit")) for p in load_pins(golden_dir)],
        # La restauration efface un disque : jamais sans confirmation
        # explicite de l'identifiant du disque, hors de cette fenêtre.
        "requires_explicit_disk_confirmation": True,
        "classic_installer": False,
    }


def detected_model(constants) -> str | None:
    """Modèle depuis les constantes OCLP, sans supposer un attribut."""
    for attr in ("custom_model", "real_model", "host_model", "model"):
        value = getattr(constants, attr, None)
        if value:
            return str(value)
    return None


def add_golden_gate_button(parent, constants, pos=(-1, -1), size=(220, 30),
                           lang: str = "fr"):
    """
    Bouton "Golden Gate" à poser dans la fenêtre principale OCLP
    (gui_main_menu) ou toute autre frame. Clairement expérimental ;
    n'active pas le flag golden_gate_experimental tout seul.
    """
    if wx is None:
        raise RuntimeError("wxPython requis pour le bouton Golden Gate")
    button = wx.Button(parent, label=TEXTS.get(lang, TEXTS["fr"])["button"],
                       pos=pos, size=size)
    button.Bind(wx.EVT_BUTTON,
                lambda _e: GoldenGateFrame(parent, constants, lang=lang))
    return button


class GoldenGateFrame:
    """Fenêtre Golden Gate, style OCLP : titre gras, boutons centrés."""

    def __init__(self, parent, constants, lang: str = "fr"):
        if wx is None:
            raise RuntimeError("wxPython requis pour la fenêtre Golden Gate")
        from . import gui_support  # import paresseux, comme les autres frames

        self.constants = constants
        self.lang = lang if lang in TEXTS else "fr"
        self.texts = TEXTS[self.lang]
        self.plan = build_plan(detected_model(constants), lang=self.lang)
        logging.info("Golden Gate: %s", self.plan["decision"])

        self.frame = wx.Dialog(parent, title=self.texts["title"], size=(460, 520))
        y = 8
        title = wx.StaticText(self.frame, label=self.texts["title"], pos=(-1, y))
        title.SetFont(gui_support.font_factory(17, wx.FONTWEIGHT_BOLD))
        title.Centre(wx.HORIZONTAL)
        y += title.GetSize()[1] + 8

        headline = wx.StaticText(self.frame, label=self.texts["headline"], pos=(-1, y))
        headline.SetFont(gui_support.font_factory(13, wx.FONTWEIGHT_BOLD))
        headline.Centre(wx.HORIZONTAL)
        y += headline.GetSize()[1] + 6

        body = wx.StaticText(self.frame, label=self.texts["body"], pos=(20, y),
                             size=(420, -1))
        body.Wrap(420)
        y += body.GetSize()[1] + 10

        decision = self.plan["decision"]
        model_label = wx.StaticText(
            self.frame,
            label=f"{decision['model'] or '?'} — {self.plan['status_text']}",
            pos=(20, y), size=(420, -1))
        model_label.Wrap(420)
        y += model_label.GetSize()[1] + 10

        for i, step in enumerate(self.texts["steps"], 1):
            line = wx.StaticText(self.frame, label=f"{i}. {step}",
                                 pos=(30, y), size=(410, -1))
            line.Wrap(410)
            y += line.GetSize()[1] + 3
        y += 7
        for warning in self.texts["warnings"]:
            line = wx.StaticText(self.frame, label=f"⚠ {warning}",
                                 pos=(20, y), size=(420, -1))
            line.Wrap(420)
            y += line.GetSize()[1] + 3

        start = wx.Button(self.frame, label=self.texts["start"],
                          pos=(-1, y + 12), size=(220, 30))
        start.Bind(wx.EVT_BUTTON, self.on_start)
        start.Centre(wx.HORIZONTAL)
        # Sans cible connue, on explique mais on ne lance rien.
        start.Enable(bool(decision["known"]))

        close = wx.Button(self.frame, label=self.texts["close"],
                          pos=(-1, y + 50), size=(220, 30))
        close.Bind(wx.EVT_BUTTON, lambda _e: self.frame.Close())
        close.Centre(wx.HORIZONTAL)

        self.frame.SetSize((-1, y + 100))
        self.frame.ShowWindowModal()

    def on_start(self, _event):
        """
        Point d'entrée configuration. Volontairement sans écriture :
        active le mode expérimental et journalise le plan ; la
        construction (golden/bootstrap.py, verify_inputs.py) et la
        restauration exigent la confirmation explicite du disque.
        """
        self.constants.golden_gate_experimental = True
        logging.warning(
            "Golden Gate: configuration demandée pour %s (cible %s). "
            "Aucune écriture disque sans confirmation explicite.",
            self.plan["decision"]["model"], self.plan["decision"]["target"])
        wx.MessageBox(
            self.texts["headline"] + "\n\n" + "\n".join(
                f"{i}. {s}" for i, s in enumerate(self.texts["steps"], 1)),
            self.texts["title"], wx.OK | wx.ICON_INFORMATION, self.frame)
