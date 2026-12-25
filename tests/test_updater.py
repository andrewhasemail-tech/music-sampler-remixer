"""Checks the update button. Run: .venv\\Scripts\\python tests\\test_updater.py

A made-up GitHub and made-up copies of the app stand in for the real ones, in a temporary folder.
Git and the installer are real. The app's own folder is never updated.

The two halves run at the same time. Add "working" or "wrong" to run one.
"""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

work = Path(tempfile.mkdtemp(prefix="remixer-update-"))
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import updater

github, author = work / "github.git", work / "author"


def git(*arguments, at=author):
    result = subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", *arguments],
                            cwd=at, capture_output=True, text=True)
    assert result.returncode == 0, (arguments, result.stderr)
    return result.stdout.strip()


def write(folder, files):
    for path, text in files.items():
        target = folder / path
        if text is None:
            target.unlink()
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")


def commit(message, files, push="main"):
    write(author, files)
    git("add", "-A")
    git("commit", "-m", message)
    git("push", "-q", "origin", f"HEAD:{push}")
    return git("rev-parse", "HEAD")


def copy(name, branch="main"):
    folder = work / name
    git("clone", "-q", "--branch", branch, str(github), str(folder), at=work)
    write(folder, {"projects/mix.msrproj": "my mix", "models/speech.bin": "a model"})
    return folder


def contents(folder):
    return {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob("*")
            if p.is_file() and ".git" not in p.relative_to(folder).parts and "__pycache__" not in p.parts}


def refused(function, *words):
    try:
        function()
    except updater.UpdateError as error:
        assert all(word in str(error) for word in words), error
    else:
        raise AssertionError("it should have refused")


def section(text):
    print(f"ok  {text}", flush=True)


packages = []


def fake_pip(*arguments, root):
    if "pip" in arguments:
        packages.append((root / "requirements.txt").read_text())
        return True
    return updater._python(*arguments, root=root)


def updates_that_work():
    plain = copy("plain")
    assert updater.check(plain) is None
    section("the newest version has nothing to update")

    write(plain, {"notes.txt": "mine, never added to git"})
    second = commit("Second version", {
        "app/main.py": "VERSION = 2\n", "app/old.py": None, "app/new.py": "y = 2\n", "docs/größe & co.md": "two\n"})
    update = updater.check(plain)
    assert update.news == ["Second version"] and not update.packages
    updater.install(update.commit, plain, python=fake_pip)
    assert (plain / "app/main.py").read_text() == "VERSION = 2\n" and (plain / "app/new.py").exists()
    assert not (plain / "app/old.py").exists() and (plain / "docs/größe & co.md").read_text() == "two\n"
    assert (plain / "projects/mix.msrproj").read_text() == "my mix"
    assert (plain / "models/speech.bin").read_text() == "a model"
    assert (plain / "notes.txt").exists() and not packages
    assert git("rev-parse", "HEAD", at=plain) == second and updater.check(plain) is None
    section("an update adds, changes and removes files, and keeps mixes, models and other files")

    # like this app's folder: on another branch, with later work that isn't committed there

    git("checkout", "-q", "-b", "feature")
    commit("Model picker", {"app/picker.py": "picker\n"}, push="feature")
    folder = copy("folder", "feature")
    unmerged = {"app/humming.py": "hum\n", "app/main.py": "VERSION = 3\n"}
    write(folder, unmerged)
    before = contents(folder)
    assert updater.check(folder) is None
    section("a folder with newer work than the published version has nothing to update")

    git("checkout", "-q", "main")
    commit("Something else", {"app/other.py": "z\n"})
    refused(lambda: updater.check(folder), "never published", "app/main.py", "app/picker.py")
    assert contents(folder) == before
    section("a published version without that work is refused, and no file changes")

    git("merge", "-q", "--squash", "feature")
    commit("Picker and humming", unmerged)
    assert updater.check(folder).news
    fourth = commit("Fourth version", {"app/humming.py": "better hum\n", "requirements.txt": "something\n"})
    update = updater.check(folder)
    assert update.packages
    updater.install(update.commit, folder, python=fake_pip)
    assert (folder / "app/humming.py").read_text() == "better hum\n" and (folder / "app/picker.py").exists()
    assert packages == ["something\n"] and git("status", "--porcelain", at=folder) == ""
    assert git("branch", "--show-current", at=folder) == "main" and git("rev-parse", "feature", at=folder)
    section("once that work is published, the same folder updates, and new packages are installed")


def things_that_go_wrong():
    git("checkout", "-q", "-b", "feature")
    commit("Model picker", {"app/picker.py": "picker\n"}, push="feature")
    git("checkout", "-q", "main")
    git("merge", "-q", "feature")
    commit("Humming", {"app/humming.py": "hum\n", "app/other.py": "z\n"})
    folder = copy("folder")


    write(folder, {"app/humming.py": "my own change\n"})
    commit("Fifth version", {"app/humming.py": "best hum\n"})
    refused(lambda: updater.check(folder), "app/humming.py")
    assert (folder / "app/humming.py").read_text() == "my own change\n"
    git("checkout", "-q", "app/humming.py", at=folder)
    section("a local change is never replaced")

    broken = commit("Broken version", {"app/main.py": "import missing_module\n", "app/new2.py": "", "app/other.py": None})
    updater._fetch(folder)
    for name, start in (("folder", folder), ("feature-only", copy("feature-only", "feature"))):
        before = contents(start), git("status", "--porcelain", at=start), git("branch", "-vv", at=start)
        refused(lambda: updater.install(broken, start, python=fake_pip), "didn't start", "back in place")
        assert (contents(start), git("status", "--porcelain", at=start), git("branch", "-vv", at=start)) == before, name
    section("a version that doesn't start is taken back out")

    commit("Fixed", {"app/main.py": "VERSION = 6\n", "requirements.txt": "impossible\n"})
    before = contents(folder)
    refused(lambda: updater.install(updater.check(folder).commit, folder,
                                    python=lambda *a, root: "pip" not in a), "packages")
    assert contents(folder) == before
    section("packages that can't be installed leave the old version in place")

    git("commit", "-q", "--allow-empty", "-m", "Mine", at=folder)
    refused(lambda: updater.check(folder), "never published")
    git("reset", "-q", "--soft", "HEAD~1", at=folder)
    nowhere = work / "nowhere"
    nowhere.mkdir()
    refused(lambda: updater.check(nowhere), "wasn't downloaded with Git")
    git("remote", "set-url", "origin", "https://nothing.invalid/x.git", at=folder)
    refused(lambda: updater.check(folder), "internet")
    git("push", "-q", "origin", "--delete", "feature")
    empty = work / "empty.git"
    git("init", "-q", "--bare", str(empty), at=work)
    git("remote", "set-url", "origin", str(empty), at=folder)
    refused(lambda: updater.check(folder), "No version has been published")
    section("unpublished commits, no Git, no internet and nothing published are explained")


halves = {"working": updates_that_work, "wrong": things_that_go_wrong}
if len(sys.argv) < 2:
    shutil.rmtree(work)
    running = [subprocess.Popen([sys.executable, __file__, half]) for half in halves]
    failed = [half.args[-1] for half in running if half.wait()]
    sys.exit(f"FAILED: {failed}" if failed else print("All update checks passed"))

# ---- a made-up GitHub ----

git("init", "-q", "--bare", str(github), at=work)
git("init", "-q", "-b", "main", str(author), at=work)
git("remote", "add", "origin", str(github))
first = commit("First version", {
    ".gitignore": "/projects/\nmodels/\n__pycache__/\n", "app/__init__.py": "", "app/main.py": "VERSION = 1\n",
    "app/old.py": "x = 1\n", "requirements.txt": "nothing\n", "docs/größe & co.md": "one\n"})

halves[sys.argv[1]]()
shutil.rmtree(work, ignore_errors=True)
