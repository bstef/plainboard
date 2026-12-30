"""No core dumps: one holds the environment of the crashed process, so every secret of the project, and the kernel
puts it into the current folder, usually an agent's clone."""

from __future__ import annotations

import resource


def off() -> None:
    """For this process and all it starts from now on. The hard limit too: with the soft one alone a script's
    ``ulimit -c unlimited`` would bring them back."""
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
