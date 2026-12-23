"""Brings the folder of a build to a commit. The builder runs this text in a container of its own, as the
builds' user, without network and with nothing mounted but the project's own folders: whatever names,
links and attributes the received code has, nothing outside of them can be written.

``git`` works with a state folder the builds never see. Only files that differ are written, files git
ignores stay (warm incremental builds). The build finds a ``.git`` made anew each time, with the whole
history but no remote and no hooks. Only Python's standard library: it runs with the image's Python."""

import json
import os
import shutil
import stat
import subprocess
import sys

OPTIONS = ["-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", "checkout.workers=0", "-c", "advice.detachedHead=false", "-c", "gc.auto=0"]


def remove(path):
    """Everything at ``path``, folders without permissions too. A link goes, never what it points at."""
    if not os.path.lexists(path):
        return
    if os.path.islink(path) or not os.path.isdir(path):
        os.unlink(path)
        return
    os.chmod(path, 0o700)
    for folder, folders, _files in os.walk(path):
        for name in folders:
            inner = os.path.join(folder, name)
            if not os.path.islink(inner):
                os.chmod(inner, 0o700)
    shutil.rmtree(path)


def kept(tree):
    """Folders at the top their tool marked as its cache (cargo's target): they stay even if git does not ignore them."""
    found = []
    for entry in os.scandir(tree):
        if entry.is_dir(follow_symlinks=False) and os.path.isfile(os.path.join(entry.path, "CACHEDIR.TAG")):
            found.append(entry.name)
    return [f"--exclude=/{name}" for name in found if not set(name) & set("*?[\\!\n ")]


def checkout(tree, state, objects, commit):
    env = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": state,
        "LC_ALL": "C",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_DIR": state,
        "GIT_WORK_TREE": tree,
        "GIT_ALTERNATE_OBJECT_DIRECTORIES": objects,
        "GIT_TERMINAL_PROMPT": "0",
    }
    kind = "sha256" if len(commit) == 64 else "sha1"

    def git(*args):
        subprocess.run(["git", *OPTIONS, *args], cwd=tree, env=env, check=True, stdin=subprocess.DEVNULL)

    def bring():
        if not os.path.exists(os.path.join(state, "HEAD")):
            git("init", "-q", f"--object-format={kind}")
        for name in ("index.lock", "HEAD.lock"):  # of a checkout that was cut off
            remove(os.path.join(state, name))
        git("reset", "-q", "--hard", commit)
        git("clean", "-ffdq", *kept(tree))

    remove(os.path.join(tree, ".git"))
    try:
        bring()
    except (subprocess.CalledProcessError, OSError) as exc:
        print(f"Starting with an empty folder: {exc}", flush=True)
        for folder in (tree, state):
            os.chmod(folder, 0o755)
            for name in os.listdir(folder):
                remove(os.path.join(folder, name))
        bring()

    own = os.path.join(tree, ".git")
    os.makedirs(os.path.join(own, "objects", "info"))
    os.makedirs(os.path.join(own, "refs", "heads"))
    config = "[core]\n\trepositoryformatversion = 0\n\tbare = false\n"
    if kind == "sha256":
        config = "[core]\n\trepositoryformatversion = 1\n\tbare = false\n[extensions]\n\tobjectformat = sha256\n"
    for name, text in (("HEAD", commit), ("config", config), ("objects/info/alternates", objects)):
        with open(os.path.join(own, name), "w") as fh:
            fh.write(text if text.endswith("\n") else text + "\n")
    shutil.copy2(os.path.join(state, "index"), os.path.join(own, "index"))
    os.chmod(tree, stat.S_IMODE(os.stat(tree).st_mode) | 0o700)


if __name__ == "__main__":
    for source in json.loads(sys.argv[1]):
        checkout(**source)
