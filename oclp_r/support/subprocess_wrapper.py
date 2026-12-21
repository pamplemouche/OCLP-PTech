"""
subprocess_wrapper.py: Wrapper for subprocess module to better handle errors and output
                       Additionally handles our Privileged Helper Tool
"""

import enum
import logging
import subprocess

from pathlib import Path
from ..constants import Constants
from .translate_language import TranslateLanguage

OCLP_PRIVILEGED_HELPER = "/Library/PrivilegedHelperTools/com.hackdoc.oclp-r.privileged-helper"

# Lazy: importing this module (via wx_gui) must never touch the system.
# The privileged helper is optional at launch; it is only checked when a
# privileged action actually runs (run_as_root). A missing helper used to
# crash the GUI before any window appeared when the app was installed from
# the DMG (helper only ships with the PKG).
_constants = None
_trans = None


def _get_trans():
    global _constants, _trans
    if _trans is None:
        _constants = Constants()
        _trans = TranslateLanguage(_constants).subprocess_wrapper()
    return _trans


class _LazyTrans:
    def __getitem__(self, key):
        return _get_trans()[key]


trans = _LazyTrans()


class PrivilegedHelperMissingError(FileNotFoundError):
    """Raised only when a privileged action needs the absent helper."""


def helper_available(helper_path: str = OCLP_PRIVILEGED_HELPER) -> bool:
    """True if the privileged helper is installed. Never raises."""
    try:
        return Path(helper_path).is_file()
    except OSError:
        return False


def require_helper(helper_path: str = OCLP_PRIVILEGED_HELPER) -> str:
    if not helper_available(helper_path):
        raise PrivilegedHelperMissingError(
            "Helper privilégié absent "
            f"({helper_path}). L'application fonctionne sans lui ; "
            "installez le PKG OCLP-PTech (mot de passe administrateur "
            "une seule fois) pour activer les actions privilégiées."
        )
    return helper_path

class PrivilegedHelperErrorCodes(enum.IntEnum):
    """
    Error codes for Privileged Helper Tool.

    Reference:
        payloads/Tools/PrivilegedHelperTool/main.m
    """
    OCLP_PHT_ERROR_MISSING_ARGUMENTS           = 160
    OCLP_PHT_ERROR_SET_UID_MISSING             = 161
    OCLP_PHT_ERROR_SET_UID_FAILED              = 162
    OCLP_PHT_ERROR_SELF_PATH_MISSING           = 163
    OCLP_PHT_ERROR_PARENT_PATH_MISSING         = 164
    OCLP_PHT_ERROR_SIGNING_INFORMATION_MISSING = 165
    OCLP_PHT_ERROR_INVALID_TEAM_ID             = 166
    OCLP_PHT_ERROR_INVALID_CERTIFICATES        = 167
    OCLP_PHT_ERROR_COMMAND_MISSING             = 168
    OCLP_PHT_ERROR_COMMAND_FAILED              = 169
    OCLP_PHT_ERROR_CATCH_ALL                   = 170
    


def run(*args, **kwargs) -> subprocess.CompletedProcess:
    """
    Basic subprocess.run wrapper.
    """
    return subprocess.run(*args, **kwargs)


def run_as_root(*args, **kwargs) -> subprocess.CompletedProcess:
    """
    Run subprocess as root.

    Note: Full path to first argument is required.
    Helper tool does not resolve PATH.
    """
    # Check if first argument exists
    if not Path(args[0][0]).exists():
        raise FileNotFoundError(trans["File not found: {0}"].format(args[0][0]))

    # Lazy helper check: only now, when a privileged action is requested.
    helper = require_helper(kwargs.pop("helper_path", OCLP_PRIVILEGED_HELPER))
    return subprocess.run([helper] + [args[0][0]] + list(args[0][1:]), **kwargs)


def verify(process_result: subprocess.CompletedProcess) -> None:
    """
    Verify process result and raise exception if failed.
    """
    if process_result.returncode == 0:
        return

    log(process_result)

    raise Exception(trans["process_failed_with_exit_code: {0}"].format(process_result.returncode))


def run_and_verify(*args, **kwargs) -> None:
    """
    Run subprocess and verify result.

    Asserts on failure.
    """
    verify(run(*args, **kwargs))


def run_as_root_and_verify(*args, **kwargs) -> None:
    """
    Run subprocess as root and verify result.

    Asserts on failure.
    """
    verify(run_as_root(*args, **kwargs))


def log(process: subprocess.CompletedProcess) -> None:
    """
    Display subprocess error output in formatted string.
    """
    for line in generate_log(process).split("\n"):
        logging.error(line)


def generate_log(process: subprocess.CompletedProcess) -> str:
    """
    Display subprocess error output in formatted string.
    Note this function is still used for zero return code errors, since
    some software don't ever return non-zero regardless of success.

    Format:

        Command: <command>
        Return Code: <return code>
        Standard Output:
            <standard output line 1>
            <standard output line 2>
            ...
        Standard Error:
            <standard error line 1>
            <standard error line 2>
            ...
    """
    output = trans["Subprocess failed."]+"\n"
    output += trans["    Command: {0}"].format(process.args)+"\n"
    output += trans["    Return Code: {0}"].format(process.returncode)+"\n"
    _returned_error = __resolve_privileged_helper_errors(process.returncode)
    if _returned_error:
        output += trans["        Likely Enum: {0}"].format(_returned_error)+"\n"
    output += trans["    Standard Output:"]+"\n"
    if process.stdout:
        output += __format_output(process.stdout.decode("utf-8"))
    else:
        output += trans["        None"]+"\n"
    output += trans["    Standard Error:"]+"\n"
    if process.stderr:
        output += __format_output(process.stderr.decode("utf-8"))
    else:
        output += trans["        None"]+"\n"

    return output


def __resolve_privileged_helper_errors(return_code: int) -> str:
    """
    Attempt to resolve Privileged Helper Tool error codes.
    """
    if return_code not in [error_code.value for error_code in PrivilegedHelperErrorCodes]:
        return None

    return PrivilegedHelperErrorCodes(return_code).name


def __format_output(output: str) -> str:
    """
    Format output.
    """
    if not output:
        # Shouldn't happen, but just in case
        return trans["        None"]+"\n"

    _result = "\n".join([f"        {line}" for line in output.split("\n") if line not in ["", "\n"]])
    if not _result.endswith("\n"):
        _result += "\n"

    return _result