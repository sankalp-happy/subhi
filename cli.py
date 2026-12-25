"""Jarvis, an AI that answers questions about a repo in your Google Meet calls.

  ./jarvis setup                    get everything ready. Safe to run again
  ./jarvis                          start the service, and open its page
  ./jarvis check                    see what works and what doesn't
  ./jarvis ask [REPO] [QUESTION]    try it without a call. --aloud to hear it
  ./jarvis add FOLDER [NAME]        save one of your own repos
  ./jarvis list                     show the saved ones
  ./jarvis remove NAME              forget one. Its folder stays as it is
  ./jarvis call LINK [REPO]         join a call without the service
  ./jarvis signin                   sign in to Jarvis's Google account

REPO is a saved name or a link to a public repo. Left out, it is the last one used."""
import asyncio, getpass, json, os, platform, shutil, signal, sqlite3, subprocess, sys, tempfile, time, wave, webbrowser
from pathlib import Path

try:
    import httpx

    import brain, call, lookup, repos, server, voice
except ModuleNotFoundError as e:  # setup was stopped halfway
    sys.exit(f"Part of Jarvis is missing ({e.name}). Run: ./jarvis setup")


def env_line(name, value):
    """Set one line of .env. The one it replaces has to go, because the first line with a name is the one that counts."""
    env = brain.HERE / ".env"
    lines = env.read_text().splitlines() if env.exists() else []
    lines = [line for line in lines if line.partition("=")[0].strip() != name] + [f"{name}={value}"]
    with os.fdopen(os.open(env, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        os.fchmod(f.fileno(), 0o600)  # it may have been made by hand, open to everyone
        f.write("\n".join(lines) + "\n")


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
    """AssertionError: something for the Host to put right. ConnectionError: it may work in a minute."""
    ours = brain.SERVER == brain.OPENROUTER
    assert brain.key().isascii(), "The key in .env has characters that no key has. Run: ./jarvis setup"
    try:
        reply = httpx.get(f"{brain.SERVER}/{'key' if ours else 'models'}", timeout=10,
                          headers={"Authorization": f"Bearer {brain.key()}"})
    except (httpx.TransportError, httpx.InvalidURL):
        raise ConnectionError("Can't reach OpenRouter. Check the internet connection." if ours else
                              f"Can't reach a model at {brain.SERVER}. Start it, or correct SUBHI_MODEL_URL in .env.") from None
    assert reply.status_code not in (401, 403), (
        "OpenRouter doesn't accept the key in .env. To give another, run: ./jarvis setup" if ours else
        f"{brain.SERVER} wants a key. Put it in .env as SUBHI_MODEL_KEY=...")
    if reply.status_code != 200:
        raise ConnectionError(f"{brain.SERVER} answered with error {reply.status_code}. Try again in a minute.")
    if not ours:
        return f"{brain.MODEL} at {brain.SERVER}"
    left = reply.json()["data"].get("limit_remaining")
    assert left is None or left > 0.01, "The OpenRouter key has no credit left. Raise its limit at https://openrouter.ai/keys"
    return brain.MODEL + (f", ${left:.2f} left on the key" if left is not None else "")


def speaking():
    t = time.monotonic()
    asyncio.run(voice.speech("Hi, I'm Jarvis."))
    took = time.monotonic() - t
    t = time.monotonic()
    asyncio.run(voice.speech("I can answer questions about your project."))
    return f"{voice.VOICE}, {time.monotonic() - t:.1f} s for a sentence, once loaded in {took:.0f} s"


def hearing():
    exe = call.build_ears()
    with tempfile.TemporaryDirectory() as folder:
        clip = f"{folder}/clip.wav"
        subprocess.run(["say", "-o", clip, "--data-format=LEI16@16000", "Jarvis, can you hear me?"], check=True)
        with wave.open(clip) as f:
            sound = f.readframes(f.getnframes()) + bytes(32000)
    lines = subprocess.run([exe, "Jarvis"], input=sound, capture_output=True, timeout=60).stdout.splitlines()
    heard = [json.loads(line) for line in lines]
    assert any(brain.named(h["text"], h["guesses"]) for h in heard), (
        f"the Mac's own voice asked for Jarvis, but what arrived was {[h['text'] for h in heard]}")
    return "caught its name in a test sentence"


def browser():
    with call.sync_playwright() as p:
        assert Path(p.chromium.executable_path).exists(), "Jarvis's browser is missing. Run: ./jarvis setup"
    return "installed"


def account():
    assert signed_in(), "Jarvis isn't signed in to Google. Run: ./jarvis signin"
    return "signed in"


def saved_repos():
    names = repos.saved()
    if not names:
        return "none saved yet, so only links to public ones. Save your own with: ./jarvis add FOLDER"
    for name in names:
        repos.close_repo(repos._open(name, None)[0])
    return ", ".join(names)


def service():
    try:
        page = httpx.get(f"http://127.0.0.1:{server.PORT}/", timeout=2).text
    except httpx.ConnectError:
        return "not running. Start it with: ./jarvis"
    except httpx.HTTPError:
        page = ""
    assert "<title>Jarvis" in page, (f"Port {server.PORT} is taken by another program, or by a Jarvis that is still starting. "
                                    f"See which with: lsof -i :{server.PORT}")
    return f"running, at http://127.0.0.1:{server.PORT}"


def phone():
    app = shutil.which("tailscale") or "/Applications/Tailscale.app/Contents/MacOS/Tailscale"
    if not Path(app).exists():
        return "not set up, which is fine if you only use this Mac. See docs/phone.md"
    said = subprocess.run([app, "serve", "status"], capture_output=True, text=True, timeout=10).stdout
    address = next((w for w in said.split() if w.startswith("https://")), None)
    if address and str(server.PORT) in said:
        return f"open {address}"
    return "Tailscale is there, but not sharing Jarvis yet. See docs/phone.md"


def known(e):
    """What to do about an error that comes from outside our own code, or None."""
    if isinstance(e, subprocess.CalledProcessError) and e.cmd[0] == "swiftc":
        return "Apple's compiler couldn't build ears.swift. Update the Command Line Tools in System Settings, Software Update."
    if type(e).__module__.startswith("huggingface_hub"):
        return "Can't get Jarvis's voice. Check the internet connection, and SUBHI_VOICE in .env if you have set it."


def plain(e):
    lines = str(e).strip().splitlines()
    return known(e) or (lines[0] if lines else type(e).__name__)


def check():
    """Try every part for real. Returns whether a call would work."""
    fine = True
    for name, look in {"Mac": mac, "Model": model, "Voice": speaking, "Hearing": hearing, "Browser": browser,
                       "Google account": account, "Repos": saved_repos, "Service": service, "Phone": phone}.items():
        print(f"  {name:15}", end="", flush=True)
        try:
            print("ok   ", look())
        except (Exception, SystemExit) as e:
            print("WRONG", plain(e))
            fine = False
    return fine


# ---------------------------------------------------------------- the rest

def ask_for_key():
    """Until OpenRouter accepts one, or Return is pressed: check() then says what is wrong."""
    print("\nJarvis thinks with a model on OpenRouter. Make a key at https://openrouter.ai/keys, and give it a small limit.")
    while value := getpass.getpass("Paste the key (it stays hidden, and goes into .env), or press Return to skip: ").strip():
        env_line("OPENROUTER_KEY", value)
        if key_works():
            return


def key_works():
    try:
        model()
    except AssertionError as e:
        print(str(e).partition(". ")[0] + ".")  # without "run setup": this is setup
        return False
    except ConnectionError:
        pass  # can't tell now
    return True


def setup():
    if brain.SERVER == brain.OPENROUTER and not (brain.setting("OPENROUTER_KEY") and key_works()):
        ask_for_key()
    if not signed_in():
        print("\nJarvis needs a Google account of its own to join calls. "
              "A browser opens now: sign in there, then quit it with Cmd+Q.")
        input("Press Return when ready. ")
        call.signin()
    print("\nchecking everything. The first time, this downloads the voice (about 400 MB)")
    fine = check()
    print("\nReady. Start with: ./jarvis" if fine else "\nFix what is marked WRONG, then run ./jarvis setup again.")
    return fine


def add(folder, name=None):
    if "://" in folder:
        sys.exit("A public repo needs no saving: use its link wherever a repo is asked for.\n"
                 "For a private one, clone it and add the folder.")
    path = Path(folder).expanduser().resolve()
    try:
        repo = lookup.Repo(path, name or path.name)
    except ValueError as e:
        sys.exit(f"{e}. Give the top folder of a repo." if path.is_dir() else f"There is no folder {path}")
    # Names that sound the same can't be told apart in a call. This also stops, before writing over it, at a list it can't read
    if repos._plain(repo.name) in map(repos._plain, repos.saved()):
        sys.exit(f"{repo.name} is already saved. Give another name after the folder.")
    entries = json.loads(repos.SAVED.read_text()) if repos.SAVED.exists() else {}
    save(entries | {repo.name: str(path)})
    print(f"Saved {repo.name}: {len(repo.readable)} files Jarvis can read.")


def save(entries):
    repos.SAVED.write_text(json.dumps(entries, indent=2) + "\n")


def show_saved():
    for name, entry in repos._load().items():
        print(f"{name:20} {entry.get('path')}")
    if not repos.saved():
        print("None saved yet. Save one with: ./jarvis add FOLDER")


def remove(name):
    if name not in repos.saved():
        sys.exit(f"No repo is saved as {name}. See the names with: ./jarvis list")
    entries = json.loads(repos.SAVED.read_text())
    del entries[name]
    save(entries)
    print(f"Forgot {name}. Its folder is still there.")


async def play(text):
    pcm, rate = await voice.speech(text)
    with tempfile.NamedTemporaryFile(suffix=".wav") as f:
        with wave.open(f.name, "wb") as w:
            w.setnchannels(1), w.setsampwidth(2), w.setframerate(rate), w.writeframes(pcm)
        await (await asyncio.create_subprocess_exec("afplay", f.name)).wait()


async def ask(spec, question, aloud):
    """The same Jarvis as in a call, typed to. Without a question it goes on until an empty line."""
    if aloud:
        await voice.prepare(brain.OPENER)  # any trouble with the voice shows now, not halfway through an answer
    repo = await asyncio.to_thread(repos.open_repo, spec)
    signal.signal(signal.SIGINT, signal.default_int_handler)  # asyncio's own would wait for the next line to be typed
    begun, wrong = 0, ""

    async def speak(text):
        nonlocal begun
        if text != brain.OPENER:
            print(text if begun else f"[{time.monotonic() - asked:.1f} s] {text}", end=" ", flush=True)
            begun = True
        if aloud:
            await play(text)

    async def hush():
        pass

    def log(line, *_):
        nonlocal wrong
        if "(no answer:" in line:
            wrong = line.strip()

    try:
        async with brain.client() as http:
            jarvis = brain.Jarvis(http, speak, hush, lambda: 99, log, repo)
            print(f"{repo.name} {repo.commit}" + ("" if question else ". Ask away; an empty line ends it."))
            while text := question or input("\n> ").strip():
                begun, wrong, asked = 0, "", time.monotonic()
                await jarvis.on_text(f"Jarvis, {text}", True, typed=True)
                if jarvis.task:
                    await jarvis.task
                print("" if begun else "(silent)")
                if wrong:
                    print(wrong)
                if question:
                    break
            print(f"${jarvis.spent:.4f}")
            return not (question and wrong)
    except EOFError:
        print()
    finally:
        repos.close_repo(repo)


def need(*parts):
    """What the parts say about themselves. Stops here, in words, if one of them isn't right."""
    try:
        return [part() for part in parts]
    except (AssertionError, ConnectionError) as e:
        sys.exit(str(e))


def start():
    [found] = need(service)
    if found.startswith("running"):
        sys.exit(f"Jarvis is already {found}. Open that, or stop it with Ctrl+C in its own terminal.")
    try:
        model()
    except AssertionError as e:
        sys.exit(str(e))
    except ConnectionError as e:
        print(e)  # it may be back before the first call
    asyncio.run(server.serve(show=webbrowser.open))


def join(link, repo=None):
    link = call.meet_link(link) or sys.exit("That is not a Google Meet link, like https://meet.google.com/abc-defg-hij")
    if not repo:
        repos._last(repos._load())  # these two complain now, rather than in the call
    elif "/" not in repo:
        repos._open(repo, None)
    need(model, account)
    asyncio.run(call.by_hand(link, repo))


def signin():
    need(browser)
    call.signin()
    need(account)
    print("Signed in.")


# What each command runs, and the fewest and most words that may follow it
COMMANDS = {"start": (start, 0, 0), "setup": (setup, 0, 0), "check": (check, 0, 0), "signin": (signin, 0, 0),
            "list": (show_saved, 0, 0), "remove": (remove, 1, 1), "add": (add, 1, 2), "call": (join, 1, 2)}


def main(command="start", *args):
    """Returns False if it didn't work."""
    if command in ("help", "-h", "--help"):
        print(__doc__)
    elif command == "ask":
        aloud, args = "--aloud" in args, [a for a in args if a != "--aloud"]
        if len(args) == 1 and " " in args[0] and args[0] not in repos.saved():
            args = [None, *args]  # a question about the last repo
        if len(args) > 2:
            sys.exit('Put the question in quotes: ./jarvis ask REPO "what is this?"')
        need(model)
        return asyncio.run(ask(*args, *[None] * (2 - len(args)), aloud))
    elif command not in COMMANDS:
        sys.exit(f'Jarvis has no command "{command}". See them all with: ./jarvis help')
    else:
        run, fewest, most = COMMANDS[command]
        if not fewest <= len(args) <= most:
            typed = "" if command == "start" else command
            usage = next(line for line in __doc__.splitlines() if line.startswith(f"  ./jarvis {typed} "))
            sys.exit(f"Use it like this:\n{usage}")
        return run(*args)


if __name__ == "__main__":
    try:
        sys.exit(main(*sys.argv[1:]) is False)
    except call.CallError as e:
        sys.exit(e.message)
    except (KeyboardInterrupt, asyncio.CancelledError, EOFError):
        sys.exit("\nStopped.")
    except repos.RepoError as e:
        sys.exit(str(e))
    except Exception as e:
        if os.environ.get("DEBUG"):
            raise
        sys.exit(known(e) or f"Something went wrong: {plain(e)}\n"
                 "Find the broken part with ./jarvis check, or put DEBUG=1 in front for details.")
