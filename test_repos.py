"""Checks how repos are opened, offline apart from one small real download at the end.  .venv/bin/python test_repos.py

Works in a temp folder of its own: the real repos.json, the last-used file and other downloads are not touched, and
repos.py is not able to delete anything outside that folder while this runs."""
import json, os, shutil, stat, subprocess, tempfile, time
from pathlib import Path
from types import SimpleNamespace

SCRATCH = Path(tempfile.mkdtemp(prefix="test-repos-")).resolve()
TMP = SCRATCH / "tmp"
TMP.mkdir()
tempfile.tempdir = str(TMP)     # before importing repos, which clears up its temp folder on import
strays = []


def rmtree(folder, **how):
    if Path(folder).parent != TMP or Path(folder).is_symlink():
        strays.append(folder)
        raise AssertionError(f"tried to delete {folder}")
    shutil.rmtree(folder, **how)


import repos

repos.shutil = SimpleNamespace(rmtree=rmtree)
REAL = {p: p.read_bytes() if p.exists() else None for p in (repos.SAVED, repos.LAST)}
repos.SAVED, repos.LAST = SCRATCH / "repos.json", SCRATCH / "last_repo.json"
REPO = getattr(repos.lookup, "Repo", None)


def stand_in(path, name=None, adapter=None):
    return SimpleNamespace(path=Path(path), name=name, adapter=adapter, commit="")


repos.lookup.Repo = stand_in
downloads = lambda: list(TMP.glob("jarvis-repo-*"))


def fails(run, *words):
    """run() must raise a RepoError that can be spoken: short, one line, nothing secret, no git output."""
    try:
        run()
    except repos.RepoError as e:
        said = str(e)
        assert len(said) < 160 and "\n" not in said and "fatal" not in said and "hunter2" not in said, said
        assert all(w in said for w in words), (words, said)
        return said
    raise AssertionError(f"no RepoError, expected {words}")


def test_links():
    for link, refs in {
        "https://github.com/owner/repo": [], "github.com/owner/repo": [], "http://www.github.com/owner/repo.git": [],
        "  HTTPS://GitHub.com/owner/repo/ ": [], "github.com/owner/repo.git/": [], "github.com//owner//repo": [],
        "https://github.com/owner/repo?tab=readme-ov-file#install": [], "https://github.com/owner/repo/issues/3": [],
        "https://github.com/owner/repo/tree/main": ["main"], "https://github.com/owner/repo/tree/main/?x=1": ["main"],
        "https://github.com/owner/repo/tree/feat/x": ["feat", "feat/x"],
        "https://github.com/owner/repo/blob/main/a/b.py#L3-L9": ["main", "main/a", "main/a/b.py"],
        "https://github.com/owner/repo/commit/" + "a" * 40: ["a" * 40],
        "https://github.com/owner/repo/releases/tag/v1.0": ["v1.0"], "https://github.com/owner/repo/tree/fix%233": ["fix#3"],
    }.items():
        assert repos.parse_link(link) == ("https://github.com/owner/repo.git", "repo", refs), (link, repos.parse_link(link))
    for link, want in {
        "gitlab.com/a/b/c/-/tree/dev": ("https://gitlab.com/a/b/c.git", "c", ["dev"]),
        "gitlab.com/a/b/c": ("https://gitlab.com/a/b/c.git", "c", []),
        "gitlab.com/a/b/tree/dev": ("https://gitlab.com/a/b.git", "b", ["dev"]),
        "https://bitbucket.org/a/b/src/main/": ("https://bitbucket.org/a/b.git", "b", ["main"]),
        "https://codeberg.org/a/b.c/src/branch/main/x": ("https://codeberg.org/a/b.c.git", "b.c", ["main", "main/x"]),
        "github.com/a/.github": ("https://github.com/a/.github.git", ".github", []),
    }.items():
        assert repos.parse_link(link) == want, (link, repos.parse_link(link))
    # the fourth has a Cyrillic letter in it
    for link in """https://github.com.evil.com/a/b https://evil.com/github.com/a/b https://githud.com/a/b https://g\u0456thub.com/a/b
        https://github.com./a/b https://github.com:443/a/b https://me:hunter2@github.com/a/b https://hunter2@github.com/a/b
        https://github.com@evil.com/a/b https://github.com\\@evil.com/a/b https://github.com%2f@evil.com/a/b https://evil.com#github.com/a/b
        https://evil.com?github.com/a/b ssh://git@github.com/a/b git@github.com:a/b.git git://github.com/a/b file:///etc/passwd
        file://github.com/a/b ftp://github.com/a/b ext::sh -c id ext::sh%20-c%20id/a/b https::https://github.com/a/b
        --upload-pack=x/a/b -github.com/a/b /etc/passwd ../../etc ~/projects/x https://localhost/a/b https://127.0.0.1/a/b
        https://gist.github.com/a/b https://github.com/ https://github.com/a https://github.com/a/.git https://github.com/a/..
        https://github.com/../b https://github.com/-a/b https://github.com/a/--upload-pack=x https://github.com/a/b%0ac
        https://github.com/a/b;id https://github.com/a/$(id) https://github.com/a/b/tree/--upload-pack=x
        https://github.com/a/b/tree/%2dx https://github.com/a/b/tree/a:b https://github.com/a/b/tree/+a https://github.com/a/b/tree/a..b
        https://github.com/a/b/tree/%5Ea https://github.com/a/b/tree/a*""".split():
        fails(lambda: repos.parse_link(link))
    for link in ("https://github.com/a/b c", "https://github.com/a/b\nhttps://evil.com", "https://github.com\n/a/b", "", "https://", "x"):
        fails(lambda: repos.parse_link(link))
    fails(lambda: repos.open_repo("https://me:hunter2@github.com/a/b"), "GitHub")
    for ref in ("-x", "--upload-pack=x", "a:b", "+a", "a b", "a..b", "^a", "a\nb", "a" * 300, "@{-1}", "a^{}"):
        fails(lambda: repos.open_repo("github.com/a/b", ref), "branch, tag or commit")
    assert not downloads()


def git(folder, *args, **how):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=folder,
                          capture_output=True, text=True, check=True, env=os.environ | {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}, **how).stdout.strip()


def make(name):
    folder = SCRATCH / name
    folder.mkdir(parents=True)
    git(folder, "init", "-q", "-b", "main")
    (folder / "a.py").write_text("x = 1\n")
    git(folder, "add", ".")
    git(folder, "commit", "-qm", "one")
    return folder


def test_saved():
    fails(lambda: repos.open_repo(), "None are saved")
    assert repos.saved() == []
    mine = make("my project")
    (SCRATCH / "plain").mkdir()
    write = lambda d: repos.SAVED.write_text(json.dumps(d))
    write({"trace-weave": {"path": str(mine), "adapter": "traceweave", "name": "The Weave"}})
    assert repos.open_repo().name == "The Weave"    # the only one saved
    write({"trace-weave": {"path": str(mine), "adapter": "traceweave", "name": "The Weave"}, "Other_App": str(mine),
           "gone": "/no/such/folder", "plain": str(SCRATCH / "plain"), "odd": {"name": "Odd"}, "a-b": str(mine), "ab": str(mine)})
    assert repos.saved()[:2] == ["trace-weave", "Other_App"]
    for spec in ("trace-weave", "TraceWeave", " trace weave ", "TRACE_WEAVE", "the weave"):
        repo = repos.open_repo(spec)
        assert (repo.path, repo.name, repo.adapter) == (mine, "The Weave", "traceweave")
    assert repos.open_repo("other app").adapter is None
    assert repos.open_repo().name == repos.open_repo("", "").name == "Other_App"      # the last one used
    assert repos.open_repo("ab").name == "ab"
    fails(lambda: repos.open_repo("A B"), "a-b and ab")
    fails(lambda: repos.open_repo("payments"), "I couldn't find a repo called payments. I know trace-weave, Other_App")
    fails(lambda: repos.open_repo("ghp_hunter2" + "x" * 30), "called that")
    fails(lambda: repos.open_repo("other app", "main"), "only pick a branch for a link", "Other_App")
    fails(lambda: repos.open_repo("gone"), "isn't there")
    fails(lambda: repos.open_repo("odd"), "isn't there")
    fails(lambda: repos.open_repo("plain"), "isn't a git repo")
    fails(lambda: repos.open_repo(str(mine)))       # a request can't name a folder, only what is saved
    fails(lambda: repos.open_repo(7), "text")
    assert repos.open_repo().name == "ab"           # failures are not remembered
    for bad in ("{", "[]", '{"a": 3}'):
        repos.SAVED.write_text(bad)
        fails(repos.saved, "repos.json")

    write({"mine": str(mine)})
    before = sorted(mine.rglob("*"))
    repos.close_repo(repos.open_repo("mine"))
    repos.close_repo(None)
    (TMP / "jarvis-repo-imposter/repo").mkdir(parents=True)      # the right name, but not downloaded by this process
    for path in (mine, mine / ".git", mine.parent, TMP / "jarvis-repo-imposter/repo"):
        repos.close_repo(stand_in(path))
    assert sorted(mine.rglob("*")) == before and (TMP / "jarvis-repo-imposter/repo").exists()
    shutil.rmtree(TMP / "jarvis-repo-imposter")


def test_download():
    """The real git, with github.com pointed at a folder on this disk."""
    src = make("web/owner/repo.git")
    first = git(src, "rev-parse", "HEAD")
    pwned = SCRATCH / "pwned"
    (src / ".gitattributes").write_text("* filter=evil\n*.bin filter=lfs\n")
    (src / "big.bin").write_text("version https://git-lfs.github.com/spec/v1\n")
    os.symlink("/etc/passwd", src / "link")
    os.symlink("/", src / "root")
    (src / ".gitmodules").write_text('[submodule "s"]\n\tpath = s\n\turl = https://github.com/owner/other\n')
    git(src, "add", ".gitattributes", "big.bin", "link", "root", ".gitmodules")
    git(src, "update-index", "--add", "--cacheinfo", f"160000,{first},s")
    git(src, "commit", "-qm", "two")
    git(src, "tag", "v1")
    git(src, "branch", "feat/x", first)
    # settings like the Host's own, which must be ignored
    home = SCRATCH / "home"
    (home / "hooks").mkdir(parents=True)
    (home / "hooks/post-checkout").write_text(f"#!/bin/sh\ntouch '{pwned}'\n")
    (home / "hooks/post-checkout").chmod(0o755)
    (home / ".gitconfig").write_text(f"[init]\n\ttemplateDir = {home}\n[core]\n\thooksPath = {home}/hooks\n"
                                     f"[filter \"evil\"]\n\tsmudge = touch '{pwned}'\n[credential]\n\thelper = \"!touch '{pwned}'\"\n")
    old, real, limit = os.environ["HOME"], dict(repos.ENV), repos.MEGABYTES
    try:
        os.environ["HOME"] = str(home)
        repos.ENV |= {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": f"url.file://{SCRATCH}/web/.insteadOf",
                      "GIT_CONFIG_VALUE_0": "https://github.com/"}
        fails(lambda: repos.open_repo("github.com/owner/repo"), "couldn't download")     # only https is allowed
        assert not downloads()
        repos.ENV["GIT_ALLOW_PROTOCOL"] = "file"
        repo = repos.open_repo("github.com/owner/repo")
        folder, = downloads()
        assert repo.path == folder / "repo" and stat.S_IMODE(folder.stat().st_mode) == 0o700
        for link in ("link", "root"):
            assert (repo.path / link).is_file() and not (repo.path / link).is_symlink()
        assert (repo.path / "link").read_text() == "/etc/passwd" and (repo.path / "big.bin").stat().st_size < 100
        assert not list((repo.path / "s").glob("*")) and not list((repo.path / ".git").glob("hooks/*"))
        assert git(repo.path, "rev-list", "--count", "HEAD") == "1" and not git(repo.path, "tag")
        assert not pwned.exists(), "the Host's git settings were used"
        assert json.loads(repos.LAST.read_text()) == {"spec": "https://github.com/owner/repo.git", "ref": ""}

        (repo.path / "outside").symlink_to(SCRATCH / "my project")      # deleting must not follow links
        repos.close_repo(repo)
        assert not downloads() and (SCRATCH / "my project/a.py").exists()
        repos.close_repo(repo)      # twice is harmless

        for link, ref, two in (("github.com/owner/repo/tree/feat/x/docs", None, False), ("github.com/owner/repo", "feat/x", False),
                               ("github.com/owner/repo", first, False), ("github.com/owner/repo/blob/main/a.py", None, True),
                               ("github.com/owner/repo/tree/main?token=hunter2", "v1", True)):
            repo = repos.open_repo(link, ref)
            assert (repo.path / ".gitattributes").exists() == two and (repo.path / "a.py").exists(), (link, ref)
            repos.close_repo(repo)
        assert json.loads(repos.LAST.read_text()) == {"spec": "https://github.com/owner/repo.git", "ref": "v1"}
        repos.close_repo(repos.open_repo())     # the last one used, at the same tag

        fails(lambda: repos.open_repo("github.com/owner/repo/tree/nope"), "couldn't find nope in repo")
        fails(lambda: repos.open_repo("github.com/owner/repo", first[:7]), "full hash")
        (SCRATCH / "web/owner/empty.git").mkdir()
        git(SCRATCH / "web/owner/empty.git", "init", "-q")
        fails(lambda: repos.open_repo("github.com/owner/empty"), "empty is empty")
        repos.lookup.Repo = lambda *a, **k: 1 / 0
        fails(lambda: repos.open_repo("github.com/owner/repo"), "couldn't read repo")
        repos.lookup.Repo = stand_in

        # small downloads that would unpack into 30 MB, and into nine million files
        repos.MEGABYTES = 20
        big = make("web/owner/big.git")
        for i in range(3):
            (big / f"{i}.txt").write_bytes(bytes([i]) * 10_000_000)
        git(big, "add", ".")
        git(big, "commit", "-qm", "big")
        fails(lambda: repos.open_repo("github.com/owner/big"), "big is too big")
        kind, tree = "100644 blob", git(big, "hash-object", "-w", "a.py")
        for _ in range(7):
            tree, kind = git(big, "mktree", input="".join(f"{kind} {tree}\tf{i}\n" for i in range(10))), "040000 tree"
        git(big, "update-ref", "refs/heads/many", git(big, "commit-tree", tree, "-m", "many"))
        fails(lambda: repos.open_repo("github.com/owner/big", "many"), "big is too big")
        assert not downloads() and not pwned.exists()
    finally:
        os.environ["HOME"], repos.MEGABYTES = old, limit
        repos.ENV.clear()
        repos.ENV.update(real)


def test_limits():
    """A stand-in git that never finishes, with a helper process, as the real one has."""
    bin, pids = SCRATCH / "bin", SCRATCH / "pids"
    bin.mkdir()
    path, limits = repos.ENV["PATH"], (repos.SECONDS, repos.MEGABYTES)

    def fake(script):
        (bin / "git").write_text(f"#!/bin/sh\necho $$ >> '{pids}'\n{script}\n")
        (bin / "git").chmod(0o755)

    def all_gone():
        time.sleep(0.2)
        ran = pids.read_text().split()
        assert not subprocess.run(["ps", "-o", "pid=", "-p", ",".join(ran)], capture_output=True, text=True).stdout.strip(), ran
        assert not downloads()
        pids.unlink()
        return len(ran)

    try:
        repos.ENV["PATH"], repos.SECONDS = f"{bin}:{path}", 1
        fake(f"sleep 30 & echo $! >> '{pids}'; wait")
        start = time.monotonic()
        fails(lambda: repos.open_repo("github.com/a/b"), "more than 1 seconds")
        assert time.monotonic() - start < 3 and all_gone() == 2
        repos.SECONDS, repos.MEGABYTES = 20, 10
        fake(f"(for i in $(seq 60); do head -c 1000000 /dev/zero >> ../filler; sleep 0.03; done; sleep 30) & echo $! >> '{pids}'; wait")
        fails(lambda: repos.open_repo("github.com/a/b"), "too big")
        assert all_gone() == 2
        for says, words in {"fatal: could not read Username for 'https://github.com': terminal prompts disabled": "local folder",
                            "remote: Repository not found.": "private", "fatal: Could not resolve host: github.com": "internet",
                            "fatal: https://me:hunter2@github.com broke": "couldn't download b."}.items():
            fake(f'case "$*" in *fetch*) echo "{says}" >&2; exit 128;; esac')
            fails(lambda: repos.open_repo("github.com/a/b"), words)
            all_gone()
        repos.ENV["PATH"] = "/nowhere"
        fails(lambda: repos.open_repo("github.com/a/b"), "went wrong")
        assert not downloads()
    finally:
        repos.ENV["PATH"], (repos.SECONDS, repos.MEGABYTES) = path, limits


def test_leftovers():
    ended = subprocess.Popen(["true"])
    ended.wait()
    (SCRATCH / "keep").mkdir()
    (SCRATCH / "keep/owner").write_text(str(ended.pid))
    for name, owner in {"jarvis-repo-ended": ended.pid, "jarvis-repo-running": os.getpid(), "jarvis-repo-odd": "x", "other": ended.pid}.items():
        (TMP / name / "repo").mkdir(parents=True)
        (TMP / name / "owner").write_text(str(owner))
    (TMP / "jarvis-repo-unmarked").mkdir()
    (TMP / "jarvis-repo-link").symlink_to(SCRATCH / "keep")
    repos._sweep()
    assert sorted(p.name for p in TMP.iterdir()) == ["jarvis-repo-link", "jarvis-repo-odd", "jarvis-repo-running", "jarvis-repo-unmarked", "other"]
    assert (SCRATCH / "keep/owner").exists()
    (TMP / "jarvis-repo-link").unlink()
    for p in list(TMP.iterdir()):
        shutil.rmtree(p)


def test_real():
    if REPO:
        repos.lookup.Repo = REPO
    start = time.monotonic()
    try:
        repo = repos.open_repo("https://github.com/sankalp-happy/switchboard")
    except repos.RepoError as e:
        if "internet" in str(e):
            return print("SKIPPED the real download: offline")
        raise
    took = time.monotonic() - start
    assert repo.name == "switchboard" and list(Path(repo.path).glob("README*")), repo.path
    print(f"real download: {repo.name} {repo.commit or git(repo.path, 'rev-parse', '--short', 'HEAD')}, "
          f"{repos._megabytes(repo.path):.1f} MB, {took:.1f} s, with {'the real' if REPO else 'a stand-in'} lookup.Repo")
    repos.close_repo(repo)
    print("private or missing:", fails(lambda: repos.open_repo("https://github.com/sankalp-happy/no-such-repo-here"), "private"))
    assert not downloads()


if __name__ == "__main__":
    start = time.monotonic()
    try:
        for test in (test_links, test_saved, test_download, test_limits, test_leftovers, test_real):
            test()
            print("ok", test.__name__)
        assert not strays, strays
        assert all((p.read_bytes() if p.exists() else None) == was for p, was in REAL.items()), "the real saved repos changed"
    finally:
        shutil.rmtree(SCRATCH, ignore_errors=True)
    print(f"all ok in {time.monotonic() - start:.0f} s")
