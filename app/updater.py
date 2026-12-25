"""Getting and installing new versions of the app.

The published version is the `main` branch on GitHub. An update never replaces a file whose
content isn't somewhere in that branch's history, so work that was never published can't be lost.
Files git ignores (mixes, exports, downloaded models, .venv) are never touched.

The app checks for an update itself. Installing runs as a separate process, after the app has
closed: python -m app.updater APP_PID COMMIT. It only uses Python's own library, because the
packages it may need to replace must not be in use.
"""

import ctypes
import logging
import os
import shutil
import subprocess
import sys
import threading
import tkinter
from dataclasses import dataclass
from pathlib import Path
from tkinter import messagebox

ROOT = Path(__file__).resolve().parents[1]
BRANCH = "main"
PUBLISHED = f"refs/remotes/origin/{BRANCH}"
APP_NAME = "Music Sampler & Remixer"
UPDATED = "REMIXER_UPDATED"  # set for the app when it is started again after an update
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class UpdateError(Exception):
    """Says in plain words why there can't be an update. Nothing was changed."""


@dataclass
class Update:
    commit: str
    news: list      # what changed, newest first
    files: list     # paths to replace, add or remove
    packages: bool  # whether requirements.txt changes


def _git(*arguments, root=ROOT, given=None, check=True, timeout=60):
    git = shutil.which("git") or r"C:\Program Files\Git\cmd\git.exe"
    environment = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", "LC_ALL": "C"}
    try:
        result = subprocess.run(
            [git, "-c", "core.quotepath=false", *arguments], cwd=root, env=environment,
            input=None if given is None else given.encode(), stdin=subprocess.DEVNULL if given is None else None,
            capture_output=True, timeout=timeout, creationflags=NO_WINDOW)
    except FileNotFoundError:
        raise UpdateError("Updating needs Git, which isn't installed. Get it from git-scm.com.") from None
    except subprocess.TimeoutExpired:
        raise UpdateError("GitHub took too long to answer. Try again later.") from None
    output = result.stdout.decode("utf-8", "replace")
    if not check:
        return result.returncode, output, result.stderr.decode("utf-8", "replace")
    if result.returncode:
        logging.error("git %s: %s", arguments[0], result.stderr.decode("utf-8", "replace"))
        raise UpdateError(f"Git couldn't finish “{arguments[0]}”. Details are in the logs folder.")
    return output


def _is_ancestor(older, newer, root):
    return _git("merge-base", "--is-ancestor", older, newer, root=root, check=False)[0] == 0


def _tree(commit, root):
    """Every file in a commit: {path: content id}."""
    entries = _git("ls-tree", "-r", "-z", commit, root=root).split("\0")
    return {path: about.split()[2] for about, path in (e.split("\t", 1) for e in entries if e)}


def _on_disk(paths, root):
    """The content ids of files in the folder, with and without git's line ending changes."""
    paths = [path for path in paths if (root / path).is_file()]
    ids = [_git("hash-object", *extra, root=root, given="".join(f"{p}\n" for p in paths)).split()
           for extra in (["--stdin-paths"], ["--no-filters", "--stdin-paths"])] if paths else [[], []]
    return {path: set(both) for path, *both in zip(paths, *ids)}


def _fetch(root):
    code, _, problem = _git("fetch", "--quiet", "origin", f"+refs/heads/{BRANCH}:{PUBLISHED}",
                            root=root, check=False, timeout=180)
    if not code:
        return
    logging.warning("looking for updates: %s", problem)
    if "couldn't find remote ref" in problem:
        raise UpdateError("No version has been published on GitHub yet, so there is nothing to update to.")
    if "Could not resolve host" in problem or "Failed to connect" in problem:
        raise UpdateError("GitHub can't be reached. Check your internet connection and try again.")
    if any(word in problem for word in ("Authentication", "could not read Username", "not found", "403")):
        raise UpdateError("GitHub didn't allow this computer in. Sign in to GitHub with Git, then try again.")
    raise UpdateError("Updates couldn't be downloaded. Details are in the logs folder.")


def plan(commit, root=ROOT):
    """The update from this folder to a published commit, or None if there is nothing newer."""
    if _is_ancestor(commit, "HEAD", root):
        return None
    new, old = _tree(commit, root), _tree("HEAD", root)
    here = _on_disk(sorted(new.keys() | old.keys()), root)
    files = [path for path, content in new.items() if content not in here.get(path, ())]
    files += [path for path in old if path not in new and path in here]
    if not files:
        return None
    published = {line.split()[0] for line in
                 _git("rev-list", "--objects", commit, root=root).splitlines()}
    own = sorted(path for path in files if path in here and not here[path] & published)
    if own:
        shown = "\n".join(own[:8]) + (f"\nand {len(own) - 8} more" if len(own) > 8 else "")
        raise UpdateError("There is a newer version, but this copy of the app has changes that were never "
                          f"published. Updating would remove them, so nothing was changed.\n\n{shown}")
    folder = Path(_git("rev-parse", "--absolute-git-dir", root=root).strip())
    if any((folder / name).exists() for name in ("MERGE_HEAD", "rebase-merge", "rebase-apply")):
        raise UpdateError("Git is in the middle of a merge in the app's folder. Finish that first.")
    branch = f"refs/heads/{BRANCH}"
    if (_git("rev-parse", "--verify", "--quiet", branch, root=root, check=False)[0] == 0
            and not _is_ancestor(branch, commit, root)):
        raise UpdateError(f"The {BRANCH} branch on this computer has work that was never published, "
                          "so nothing was changed.")
    news = _git("log", "--no-merges", "--format=%s", f"HEAD..{commit}", root=root).splitlines()
    return Update(commit, news, files, "requirements.txt" in files)


def check(root=ROOT):
    """Ask GitHub for a newer version. Returns an Update, or None if this is the newest."""
    code, inside, _ = _git("rev-parse", "--show-prefix", root=root, check=False)
    if code or inside.strip():
        raise UpdateError("This copy of the app wasn't downloaded with Git, so it can't update itself.")
    _fetch(root)
    return plan(_git("rev-parse", PUBLISHED, root=root).strip(), root)


def _python(*arguments, root):
    python = Path(sys.executable).with_name("python.exe")
    result = subprocess.run([str(python), *arguments], cwd=root, stdin=subprocess.DEVNULL,
                            capture_output=True, timeout=3600, creationflags=NO_WINDOW,
                            env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})
    if result.returncode:
        logging.error("python %s\n%s", " ".join(arguments), result.stderr.decode("utf-8", "replace"))
    return result.returncode == 0


def install(commit, root=ROOT, say=lambda text: None, python=_python):
    """Install an update, or put everything back and raise UpdateError."""
    say("Checking the files…")
    update = plan(commit, root)  # again, as files may have changed since the check
    if update is None:
        return
    folder = Path(_git("rev-parse", "--absolute-git-dir", root=root).strip())
    old_main = _git("rev-parse", "--verify", "--quiet", f"refs/heads/{BRANCH}", root=root, check=False)[1].strip()
    backup = folder / "app-update-backup"
    shutil.rmtree(backup, ignore_errors=True)
    for path in update.files:
        if (root / path).is_file():
            (backup / "files" / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(root / path, backup / "files" / path)
    backup.mkdir(exist_ok=True)
    for name in ("HEAD", "index"):
        shutil.copy2(folder / name, backup / name)

    def restore():
        for path in update.files:
            saved = backup / "files" / path
            if saved.is_file():
                (root / path).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(saved, root / path)
            else:
                (root / path).unlink(missing_ok=True)
        for name in ("HEAD", "index"):
            shutil.copy2(backup / name, folder / name)
        if old_main:
            _git("update-ref", f"refs/heads/{BRANCH}", old_main, root=root)
        else:
            _git("update-ref", "-d", f"refs/heads/{BRANCH}", root=root)

    try:
        say("Putting the new version in place…")
        _git("checkout", "--quiet", "--force", "--no-track", "-B", BRANCH, commit, root=root)
        if update.packages:
            say("Installing the packages it needs. This can take a few minutes…")
            if not python("-m", "pip", "install", "--disable-pip-version-check", "-r", "requirements.txt",
                          root=root):
                raise UpdateError("The packages the new version needs couldn't be installed.")
        say("Checking that it starts…")
        if not python("-c", "import app.main", root=root):
            raise UpdateError("The new version didn't start.")
    except Exception as error:
        logging.exception("The update failed")
        say("Putting the old version back…")
        restore()
        if update.packages and (root / "requirements.txt").is_file():
            python("-m", "pip", "install", "--disable-pip-version-check", "-r", "requirements.txt", root=root)
        reason = str(error) if isinstance(error, UpdateError) else "Something went wrong."
        raise UpdateError(f"{reason} The version you had is back in place.") from error
    shutil.rmtree(backup, ignore_errors=True)


def start_installer(commit):
    """Start the installer. It waits for this process to end, so close the app next."""
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    subprocess.Popen([str(pythonw), "-m", "app.updater", str(os.getpid()), commit], cwd=ROOT)


def _wait_for(pid):
    kernel = ctypes.windll.kernel32
    kernel.OpenProcess.restype = ctypes.c_void_p
    handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if handle:
        ended = kernel.WaitForSingleObject(ctypes.c_void_p(handle), 120_000) == 0
        kernel.CloseHandle(ctypes.c_void_p(handle))
        if not ended:
            raise UpdateError("The app was still busy after 2 minutes, so nothing was changed.")


def main(pid, commit):
    """Install with a small window showing what is happening, then start the app again."""
    (ROOT / "logs").mkdir(exist_ok=True)
    logging.basicConfig(filename=ROOT / "logs" / "update.log", filemode="w", encoding="utf-8",
                        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    window = tkinter.Tk()
    window.title(APP_NAME)
    window.configure(bg="#14161b")
    window.geometry(f"440x110+{window.winfo_screenwidth() // 2 - 220}+{window.winfo_screenheight() // 2 - 55}")
    window.resizable(False, False)
    window.protocol("WM_DELETE_WINDOW", lambda: None)  # stopping halfway would leave a broken app
    if (ROOT / "assets" / "icon.ico").exists():
        window.iconbitmap(str(ROOT / "assets" / "icon.ico"))
    label = tkinter.Label(window, text="Waiting for the app to close…", bg="#14161b", fg="#e6e8ec",
                          font=("Segoe UI", 11), wraplength=400)
    label.pack(expand=True)
    state = {"text": label["text"], "problem": None}

    def work():
        try:
            _wait_for(pid)
            install(commit, say=lambda text: state.update(text=text))
        except UpdateError as error:
            state["problem"] = str(error)
        except Exception:
            logging.exception("The update failed")
            state["problem"] = "Something went wrong. Details are in logs/update.log."

    worker = threading.Thread(target=work)

    def watch():
        label["text"] = state["text"]
        if worker.is_alive():
            window.after(100, watch)
        else:
            window.quit()

    worker.start()
    watch()
    window.mainloop()
    window.withdraw()
    environment = dict(os.environ)
    if state["problem"]:
        messagebox.showwarning(APP_NAME, f"The update wasn't installed. {state['problem']}")
    else:
        environment[UPDATED] = "1"
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    subprocess.Popen([str(pythonw), "-m", "app.main"], cwd=ROOT, env=environment)


if __name__ == "__main__":
    main(int(sys.argv[1]), sys.argv[2])
