"""Checks the commands in cli.py and jarvis. Free and quick: a small server here stands in for OpenRouter, and everything
that is saved goes into a temporary folder.   .venv/bin/python test_cli.py"""
import contextlib, getpass, io, json, shutil, sqlite3, stat, subprocess, tempfile, threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import brain, call, cli, repos, server

HERE = Path(__file__).resolve().parent
MEET = "https://meet.google.com/abc-defg-hij"


class Fake(BaseHTTPRequestHandler):
    """OpenRouter's /key, and whatever has port 8787."""
    page = "<title>Something else</title>"

    def do_GET(self):
        known = {"Bearer good": (200, 5), "Bearer poor": (200, 0), "Bearer busy": (503, 0)}
        status, left = (200, 0) if self.path == "/" else known.get(self.headers["Authorization"], (401, 0))
        self.send_response(status)
        self.end_headers()
        self.wfile.write((self.page if self.path == "/" else json.dumps({"data": {"limit_remaining": left}})).encode())

    def log_message(self, *_):
        pass


def run(*args):
    """(whether it worked, everything it said)"""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        try:
            worked, why = cli.main(*args) is not False, ""
        except SystemExit as e:
            worked, why = False, str(e.code)
        except repos.RepoError as e:  # the last lines of cli.py print these as they are
            worked, why = False, str(e)
    return worked, out.getvalue() + why


def fails(*args, saying):
    worked, said = run(*args)
    assert not worked and saying in said, (args, said)
    assert said.strip().count("\n") <= 1, f"too much to read: {said}"


def works(*args, saying):
    worked, said = run(*args)
    assert worked and saying in said, (args, said)


def git_repo(path):
    path.mkdir()
    (path / "README.md").write_text("# Hello\n")
    for args in ["init", "-q"], ["add", "."]:
        subprocess.run(["git", *args], cwd=path, check=True)
    return path


def key(value):
    cli.env_line("OPENROUTER_KEY", value)


def words():
    works("help", saying="./jarvis setup")
    works("--help", saying="./jarvis setup")
    fails("dance", saying='no command "dance"')
    fails("start", "now", saying="./jarvis    ")
    fails("add", saying="./jarvis add FOLDER")
    fails("check", "x", saying="./jarvis check")
    fails("call", saying="./jarvis call LINK")
    fails("call", "https://example.com", saying="not a Google Meet link")
    fails("ask", "what", "is", "this", saying="in quotes")
    for command in cli.COMMANDS:  # each has a line in the help to show when it is used wrongly
        fails(command, "1", "2", "3", saying="./jarvis")


def env(tmp):
    file = tmp / ".env"
    file.write_text("OPENROUTER_KEY=old\nSUBHI_VOICE=af_sky")  # made by hand: readable by all, and no newline at the end
    file.chmod(0o644)
    key("new")
    assert file.read_text() == "SUBHI_VOICE=af_sky\nOPENROUTER_KEY=new\n"
    assert stat.S_IMODE(file.stat().st_mode) == 0o600
    file.unlink()
    key("good")
    assert file.read_text() == "OPENROUTER_KEY=good\n" and stat.S_IMODE(file.stat().st_mode) == 0o600


def models(tmp, address):
    for value, saying in ("bad", "doesn't accept the key"), ("poor", "no credit"), ("sk-…", "characters"), ("busy", "503"):
        key(value)
        fails("ask", "what is this?", saying=saying)
    (tmp / ".env").unlink()
    fails("ask", "what is this?", saying="OPENROUTER_KEY")
    key("good")
    assert "$5.00 left" in cli.model()
    brain.SERVER = brain.OPENROUTER = "http://127.0.0.1:1"  # nothing listens there
    fails("ask", "what is this?", saying="internet connection")
    brain.SERVER = brain.OPENROUTER = address


def asking_for_the_key():
    """Setup asks again until a key works, and Return gives up."""
    typed, usual = iter(["bad", "good", "never read"]), getpass.getpass
    getpass.getpass = lambda _: next(typed)
    with contextlib.redirect_stdout(io.StringIO()) as out:
        cli.ask_for_key()
        assert brain.setting("OPENROUTER_KEY") == "good" and next(typed) == "never read"
        getpass.getpass = lambda _: ""
        cli.ask_for_key()
    getpass.getpass = usual
    assert brain.setting("OPENROUTER_KEY") == "good" and "doesn't accept" in out.getvalue()


def saving(tmp):
    works("list", saying="None saved yet")
    fails("ask", "what is this?", saying="None are saved yet")
    one = git_repo(tmp / "my app")
    works("add", str(one), saying="Saved my app: 1 file")
    works("add", str(one), "other", saying="Saved other")
    fails("add", str(one), saying="already saved")
    fails("add", str(one), "My-App", saying="already saved")  # the same when spoken
    fails("add", str(tmp / "nowhere"), saying="no folder")
    fails("add", str(tmp), saying="not a git repo")
    fails("add", "https://github.com/pallets/click", saying="use its link")
    works("list", saying=str(one))
    fails("remove", "nope", saying="./jarvis list")
    works("remove", "other", saying="Forgot other")
    assert repos.saved() == ["my app"] and (one / "README.md").exists()
    fails("ask", "nope", "what?", saying="I know my app")
    fails("call", MEET, "nope", saying="I know my app")
    shutil.rmtree(one)
    fails("ask", "my app", "what?", saying="isn't there")
    repos.SAVED.write_text("{oops")
    for args in ["list"], ["remove", "x"], ["add", str(git_repo(tmp / "two"))], ["ask", "what is this?"]:
        fails(*args, saying="repos.json")
    assert repos.SAVED.read_text() == "{oops"  # not written over: the Host may want to repair it
    repos.SAVED.unlink()


def account(tmp):
    repos.SAVED.write_text(json.dumps({"two": str(tmp / "two")}))
    fails("call", MEET, "two", saying="./jarvis signin")
    folder = tmp / "profile/Default/Network"
    folder.mkdir(parents=True)
    with contextlib.closing(sqlite3.connect(folder / "Cookies")) as db:
        db.execute("create table cookies (name, host_key)")
        db.commit()
        assert not cli.signed_in()
        db.execute("insert into cookies values ('SID', '.google.com')")
        db.commit()
    assert cli.signed_in()


def port():
    fails("start", saying="taken by another program")
    Fake.page = "<title>Jarvis</title>"
    fails("start", saying="already running")


def script(tmp):
    """The jarvis script, with a stand-in for its Python that only repeats what it was given."""
    home = tmp / "a folder"
    home.mkdir()
    shutil.copy(HERE / "jarvis", home)
    (tmp / "link").symlink_to(home / "jarvis")
    sh = lambda *args: subprocess.run([tmp / "link", *args], cwd="/", capture_output=True, text=True)
    done = sh("list")
    assert done.returncode == 1 and done.stderr == "Not set up yet. Run: ./jarvis setup\n", done
    python = home / ".venv/bin/python"
    python.parent.mkdir(parents=True)
    python.write_text('#!/bin/bash\nprintf "%s|" "$PWD" "$@"\nexit 3\n')
    python.chmod(0o755)
    done = sh("ask", "two words")
    assert (done.returncode, done.stdout) == (3, f"/|{home}/cli.py|ask|two words|"), done


with tempfile.TemporaryDirectory() as folder, HTTPServer(("127.0.0.1", 0), Fake) as web:
    tmp = Path(folder).resolve()
    threading.Thread(target=web.serve_forever, daemon=True).start()
    address = f"http://127.0.0.1:{web.server_port}"
    brain.HERE, call.PROFILE, repos.SAVED, repos.LAST = tmp, tmp / "profile", tmp / "repos.json", tmp / "last_repo.json"
    brain.SERVER = brain.OPENROUTER = address
    server.PORT = web.server_port
    words()
    env(tmp)
    models(tmp, address)
    asking_for_the_key()
    saving(tmp)
    account(tmp)
    port()
    script(tmp)
    web.shutdown()
print("all commands behave")
