"""apt for several agents and setup scripts at once in one container. Its locks refuse the second caller at once, and
apt's own option to wait (``DPkg::Lock::Timeout``) covers dpkg's lock only, not the package lists' (``apt-get update``).
So ``apt`` and ``apt-get`` in /usr/local/bin, which both the agents' PATH and sudo's look into first, let one caller after
the other through; the option is set too, for whoever calls /usr/bin/apt-get itself. Put there at the runner's start and
not by the image, so that a self-update brings it."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
from pathlib import Path

log = logging.getLogger(__name__)

WAIT_SECONDS = 1800
MARK = "# PlainBoard:"
BIN = Path("/usr/local/bin")
CONF = Path("/etc/apt/apt.conf.d/90plainboard-wait")


def wrapper(name: str, lock: Path) -> str:
    """The lock is let go when apt ends, not when a service it started does (``-o``)."""
    return f"""#!/bin/sh
{MARK} one apt after the other, another caller waits instead of failing
if [ "$(id -u)" = 0 ]; then
    flock -o -w {WAIT_SECONDS} -E 222 {lock} /usr/bin/{name} "$@"
    code=$?
    case $code in 222|6[4-9]|7[0-8]) ;; *) exit $code ;; esac  # waited too long, or flock itself failed: apt runs all the same
fi
exec /usr/bin/{name} "$@"
"""


def install() -> None:
    """Only in PlainBoard's image, where the launcher is the container's first process and started this."""
    if os.getppid() != 1 or not Path("/usr/bin/apt-get").exists() or not shutil.which("flock"):
        return
    files = {BIN / name: (wrapper(name, BIN / "apt-get"), "755") for name in ("apt-get", "apt")}
    files[CONF] = (f'DPkg::Lock::Timeout "{WAIT_SECONDS}";\n', "644")
    for path, (text, mode) in files.items():
        try:
            now = path.read_text() if path.exists() else ""
            if now == text or (now and path != CONF and MARK not in now):  # there already, or somebody's own
                continue
            subprocess.run(["sudo", "-n", "install", "-m", mode, "/dev/stdin", str(path)], input=text, text=True, capture_output=True, timeout=20, check=True)
        except (OSError, ValueError, subprocess.SubprocessError):
            log.warning("Could not write %s: parallel installs may fail on apt's lock", path, exc_info=True)
