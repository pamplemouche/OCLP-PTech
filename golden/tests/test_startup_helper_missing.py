"""Startup must survive a missing privileged helper (DMG install)."""
import ast
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]


def _source(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def _try_calls(rel, func_name):
    tree = ast.parse(_source(rel))
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Try):
            calls = [n.func.attr for n in ast.walk(node)
                     if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)]
            handlers = [ast.unparse(h.type) if h.type else "" for h in node.handlers]
            if func_name in calls:
                found.append((calls, handlers, ast.unparse(node)))
    return found


class StartupHelperMissingTests(unittest.TestCase):
    def test_mainframe_preflight_catches_missing_helper(self):
        found = _try_calls("oclp_r/wx_gui/gui_main_menu.py", "_preflight_checks")
        self.assertTrue(found, "_preflight_checks not wrapped in try")
        _, handlers, body = found[0]
        self.assertIn("PrivilegedHelperMissingError", " ".join(handlers))
        self.assertIn("logging.warning", body)

    def test_window_shown_before_preflight(self):
        src = _source("oclp_r/wx_gui/gui_main_menu.py")
        self.assertLess(src.index("self.Show()"), src.index("self._preflight_checks()"))

    def test_reroute_startup_catches_missing_helper(self):
        found = _try_calls("oclp_r/support/reroute_payloads.py", "_setup_tmp_disk_image")
        self.assertTrue(found, "_setup_tmp_disk_image not wrapped in try")
        _, handlers, body = found[0]
        self.assertIn("PrivilegedHelperMissingError", " ".join(handlers))
        self.assertIn("logging.warning", body)

    def test_detach_catches_missing_helper(self):
        found = _try_calls("oclp_r/support/reroute_payloads.py", "run_as_root")
        self.assertTrue(found)
        self.assertIn("PrivilegedHelperMissingError", " ".join(found[0][1]))


if __name__ == "__main__":
    unittest.main()
