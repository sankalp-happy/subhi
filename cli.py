"""Subhi, an AI that answers questions about a repo in your Google Meet calls.

  ./subhi setup                    get everything ready. Safe to run again
  ./subhi                          start the service, and open its page
  ./subhi check                    see what works and what doesn't
  ./subhi ask [REPO] [QUESTION]    try it without a call. --aloud to hear it
  ./subhi add FOLDER [NAME]        save one of your own repos
  ./subhi call LINK [REPO]         join a call without the service
  ./subhi signin                   sign in to Subhi's Google account

REPO is a saved name or a link to a public repo. Left out, it is the last one used."""
import asyncio, getpass, json, os, platform, shutil, signal, sqlite3, subprocess, sys, tempfile, time, wave, webbrowser
from pathlib import Path

import httpx

import brain, call, lookup, repos, server, voice


def env_line(name, value):
    old = brain.HERE / ".env"
    text = old.read_text() if old.exists() else ""
    with os.fdopen(os.open(old, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "w") as f:
        f.write("\n" * (text[-1:] not in ("", "\n")) + f"{name}={value}\n")


def signed_in():
    """Whether the browser holds a Google session. Only the names of its cookies are looked at."""
    for cookies in call.PROFILE.glob("Default/**/Cookies"):
        try:
            with sqlite3.connect(f"file:{cookies}?immutable=1", uri=True) as db:
                return bool(db.execute("select 1 from cookies where name = 'SID' and host_key = '.google.com'").fetchone())
        except sqlite3.Error:
            pass
    return False


# ---------------------------------------------------------------- check

def mac():
    version = platform.mac_ver()[0]
    assert int(version.split(".")[0]) >= 26, f"macOS {version} is too old: transcribing on the Mac needs 26 or later"
    return f"macOS {version}"


def model():
    with httpx.Client(headers={"Authorization": f"Bearer {brain.key()}"}, timeout=10) as http:
        if brain.SERVER != brain.OPENROUTER:
            http.get(f"{brain.SERVER}/models").raise_for_status()
            return f"{brain.MODEL} at {brain.SERVER}"
        reply = http.get(f"{brain.SERVER}/key")
        assert reply.status_code == 200, "OpenRouter doesn't accept the key in .env"
        left = reply.json()["data"].get("limit_remaining")
        assert left is None or left > 0.01, "the OpenRouter key has no credit left"
        return brain.MODEL + (f", ${left:.2f} left on the key" if left is not None else "")


def speaking():
    t = time.monotonic()
    asyncio.run(voice.speech("Hi, I'm Subhi."))
    took = time.monotonic() - t
    t = time.monotonic()
    asyncio.run(voice.speech("I can answer questions about your project."))
    return f"{voice.VOICE}, {time.monotonic() - t:.1f} s for a sentence, once loaded in {took:.0f} s"


def hearing():
    exe = call.build_ears()
    with tempfile.TemporaryDirectory() as folder:
        clip = f"{folder}/clip.wav"
        subprocess.run(["say", "-o", clip, "--data-format=LEI16@16000", "Subhi, can you hear me?"], check=True)
        with wave.open(clip) as f:
            sound = f.readframes(f.getnframes()) + bytes(32000)
    lines = subprocess.run([exe, "Subhi"], input=sound, capture_output=True, timeout=60).stdout.splitlines()
    heard = [json.loads(line) for line in lines]
    assert any(brain.NAME.search(t) for h in heard for t in [h["text"], *h["guesses"]]), (
        f"the Mac's own voice asked for Subhi, but what arrived was {[h['text'] for h in heard]}")
    return "caught its name in a test sentence"


def browser():
    with call.sync_playwright() as p:
        assert Path(p.chromium.executable_path).exists(), "Subhi's browser is missing. Run: ./subhi setup"
    return "installed"


def account():
    assert signed_in(), "not signed in. Run: ./subhi signin"
    return "signed in"


def saved_repos():
    names = repos.saved()
    if not names:
        return "none saved yet, so only links to public ones. Save your own with: ./subhi add FOLDER"
    for name in names:
        repos.close_repo(repos._open(name, None)[0])
    return ", ".join(names)


def service():
    try:
        httpx.get(f"http://127.0.0.1:{server.PORT}/", timeout=2)
        return f"running, at http://127.0.0.1:{server.PORT}"
    except httpx.HTTPError:
        return "not running. Start it with: ./subhi"


def phone():
    app = shutil.which("tailscale") or "/Applications/Tailscale.app/Contents/MacOS/Tailscale"
    if not Path(app).exists():
        return "not set up, which is fine if you only use this Mac. See docs/phone.md"
    said = subprocess.run([app, "serve", "status"], capture_output=True, text=True, timeout=10).stdout
    address = next((w for w in said.split() if w.startswith("https://")), None)
    return f"open {address}" if address and str(server.PORT) in said else "Tailscale is there, but not sharing Subhi yet. See docs/phone.md"


def check():
    """Try every part for real. Returns whether a call would work."""
    fine = True
    for name, look in {"Mac": mac, "Model": model, "Voice": speaking, "Hearing": hearing, "Browser": browser,
                       "Google account": account, "Repos": saved_repos, "Service": service, "Phone": phone}.items():
        print(f"  {name:15}", end="", flush=True)
        try:
            print("ok   ", look())
        except (Exception, SystemExit) as e:
            print("WRONG", e or type(e).__name__)
            fine = False
    return fine


# ---------------------------------------------------------------- the rest

def setup():
    if brain.SERVER == brain.OPENROUTER and not brain.setting("OPENROUTER_KEY"):
        print("\nSubhi thinks with a model on OpenRouter. Make a key at https://openrouter.ai/keys, and give it a small limit.")
        if value := getpass.getpass("Paste the key (it stays hidden, and goes into .env): ").strip():
            env_line("OPENROUTER_KEY", value)
    if not signed_in():
        print("\nSubhi needs a Google account of its own to join calls. A browser opens now: sign in there, then quit it with Cmd+Q.")
        input("Press Return when ready. ")
        call.signin()
    print("\nchecking everything. The first time, this downloads the voice (about 400 MB)")
    fine = check()
    print("\nReady. Start with: ./subhi" if fine else "\nFix what is marked WRONG, then run ./subhi setup again.")
    return fine


def add(folder, name=None):
    path = Path(folder).expanduser().resolve()
    try:
        repo = lookup.Repo(path, name or path.name)
    except ValueError as e:
        sys.exit(f"{e}.")
    entries = json.loads(repos.SAVED.read_text()) if repos.SAVED.exists() else {}
    if repo.name in entries:
        sys.exit(f"{repo.name} is already saved. Give another name after the folder.")
    repos.SAVED.write_text(json.dumps(entries | {repo.name: str(path)}, indent=2) + "\n")
    print(f"Saved {repo.name}: {len(repo.readable)} files Subhi can read.")


async def play(text):
    pcm, rate = await voice.speech(text)
    with tempfile.NamedTemporaryFile(suffix=".wav") as f:
        with wave.open(f.name, "wb") as w:
            w.setnchannels(1), w.setsampwidth(2), w.setframerate(rate), w.writeframes(pcm)
        await (await asyncio.create_subprocess_exec("afplay", f.name)).wait()


async def ask(spec, question, aloud):
    """The same Subhi as in a call, typed to. Without a question it goes on until an empty line."""
    try:
        repo = await asyncio.to_thread(repos.open_repo, spec)
    except repos.RepoError as e:
        sys.exit(str(e))
    signal.signal(signal.SIGINT, signal.default_int_handler)  # asyncio's own would wait for the next line to be typed
    begun = 0

    async def speak(text):
        nonlocal begun
        if text != brain.OPENER:
            print(text if begun else f"[{time.monotonic() - asked:.1f} s] {text}", end=" ", flush=True)
            begun = True
        if aloud:
            await play(text)

    async def hush():
        pass

    try:
        async with brain.client() as http:
            subhi = brain.Subhi(http, speak, hush, lambda: 99, lambda *_: None, repo)
            print(f"{repo.name} {repo.commit}" + ("" if question else ". Ask away; an empty line ends it."))
            while text := question or input("\n> ").strip():
                begun, asked = 0, time.monotonic()
                await subhi.on_text(f"Subhi, {text}", True, typed=True)
                if subhi.task:
                    await subhi.task
                print("" if begun else "(silent)")
                if question:
                    break
            print(f"${subhi.spent:.4f}")
    except EOFError:
        print()
    finally:
        repos.close_repo(repo)


def main(command="start", *args):
    aloud, args = "--aloud" in args, [a for a in args if a != "--aloud"]
    if command == "start" and not args:
        asyncio.run(server.serve(show=webbrowser.open))
    elif command == "setup" and not args:
        return setup()
    elif command == "check" and not args:
        return check()
    elif command == "signin" and not args:
        call.signin()
    elif command == "add" and len(args) in (1, 2):
        add(*args)
    elif command == "ask" and len(args) <= 2:
        if len(args) == 1 and " " in args[0] and args[0] not in repos.saved():
            args = [None, *args]  # a question about the last repo
        asyncio.run(ask(*args, *[None] * (2 - len(args)), aloud))
    elif command == "call" and len(args) in (1, 2) and (link := call.meet_link(args[0])):
        asyncio.run(call.by_hand(link, args[1] if len(args) > 1 else None))
    else:
        print(__doc__)
        return command in ("help", "-h", "--help")
    return True


if __name__ == "__main__":
    try:
        sys.exit(not main(*sys.argv[1:]))
    except call.CallError as e:
        sys.exit(e.message)
    except (KeyboardInterrupt, asyncio.CancelledError):
        sys.exit("Stopped.")
