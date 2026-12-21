import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "oclp_r" / "support" / "subprocess_wrapper.py"


def load_module():
    # Stub package deps so import is isolated (no Constants/device probe).
    pkg = types.ModuleType("oclp_r")
    pkg.__path__ = []
    support = types.ModuleType("oclp_r.support")
    support.__path__ = []
    constants = types.ModuleType("oclp_r.constants")

    class Constants:
        def __init__(self):
            raise AssertionError("Constants must not run at import time")

    constants.Constants = Constants
    translate = types.ModuleType("oclp_r.support.translate_language")

    class TranslateLanguage:
        def __init__(self, _c):
            raise AssertionError("TranslateLanguage must not run at import")

    translate.TranslateLanguage = TranslateLanguage
    saved = {k: sys.modules.get(k) for k in
             ("oclp_r", "oclp_r.support", "oclp_r.constants",
              "oclp_r.support.translate_language", "oclp_r.support.subprocess_wrapper")}
    sys.modules.update({
        "oclp_r": pkg, "oclp_r.support": support,
        "oclp_r.constants": constants,
        "oclp_r.support.translate_language": translate,
    })
    try:
        spec = importlib.util.spec_from_file_location(
            "oclp_r.support.subprocess_wrapper", SRC)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)  # must not stat helper / build Constants
        return mod
    finally:
        for k, v in saved.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v


class HelperOptionalTests(unittest.TestCase):
    def test_import_without_helper_or_constants(self):
        mod = load_module()
        self.assertFalse(mod.helper_available("/nonexistent/com.hackdoc.oclp.helper"))

    def test_run_as_root_missing_helper_clear_error(self):
        mod = load_module()
        with self.assertRaises(mod.PrivilegedHelperMissingError) as ctx:
            mod.run_as_root(["/bin/echo", "hi"],
                            helper_path="/nonexistent/helper")
        self.assertIn("PKG", str(ctx.exception))
        self.assertIsInstance(ctx.exception, FileNotFoundError)

    def test_run_as_root_with_helper(self):
        mod = load_module()
        with mock.patch.object(mod.subprocess, "run") as run:
            run.return_value = mock.Mock(returncode=0)
            mod.run_as_root(["/bin/echo", "hi"], helper_path="/bin/echo")
        run.assert_called_once_with(["/bin/echo", "/bin/echo", "hi"])

    def test_plain_run_unaffected(self):
        mod = load_module()
        result = mod.run(["/bin/echo", "ok"], capture_output=True, text=True)
        self.assertEqual(result.stdout.strip(), "ok")


if __name__ == "__main__":
    unittest.main()
