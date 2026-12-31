"""What is said about the value of a secret found in commits: the secret's name, the commit and the file, never the value."""

from __future__ import annotations

from .models import SecretFinding

SHOWN = 10
LEAKED = "The commits hold the value of a secret of this project"  # how ``on_remote`` begins: told apart from a refused push by it


def listed(found: list[SecretFinding]) -> str:
    lines = [f"- {f.name} in commit {f.commit[:12]}, {f.path}" for f in found[:SHOWN]]
    return "\n".join(lines + ([f"- and {len(found) - SHOWN} more"] if len(found) > SHOWN else []))


def on_remote(found: list[SecretFinding]) -> str:
    """For commits that were pushed already: taking them back does not make the value secret again."""
    names = ", ".join(dict.fromkeys(f.name for f in found))
    return (
        f"{LEAKED}:\n{listed(found)}\n"
        f"It is on the remote already, so removing it is not enough: the user has to replace {names} where it was issued and then in PlainBoard's settings (Secrets). "
        "Also take it out of every commit of the branch and push that. If the value is an ordinary word and no secret, the user can delete it from the secrets."
    )
