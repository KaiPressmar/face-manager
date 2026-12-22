"""Hand a verified Ubuntu package to the desktop terminal and APT."""

from __future__ import annotations

import logging
import os
import re
import shlex
import stat
import subprocess
import tempfile
import time
import sys
from pathlib import Path

_TERMINALS = (
    ("/usr/bin/ptyxis", "--new-window", "--"),
    ("/usr/bin/gnome-terminal", "--"),
)
_REQUIRED_TOOLS = (
    "/bin/sh",
    "/usr/bin/sudo",
    "/usr/bin/apt",
    "/usr/bin/sha256sum",
    "/usr/bin/sleep",
    "/usr/bin/mkdir",
    "/usr/bin/mktemp",
    "/usr/bin/mv",
    "/usr/bin/rm",
)
_STARTUP_TIMEOUT = 5.0
_RESULT_NAME = "ubuntu-update-result"
_RESULT = re.compile(
    r"(\d+\.\d+\.\d+)\n(pending|installed|shutdown_timeout|checksum_failed|apt_failed)\n(\d{1,3})\n", re.ASCII
)
logger = logging.getLogger("face_manager.updates")

# Arguments are passed positionally, including arbitrary characters in the data path.
_INSTALL_SCRIPT = """
pid=$1
package=$2
expected=$3
claim=$4
result=$5
version=$6
if ! /usr/bin/mkdir -- "$claim"; then
    exit 1
fi
report() (
    # Ubuntu's mktemp requires a UTF-8 template, even if the directory does not.
    cd -- "${result%/*}" || return
    name=${result##*/}
    pending=$(/usr/bin/mktemp -- "$name.XXXXXXXX") || return
    if ! printf '%s\n%s\n%s\n' "$version" "$1" "$2" > "$pending" ||
        ! /usr/bin/mv -fT -- "$pending" "$name"; then
        /usr/bin/rm -f -- "$pending"
    fi
)
fail() {
    printf '\n%s\n' "$1"
    printf 'Drücke die Eingabetaste, um dieses Fenster zu schließen. '
    read -r unused
    exit 1
}
report pending 0
remaining=60
while kill -0 "$pid" 2>/dev/null; do
    if [ "$remaining" -eq 0 ]; then
        report shutdown_timeout 1
        fail 'Face Manager wurde nicht beendet. Schließe die App und versuche das Update erneut.'
    fi
    /usr/bin/sleep 1
    remaining=$((remaining - 1))
done
if [ -L "$package" ] || ! actual=$(/usr/bin/sha256sum < "$package") ||
    [ "${actual%% *}" != "$expected" ]; then
    report checksum_failed 1
    fail 'Das Update-Paket konnte nicht verifiziert werden.'
fi
printf '\nFace Manager wird aktualisiert. Bestätige die Installation hier im Terminal.\n\n'
if /usr/bin/sudo -- /usr/bin/apt install -- "$package"; then
    report installed 0
    printf '\nDu kannst Face Manager jetzt wieder öffnen.\n'
else
    report apt_failed "$?"
    fail 'Das Update wurde abgebrochen oder konnte nicht installiert werden. Öffne Face Manager für einen neuen Versuch.'
fi
printf 'Drücke die Eingabetaste, um dieses Fenster zu schließen. '
read -r unused
"""


def _terminal_commands() -> tuple[tuple[str, ...], ...]:
    if not all(os.access(tool, os.X_OK) for tool in _REQUIRED_TOOLS):
        return ()
    return tuple(command for command in _TERMINALS if os.access(command[0], os.X_OK))


def terminal_command() -> tuple[str, ...] | None:
    return next(iter(_terminal_commands()), None)


def read_ubuntu_install_result(directory: Path) -> dict[str, str | int] | None:
    if sys.platform != "linux" or directory.is_symlink():
        return None
    try:
        descriptor = os.open(directory / _RESULT_NAME, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as result:
            if not stat.S_ISREG(os.fstat(result.fileno()).st_mode):
                return None
            data = result.read(128).decode("ascii")
    except (OSError, UnicodeError):
        return None
    match = _RESULT.fullmatch(data)
    if match is None:
        return None
    return {"version": match[1], "status": match[2], "exit_code": int(match[3])}


def _try_terminal(command: tuple[str, ...], package: Path, checksum: str, version: str) -> None:
    environment = {
        key: value for key, value in os.environ.items() if key not in {"LD_LIBRARY_PATH", "LD_PRELOAD", "LD_AUDIT"}
    }
    # Ptyxis can pass the command through systemd, which expands variables in
    # its arguments. Only pass a generated path and let sh read the script.
    with tempfile.TemporaryDirectory(prefix="face-manager-install-", dir="/tmp") as directory:
        claim = Path(directory) / "claim"
        result = package.absolute().parent / _RESULT_NAME
        script = Path(directory) / "install.sh"
        arguments = (str(os.getpid()), str(package.absolute()), checksum, str(claim), str(result), version)
        script.write_bytes(os.fsencode(f"set -- {shlex.join(arguments)}\n") + _INSTALL_SCRIPT.encode("utf-8"))
        terminal_error = Path(directory) / "terminal-error"
        with terminal_error.open("wb") as error:
            terminal = subprocess.Popen(
                [*command, "/bin/sh", str(script)],
                env=environment,
                stderr=error,
                start_new_session=True,
            )
        deadline = time.monotonic() + _STARTUP_TIMEOUT
        while not claim.is_dir():
            return_code = terminal.poll()
            if return_code not in (None, 0) or time.monotonic() >= deadline:
                # The shell and parent use the same atomic claim. A delayed
                # launcher cannot start installation after we try another one.
                try:
                    claim.mkdir()
                except FileExistsError:
                    return
                with terminal_error.open("rb") as error:
                    detail = error.read(2048).decode(errors="replace").strip()
                raise OSError(f"{Path(command[0]).name}: Exit {return_code}, {detail!r}")
            time.sleep(0.05)


def launch_ubuntu_installer(command: tuple[str, ...], package: Path, checksum: str, version: str) -> None:
    """Wait until a supported terminal accepts the verified package."""
    for candidate in (command, *(alternate for alternate in _terminal_commands() if alternate != command)):
        try:
            _try_terminal(candidate, package, checksum, version)
            return
        except OSError as exc:
            logger.warning("Ubuntu terminal handoff failed for %s: %s", candidate[0], exc)
    raise OSError(
        "Das Ubuntu-Terminal konnte die Installation nicht starten. "
        "Öffne die GitHub-Release-Seite, um das Paket manuell zu installieren."
    )
