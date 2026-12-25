"""Turns "a repo" into a local folder that is safe to read: one saved in repos.json, or a public one from a link.

A link and everything behind it are untrusted. The address is rebuilt from checked parts, git runs with none of the
Host's settings or credentials, nothing from the repo is ever run, and the download is deleted after the call.

    .venv/bin/python repos.py NAME_OR_LINK      check a repo before a call"""
import atexit, json, os, re, shutil, signal, stat, subprocess, sys, tempfile, time
from pathlib import Path
from urllib.parse import unquote

import lookup

HERE = Path(__file__).resolve().parent
SAVED, LAST = HERE / "repos.json", HERE / "last_repo.json"
HOSTS = ("github.com", "gitlab.com", "bitbucket.org", "codeberg.org")
SECONDS, MEGABYTES = 60, 200    # the most one download may take, on the clock and on disk
PREFIX = "jarvis-repo-"          # each download gets a temp folder: owner (our process id), log, tree and repo/
ENV = {"PATH": os.environ.get("PATH", os.defpath), "LC_ALL": "C", "GIT_ALLOW_PROTOCOL": "https", "GIT_TERMINAL_PROMPT": "0",
       "GIT_ASKPASS": "/usr/bin/false", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null"}
# With no settings loaded there is no LFS filter either, so LFS files stay as small pointers.
GIT = ["git", "-c", "credential.helper=", "-c", "core.hooksPath=/dev/null", "-c", "core.symlinks=false",
       "-c", "core.fsmonitor=false", "-c", "submodule.recurse=false", "-c", "gc.auto=0", "-c", "maintenance.auto=false"]
_downloads = {}                 # repo folder -> the temp folder around it, for what this process downloaded


class RepoError(Exception):
    """Why a repo could not be opened, in words that can be shown and spoken."""


# ---------------------------------------------------------------- names

def _load():
    try:
        entries = json.loads(SAVED.read_text())
        return {name: {"path": e} if isinstance(e, str) else dict(e) for name, e in entries.items()}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, TypeError, AttributeError):
        raise RepoError("I can't read the list of saved repos. Check repos.json.") from None


def saved():
    return list(_load())


def _last(known):
    """The repo to use when none is named: the last one used, else the only saved one."""
    try:
        last = json.loads(LAST.read_text())
        if last["spec"] in known or "://" in last["spec"]:
            return last["spec"], last["ref"]
    except (OSError, ValueError, TypeError, KeyError):
        pass
    if len(known) == 1:
        return next(iter(known)), ""
    raise RepoError(f"Which repo? {_known(known)}")


def _known(names):
    return f"I know {_and(names)}." if names else "None are saved yet, so give me a link."


def _and(names):
    *most, last = names
    return f"{', '.join(most)} and {last}" if most else last


def _plain(name):
    return re.sub(r"[\W_]+", "", str(name).casefold())


def _say(text, otherwise):
    """Text from outside, only if it is short and plain: anything else could be a pasted password or token."""
    return text if re.fullmatch(r"[\w ./-]{1,30}", text) else otherwise


# ---------------------------------------------------------------- links

def parse_link(link):
    """(address, repo name, refs to try) from what people paste. Only the host's name and plain path parts get through."""
    m = re.fullmatch(r"(?:https?://)?(?:www\.)?([^/]+)/([^?#]*)(?:[?#].*)?", link.strip(), re.I | re.S)
    if not m or m[1].lower() not in HOSTS:      # an exact match, so no user:password@, port or look-alike
        raise RepoError("I can only open web links to repos on GitHub, GitLab, Bitbucket or Codeberg.")
    host, parts = m[1].lower(), [p for p in m[2].split("/") if p]
    end = 2
    if host == "gitlab.com":    # groups can be nested, so the repo ends at the first of these reserved words
        end = next((i for i, p in enumerate(parts) if i > 1 and p in ("-", "tree", "blob", "raw", "commits")), len(parts))
    repo, rest = parts[:end], "/".join(parts[end:])
    if repo:
        repo[-1] = repo[-1].removesuffix(".git")
    if len(repo) < 2 or not all(re.fullmatch(r"[A-Za-z0-9_.][A-Za-z0-9_.-]{0,99}", p) and p.strip(".") for p in repo):
        raise RepoError("That link doesn't lead to a repo. I need the owner and the repo's name in it.")
    m = re.match(r"(?:-/)?(?:(?:src|raw|commits)/(?:branch|commit|tag)|tree|blob|blame|raw|commits?|src|releases/tag)/(.+)", rest)
    # A branch name may contain slashes and a file's path may follow it. Git never allows both "a" and "a/b" as
    # branches, so the shortest one that exists is right.
    words = unquote(m[1]).split("/") if m else []
    refs = [_ref("/".join(words[:n])) for n in range(1, min(len(words), 6) + 1)] if words else []
    return f"https://{host}/{'/'.join(repo)}.git", repo[-1], refs


def _ref(ref):
    if not re.fullmatch(r"\w[\w./+@#=,-]{0,199}", ref) or ".." in ref:      # no options, no refspecs
        raise RepoError("That doesn't look like the name of a branch, tag or commit.")
    return ref


# ---------------------------------------------------------------- downloading

def _megabytes(folder):
    return int(subprocess.run(["du", "-sk", folder], capture_output=True, text=True).stdout.split()[0]) / 1024


def _git(folder, deadline, name, *args):
    """Run git in folder/repo within the limits. Returns "" if it worked, else what it complained about."""
    def check():
        if time.monotonic() > deadline:
            raise RepoError(f"{name} took more than {SECONDS} seconds to download, so I stopped.")
        # the second part stops a listing of millions of files: at 4 KB each on disk, it is already too long
        if _megabytes(folder) > MEGABYTES or (folder / "tree").stat().st_size > MEGABYTES * 256 * 10:
            raise RepoError(f"{name} is too big for me. I stop at {MEGABYTES} megabytes.")

    with open(folder / "log", "wb") as log, open(folder / "tree", "wb") as out:
        p = subprocess.Popen([*GIT, *args], cwd=folder / "repo", env=ENV | {"HOME": str(folder)},     # HOME hides ~/.netrc
                             stdin=subprocess.DEVNULL, stdout=out, stderr=log, start_new_session=True)
        try:
            while p.returncode is None:
                try:
                    p.wait(0.2)
                except subprocess.TimeoutExpired:
                    pass
                check()
        except BaseException:
            if p.returncode is None:
                try:
                    os.killpg(p.pid, signal.SIGKILL)    # git's helpers too
                except (ProcessLookupError, PermissionError):   # macOS says "not permitted" of one that just ended
                    pass
                p.wait()
            raise
    return "" if p.returncode == 0 else (folder / "log").read_text(errors="replace") or "failed"


def _download(url, name, refs):
    """One commit of a public repo, in a fresh private temp folder: (the repo's folder inside it, the ref that worked)."""
    deadline = time.monotonic() + SECONDS
    folder = Path(tempfile.mkdtemp(prefix=PREFIX)).resolve()
    try:
        (folder / "owner").write_text(str(os.getpid()))
        (folder / "repo").mkdir()
        run = lambda *args: _git(folder, deadline, name, *args)
        wrong = run("init", "-q", "--template=")
        for ref in refs or ["HEAD"]:
            wrong = wrong or run("fetch", "-q", "--depth=1", "--no-tags", "--no-recurse-submodules", url, ref)
            missing = re.search(r"couldn't find remote ref|not our ref|unadvertised object|invalid refspec", wrong)
            if not missing:
                break
            wrong = ""
        else:
            if not refs:
                raise RepoError(f"{name} is empty.")
            raise RepoError(f"I couldn't find {_say(refs[0], 'that branch')} in {name}."
                            + (" For a commit, I need its full hash." if re.fullmatch(r"[0-9a-f]{6,39}", refs[0]) else ""))
        if re.search(r"could not read Username|Authentication failed|not found|error: 40[134]", wrong):
            raise RepoError(f"I couldn't open {name}. Check the link, or if it's private, save a local folder of it "
                            "in repos.json.")
        if re.search(r"Could not resolve|Failed to connect|Couldn't connect|timed out", wrong):
            raise RepoError(f"I couldn't reach {url.split('/')[2]}. Check the internet connection.")
        # Add up the files before writing any: a tiny download can unpack into something enormous.
        wrong = wrong or run("ls-tree", "-r", "--format=%(objectsize)", "FETCH_HEAD")
        if not wrong:
            total = 0
            with open(folder / "tree") as sizes:
                for size in sizes:
                    total += max(4096, int(size) if size.strip().isdigit() else 0)     # a small file still takes a block
                    if total > MEGABYTES << 20:
                        raise RepoError(f"{name} is too big for me. I stop at {MEGABYTES} megabytes.")
            wrong = run("checkout", "-q", "--detach", "FETCH_HEAD")
        if wrong:
            raise RepoError(f"I couldn't download {name}.")
        _downloads[folder / "repo"] = folder
        return folder / "repo", ref if refs else ""
    except BaseException:
        _remove(folder)
        raise


def _remove(folder):
    for _ in range(20):     # a helper that was just killed may still be finishing a write
        shutil.rmtree(folder, ignore_errors=True)
        if not folder.exists():
            return
        time.sleep(0.1)


def _sweep():
    """Delete what a crashed run left behind: a real folder of this user's, marked by a process that has ended."""
    for folder in Path(tempfile.gettempdir()).resolve().glob(PREFIX + "*"):
        try:
            info = folder.lstat()
            if stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid():
                os.kill(int((folder / "owner").read_text()), 0)     # only asks whether it is running
        except ProcessLookupError:
            _remove(folder)
        except (OSError, ValueError, OverflowError):
            pass


# ---------------------------------------------------------------- opening and closing

def _open(spec, ref):
    """(the Repo, what to remember it by)"""
    if not all(v is None or isinstance(v, str) for v in (spec, ref)):
        raise RepoError("The repo and the branch must be given as text.")
    spec, ref, known = (spec or "").strip(), (ref or "").strip(), _load()
    if not spec:
        spec, before = _last(known)
        ref = ref or before
    names = [n for n in known if n == spec] or [n for n in known if _plain(spec) and _plain(spec) in
                                                (_plain(n), _plain(known[n].get("name") or n))]
    if len(names) > 1:
        raise RepoError(f"{_and(names)} sound the same to me. Use the exact name.")
    if names:
        entry = known[names[0]]
        name, path = str(entry.get("name") or names[0]), entry.get("path")
        if ref:
            raise RepoError(f"I can only pick a branch for a link. {name} is a saved folder, and I read it as it is.")
        path = HERE / Path(path).expanduser() if isinstance(path, str) and path else None
        if not path or not path.is_dir():
            raise RepoError(f"The folder saved for {name} isn't there. Check repos.json.")
        if not (path / ".git").exists():
            raise RepoError(f"The folder saved for {name} isn't a git repo.")
        return _repo(path, name, entry.get("adapter")), {"spec": names[0], "ref": ""}
    if not re.search(r"[/:@\\]", spec):
        raise RepoError(f"I couldn't find a repo called {_say(spec, 'that')}. {_known(known)}")
    url, name, refs = parse_link(spec)
    refs = [_ref(ref)] if ref else refs
    path, ref = _download(url, name, refs)
    try:
        repo = _repo(path, name, None)
    except BaseException:
        _remove(_downloads.pop(path))
        raise
    return repo, {"spec": url, "ref": ref}


def _repo(path, name, adapter):
    try:
        return lookup.Repo(path, name=name, adapter=adapter)
    except Exception as e:
        raise RepoError(f"I couldn't read {name}.") from e


def open_repo(spec=None, ref=None):
    """A Repo from a saved name or a link to a public repo; the last one used if None. Blocks for up to a minute."""
    try:
        repo, used = _open(spec, ref)
    except RepoError:
        raise
    except Exception as e:      # no git, a full disk, odd characters
        raise RepoError("Something went wrong while opening that repo.") from e
    try:
        LAST.write_text(json.dumps(used))
    except OSError:
        pass        # only a convenience
    return repo


def close_repo(repo):
    """Delete a repo that this process downloaded. What is deleted comes from our own list, never from the repo."""
    folder = _downloads.pop(Path(repo.path).resolve(), None) if repo is not None else None
    if folder:
        _remove(folder)


_sweep()
atexit.register(lambda: [_remove(f) for f in _downloads.values()])

if __name__ == "__main__":
    start = time.monotonic()
    try:
        repo, _ = _open(*(sys.argv[1:3] + [None, None])[:2])       # not remembered: this is only a check
    except RepoError as e:
        sys.exit(str(e))
    print(f"{repo.name}, commit {repo.commit or 'none'}, {_megabytes(repo.path):.1f} MB, {time.monotonic() - start:.1f} s")
    close_repo(repo)
