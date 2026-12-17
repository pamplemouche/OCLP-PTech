#!/usr/bin/env python3
"""Tests golden/ : validateurs, rows, bootstrap de pins.

Fixtures locales uniquement, aucun réseau : le bootstrap est testé sur
des repos git locaux créés en dossier temporaire.
Lancer : python3 -m unittest discover -s golden/tests
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

GOLDEN = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(GOLDEN))

import bootstrap  # noqa: E402
import validate  # noqa: E402


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


class TestValidateRealTree(unittest.TestCase):
    def test_real_golden_tree_is_valid(self):
        report = validate.validate(GOLDEN)
        self.assertEqual(report.errors, [])

    def test_reference_targets_present_and_proven_rules(self):
        mbp = json.loads((GOLDEN / "targets/mbp92.json").read_text())
        self.assertEqual(mbp["model"], "MacBookPro9,2")
        self.assertEqual(mbp["ptech"]["status"], "proven")
        self.assertEqual(mbp["ptech"]["tested"]["by"], "lythka")
        generic = json.loads((GOLDEN / "targets/generic.json").read_text())
        self.assertEqual(generic["ptech"]["status"], "untested")

    def test_pins_are_40_hex(self):
        pins = bootstrap.load_pins(GOLDEN / "pins.json")
        self.assertEqual([p["name"] for p in pins], ["hao", "hao-runtime"])
        self.assertTrue(pins[1]["commit"].startswith("273ba98"))


class TestValidateBrokenFixtures(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        # Arbre minimal valide, cassé ensuite par chaque test.
        write_json(self.tmp / "pins.json", {"pins": [{
            "name": "x", "url": "https://github.com/a/b.git",
            "commit": "a" * 40, "role": "test",
        }]})
        write_json(self.tmp / "inputs.json", {"rows": [{
            "id": "ipsw", "kind": "apple-binary",
            "url": "https://updates.cdn-apple.com/x.ipsw",
            "sha256": "b" * 64, "size": 123,
        }]})
        write_json(self.tmp / "targets/m.json", {
            "model": "MacBookPro9,2", "facts": {},
            "ptech": {"status": "untested", "packs": ["mbp92"],
                      "warnings": ["test"]},
        })

    def errors(self) -> list[str]:
        return validate.validate(self.tmp).errors

    def test_minimal_tree_valid(self):
        self.assertEqual(self.errors(), [])

    def test_broken_json_is_red(self):
        (self.tmp / "targets/m.json").write_text("{pas du json")
        self.assertTrue(any("JSON illisible" in e for e in self.errors()))

    def test_proven_without_proof_is_red(self):
        write_json(self.tmp / "targets/m.json", {
            "model": "X", "facts": {},
            "ptech": {"status": "proven", "packs": ["p"],
                      "warnings": ["w"]},
        })
        self.assertTrue(any("sans preuve" in e for e in self.errors()))

    def test_unknown_status_is_red(self):
        write_json(self.tmp / "targets/m.json", {
            "model": "X", "facts": {},
            "ptech": {"status": "sûrement", "packs": ["p"],
                      "warnings": ["w"]},
        })
        self.assertTrue(any("statut inconnu" in e for e in self.errors()))

    def test_apple_binary_off_apple_domain_is_red(self):
        write_json(self.tmp / "inputs.json", {"rows": [{
            "id": "ipsw", "kind": "apple-binary",
            "url": "https://example.com/x.ipsw",
            "sha256": "b" * 64, "size": 1,
        }]})
        self.assertTrue(any("non-Apple" in e for e in self.errors()))

    def test_short_pin_is_red(self):
        write_json(self.tmp / "pins.json", {"pins": [{
            "name": "x", "url": "https://github.com/a/b.git",
            "commit": "273ba98", "role": "test",
        }]})
        self.assertTrue(any("40-hex" in e for e in self.errors()))

    def test_apple_binary_in_tree_is_red(self):
        (self.tmp / "dyld_shared_cache_x86_64").write_bytes(b"x")
        self.assertTrue(any("binaire Apple" in e for e in self.errors()))


@unittest.skipUnless(shutil.which("git"), "git requis")
class TestBootstrapLocalRepos(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.src = self.tmp / "src"
        self.src.mkdir()
        env = ["-c", "user.email=t@t", "-c", "user.name=t"]
        subprocess.run(["git", "init", "-q", str(self.src)], check=True)
        (self.src / "f.txt").write_text("v1")
        subprocess.run(["git", "-C", str(self.src), "add", "."], check=True)
        subprocess.run(
            ["git", "-C", str(self.src), *env, "commit", "-qm", "v1"],
            check=True,
        )
        self.pin_commit = subprocess.run(
            ["git", "-C", str(self.src), "rev-parse", "HEAD"],
            capture_output=True, text=True, check=True,
        ).stdout.strip()
        self.pin = {
            "name": "dep", "url": str(self.src),
            "commit": self.pin_commit, "role": "test",
        }
        self.vendor = self.tmp / "vendor"

    def test_clone_checkout_and_idempotent(self):
        bootstrap.bootstrap_pin(self.pin, self.vendor)
        self.assertEqual(bootstrap.check_pin(self.pin, self.vendor), [])
        # Deuxième passage : fetch + checkout, aucun écart.
        bootstrap.bootstrap_pin(self.pin, self.vendor)
        self.assertEqual(bootstrap.check_pin(self.pin, self.vendor), [])

    def test_head_mismatch_refused(self):
        bootstrap.bootstrap_pin(self.pin, self.vendor)
        (self.vendor / "dep/f.txt").write_text("v2")
        env = ["-c", "user.email=t@t", "-c", "user.name=t"]
        subprocess.run(
            ["git", "-C", str(self.vendor / "dep"), "add", "."], check=True
        )
        subprocess.run(
            ["git", "-C", str(self.vendor / "dep"), *env,
             "commit", "-qm", "v2"],
            check=True,
        )
        errors = bootstrap.check_pin(self.pin, self.vendor)
        self.assertTrue(any("écart refusé" in e for e in errors))

    def test_dirty_tree_refused(self):
        bootstrap.bootstrap_pin(self.pin, self.vendor)
        (self.vendor / "dep/f.txt").write_text("modifié")
        errors = bootstrap.check_pin(self.pin, self.vendor)
        self.assertTrue(any("arbre sale" in e for e in errors))
        with self.assertRaises(bootstrap.BootstrapError):
            bootstrap.bootstrap_pin(self.pin, self.vendor)

    def test_missing_checkout_reported(self):
        errors = bootstrap.check_pin(self.pin, self.vendor)
        self.assertTrue(any("absent" in e for e in errors))

    def test_non_git_dir_refused(self):
        (self.vendor / "dep").mkdir(parents=True)
        with self.assertRaises(bootstrap.BootstrapError):
            bootstrap.bootstrap_pin(self.pin, self.vendor)


if __name__ == "__main__":
    unittest.main()
