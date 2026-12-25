"""Jarvis in a Google Meet call: say its name and ask it about the repo it was given.

  python call.py signin                 open Jarvis's browser so you can sign in to its Google account
  python call.py https://meet.google.com/abc-defg-hij [--repo NAME_OR_LINK]

Without --repo it reads the last one it was given. To call Jarvis from another device, see server.py."""
import argparse, asyncio, base64, difflib, fcntl, functools, json, os, re, signal, subprocess, sys, tempfile, time, traceback
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from pathlib import Path
from urllib.parse import urlsplit

import numpy as np
from playwright.async_api import Error, TimeoutError as PageTimeout, async_playwright
from playwright.sync_api import sync_playwright

import brain, repos, voice

HERE = Path(__file__).resolve().parent
PROFILE = HERE / "profile"  # holds Jarvis's Google session: treat it like a password
MEET = "https://meet.google.com"  # test_call.py puts its own page here. Nothing in a request can
MAX_MINUTES = 60
MAX_SILENCE = 5  # minutes without a sound before Jarvis leaves, for when everyone else has gone
FIRST_WAIT = 15  # the same, before anyone has made a sound: Jarvis may be early
JOIN_WAIT, ADMIT_WAIT = 45, 300  # seconds for Meet to show its join button, and for someone to let Jarvis in
BACK, BREATH = 2, 10  # times that Jarvis goes back into a call it lost by accident, and seconds before the second try
EARS = 4  # transcribers for one call: the first, and those that take over when one dies
HINTS = 50  # words from the repo that the transcriber is told to expect
SHOW_WORDS = True  # print what is said on the call
DESK = ThreadPoolExecutor()  # opens and closes repos


class CallError(Exception):
    """Why there is no call, as one of the codes in docs/plan-remote.md and a sentence for the Host."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code, self.message = code, message


def log(*a):
    print(*a, flush=True)


def words(*a):
    if SHOW_WORDS:
        log(*a)


def meet_link(text):
    """The Meet link in what a phone shares, without the rest, or None if there isn't exactly one."""
    found = {code.lower() for code in re.findall(
        r"(?<![\w.-])https://meet\.google\.com/([a-z]{3}-[a-z]{4}-[a-z]{3})(?![\w-])", text, re.I | re.A)}
    return f"https://meet.google.com/{found.pop()}" if len(found) == 1 else None


def build_ears():
    exe, src = HERE / "build/ears", HERE / "ears.swift"
    if not exe.exists() or exe.stat().st_mtime < src.stat().st_mtime:
        exe.parent.mkdir(exist_ok=True)
        subprocess.run(["swiftc", "-parse-as-library", "-O", src, "-o", exe], check=True)
    return exe


async def get_ready():
    """What every call needs. Loading the voice took 40 s once; when it is all there already this takes no time."""
    await asyncio.to_thread(build_ears)
    for text in (brain.OPENER, brain.READING, brain.SORRY, brain.LATE, brain.UNSURE, brain.BYE, brain.greeting(None),
                 "Let me check the code.", "I couldn't find that in the project."):
        await voice.prepare(text)


@contextmanager
def only_one(profile):
    """Keep the browser profile to ourselves. Two browsers on it would fight over Jarvis's Google session."""
    profile.mkdir(mode=0o700, exist_ok=True)
    folder = os.open(profile, os.O_RDONLY)
    try:
        try:
            fcntl.flock(folder, fcntl.LOCK_EX | fcntl.LOCK_NB)  # gone when this process is, however it ends
        except BlockingIOError:
            raise CallError("crashed", "Jarvis is already running on the Mac, started some other way. "
                                       "End that call, or close its sign-in window, then try again.") from None
        theirs = profile / "SingletonLock"  # Chromium's own lock, a link to "computer-pid"
        if theirs.is_symlink():
            pid = os.readlink(theirs).rpartition("-")[2]
            if pid.isdigit() and str(profile) in subprocess.run(["ps", "-ww", "-o", "command=", "-p", pid],
                                                                capture_output=True, text=True).stdout:
                raise CallError("crashed", "Jarvis's browser is still open on the Mac from before. "
                                           "Quit it (Cmd+Q), then try again.")
            theirs.unlink(missing_ok=True)  # its browser has ended, but Chromium would balk if the Mac's name has changed since
        yield
    finally:
        os.close(folder)


class Call:
    """A browser page whose microphone is Jarvis and whose incoming audio is transcribed."""
    # not --mute-audio: in a visible window it also silences the call audio we receive
    ARGS = ["--autoplay-policy=no-user-gesture-required"]

    def __init__(self, on_text, on_say):
        self.on_text, self.on_say = on_text, on_say
        self.seconds = self.seconds_loud = 0  # of call audio received, and how much of it was not silence
        self.last_loud = time.monotonic()
        self.talk_until, self.told = 0, ""
        self.page, self.closing, self.deaf, self.crashed = None, [], False, False
        self.unheard = deque(maxlen=470)  # the last 30 s of sound, less what has been transcribed
        self.folder = tempfile.TemporaryDirectory(prefix="jarvis-words-")  # deleted with this object
        self.hints = Path(self.folder.name, "hints")

    def expect(self, words):
        """Names from the repo that the transcriber should listen for. It looks at this file before each piece."""
        new = self.hints.with_suffix(".new")
        new.write_text("\n".join(words))
        new.replace(self.hints)

    async def __aenter__(self):
        try:
            await self._open()
        except BaseException:
            await self.__aexit__()
            raise
        return self

    async def _open(self):
        self.pw = await async_playwright().start()
        self.closing.append(self.pw.stop)  # this also ends the browser, if closing it below didn't
        ctx = self.ctx = await self.pw.chromium.launch_persistent_context(
            PROFILE, channel="chromium", headless=False, locale="en-US", args=self.ARGS, timeout=60_000,
            handle_sigint=False, handle_sigterm=False)  # Ctrl+C is ours to handle, so that Jarvis can leave first
        self.closing.append(ctx.close)
        self.exe = build_ears()
        await self._start_ears()
        self.reader = asyncio.create_task(self._read())
        self.closing.append(self._deafen)
        await ctx.expose_function("__jarvisHear", self._hear)
        await ctx.add_init_script(path=HERE / "hook.js")
        self._use(ctx.pages[0] if ctx.pages else await ctx.new_page())

    def _use(self, page):
        self.page, self.crashed = page, False
        page.on("crash", lambda _: setattr(self, "crashed", True))

    async def new_page(self):
        """In place of a crashed one, which can't be used for anything again."""
        old = self.page
        self._use(await self.ctx.new_page())
        await old.close()

    async def __aexit__(self, *_):
        while self.closing:
            close = self.closing.pop()
            try:
                await asyncio.wait_for(close(), 40)  # the browser gets 30 s from Playwright before it is ended by force
            except Exception as e:
                log(f"  (while closing: {type(e).__name__})")

    async def _start_ears(self):
        self.ears = await asyncio.create_subprocess_exec(
            self.exe, "Jarvis", self.hints, stdin=subprocess.PIPE, stdout=subprocess.PIPE, start_new_session=True)
        for pcm in self.unheard:
            self.ears.stdin.write(pcm)
        self.unheard.clear()  # so that sound which makes it crash is tried only once more

    async def _deafen(self):
        self.deaf = True
        self.ears.stdin.close()  # it finishes what it is transcribing, then ends
        try:
            await asyncio.wait_for(asyncio.gather(self.reader, return_exceptions=True), 5)
        finally:
            if self.ears.returncode is None:
                try:
                    self.ears.kill()
                except ProcessLookupError:
                    pass
            await self.ears.wait()

    def _hear(self, b64):
        pcm = base64.b64decode(b64)
        self.seconds += len(pcm) / 32000
        if np.abs(np.frombuffer(pcm, "<i2")).max(initial=0) > 160:
            self.seconds_loud += len(pcm) / 32000
            self.last_loud = time.monotonic()
        self.unheard.append(pcm)
        if not self.ears.stdin.is_closing():
            self.ears.stdin.write(pcm)

    async def _read(self):
        """Pass on what the transcriber writes. If it dies, another carries on from the sound it had not got to."""
        for left in reversed(range(EARS)):
            async for line in self.ears.stdout:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue  # it died in the middle of a line
                while len(self.unheard) > 5:  # 0.3 s, for a next sentence that has begun already
                    self.unheard.popleft()
                if not self.deaf:
                    await self.on_text(r["text"], brain.named(r["text"], r["guesses"]))
            if self.deaf or not left:
                return
            log(f"  (the transcriber ended with {await self.ears.wait()}: starting it again)")
            await self._start_ears()

    def quiet_for(self):
        return time.monotonic() - self.last_loud

    async def hush(self):
        self.talk_until = 0
        try:
            await self.page.evaluate("window.__jarvis.stop()")
        except Error:
            pass  # the page has gone, and Jarvis's voice with it

    async def say(self, text):
        """Returns the seconds of speech still to play. A sentence that can't be said is skipped: the rest still counts."""
        self.on_say(text)
        try:
            pcm, rate = await voice.speech(text)
            left = await self.page.evaluate("([b, r]) => window.__jarvis.play(b, r)", [base64.b64encode(pcm).decode(), rate])
        except Exception as e:
            log(f"  (couldn't say a sentence: {type(e).__name__})")
            return self.talking_for()
        self.talk_until = time.monotonic() + left
        return left

    async def tell(self, text):
        """Say something that isn't an answer."""
        words("Jarvis:", text)
        self.told = text
        await self.say(text)

    def talking_for(self):
        return max(self.talk_until - time.monotonic(), 0)

    def button(self, name):
        return self.page.get_by_role("button", name=name).first

    async def there(self, locator):
        try:
            return await locator.first.is_visible() and await locator.first.is_enabled(timeout=1000)
        except Error:
            if self.crashed or self.page.is_closed():
                raise
            return False  # the page was just moving on

    async def put_away(self):
        """Close a pop-up that only wants to be seen. One that asks for a decision stays, even if joining fails over it."""
        with suppress(Error):
            if await self.button(POP_UP).is_visible():
                await self.page.get_by_role("button", name=POP_UP).last.click(timeout=1000)  # the last is on top

    async def press(self, button):
        """Whether it could be clicked, once nothing lies over it."""
        for _ in range(4):
            await self.put_away()
            try:
                await button.click(timeout=2000)
                return True
            except Error:
                if self.crashed or self.page.is_closed():
                    raise
        return False

    async def screen(self):
        """Meet's headings and buttons, to explain a failure. No picture, and no addresses: those would show who is there."""
        try:
            return re.sub(r"\S+@\S+", "(address)", " / ".join(await self.page.evaluate(SCREEN)))[:200]
        except Error:
            return ""

    async def whereabouts(self):
        """"in" the call, "lost" if an accident took Jarvis out and it may go back, or else why the call is over."""
        try:
            if await self.button(LEAVE).count():
                return "in"
            deadline = time.monotonic() + JOIN_WAIT
            while not self.crashed:
                await asyncio.sleep(2)  # for Meet to say why, or to find its connection again
                if await self.button(LEAVE).count():
                    return "in"
                text = await self.page.evaluate("document.body.innerText")
                if REMOVED.search(text):
                    return "Jarvis was removed from the call."
                if OVER.search(text) or not LOST.search(text):
                    words(f"  (Meet showed: {await self.screen()})")
                    return "The call ended."
                if await self.there(self.button(REJOIN)):
                    return "lost"
                if time.monotonic() > deadline:
                    return "Jarvis lost its connection to the call, and Meet offered no way back in."
        except Error:
            pass  # crashed or closed, or just moving on: then the next look will tell
        return "lost" if self.crashed else "in"

    async def part(self):
        """Leave by the button, so that Jarvis doesn't linger in the call as a ghost."""
        with suppress(Error):
            if await self.button(LEAVE).is_visible() and await self.press(self.button(LEAVE)):
                await asyncio.sleep(1)


# Meet's own words, as far as they are known. Its page changes, so a failure also says what was on the screen.
LEAVE = re.compile(r"leave call", re.I)
JOIN = re.compile(r"^(ask to join|join now|join anyway|switch here)$", re.I)  # the last if Meet thinks Jarvis never left
REJOIN = re.compile(r"^rejoin$", re.I)
POP_UP = re.compile(r"^(got it|dismiss|not now|no thanks)$", re.I)
MICROPHONE = re.compile(r"turn on microphone", re.I)
DENIED = re.compile(r"denied your request", re.I)
REFUSED = re.compile(r"(can[’']t|cannot|not allowed to|unable to) join (this|the)|no one responded to your request", re.I)
REMOVED = re.compile(r"removed (you )?from (the|this)|been removed", re.I)
OVER = re.compile(r"(call|meeting) (has |was )?ended|ended (the|this) (call|meeting)", re.I)
LOST = re.compile(r"lost (your|the) (network |internet )?connection|connection (was |is )?lost|network (problem|error)", re.I)
SCREEN = """() => [...new Set([...document.querySelectorAll("h1, h2, [role=heading], [role=alert], [role=dialog], button")]
    .filter((e) => e.checkVisibility()).flatMap((e) => e.innerText.split("\\n")).map((s) => s.trim())
    .filter((s) => /^[A-Z]/.test(s)))]"""  # the names of Meet's icons are text too, in small letters
SIGNED_OUT = "Jarvis is signed out of its Google account. On the Mac, run: ./jarvis signin"


async def join(call, url, on_waiting):
    """Into the call, or back into it. Returns whether someone had to let Jarvis in."""
    page, there = call.page, call.there

    async def failed(code, message):
        seen = await call.screen()
        log(f"{code} at {urlsplit(page.url).hostname}. On the screen: {seen or 'nothing'}")
        return CallError(code, f"{message} Meet showed: {seen}" if seen and code != "signed_out" else message)

    if await there(call.button(REJOIN)):
        await call.press(call.button(REJOIN))
    else:
        await call.ctx.grant_permissions(["microphone"], origin=MEET)
        try:
            await page.goto(url.replace("https://meet.google.com", MEET, 1) + "?hl=en")
        except PageTimeout:
            pass  # slow, but the button may be there all the same
        except Error as e:
            if call.crashed or page.is_closed():
                raise
            log("Meet's page didn't open:", *re.findall(r"net::\w+", str(e))[:1])
            raise CallError("no_join_button", "Meet's page didn't open. Check the Mac's internet connection.") from None

    ask, leave = call.button(JOIN), call.button(LEAVE)
    denied, refused = page.get_by_text(DENIED), page.get_by_text(REFUSED)
    # Meet asks a guest for a name, and never someone who is signed in
    guest = page.get_by_role("textbox", name=re.compile("your name", re.I)).or_(
        page.get_by_placeholder(re.compile("your name", re.I)))
    deadline = time.monotonic() + JOIN_WAIT
    while not await there(leave) and not await there(ask):  # greyed out for a guest who has given no name
        await call.put_away()
        if await there(guest):
            raise await failed("signed_out", SIGNED_OUT)
        if await there(refused):
            raise await failed("not_admitted", "Meet doesn't let Jarvis into this call.")
        if time.monotonic() > deadline:
            sign_in = re.compile(r"^sign in$", re.I)
            if page.url.startswith("https://accounts.google.com/") or await there(
                    page.get_by_role("link", name=sign_in).or_(page.get_by_role("button", name=sign_in))):
                raise await failed("signed_out", SIGNED_OUT)
            raise await failed("no_join_button", "Meet didn't show a way to join. Check that the link is right and the call "
                                                 "is open to Jarvis's account.")
        await asyncio.sleep(0.25)
    asked = False
    if not await there(leave):  # "Rejoin" may lead straight back in
        label = ""
        with suppress(Error):
            label = (await ask.inner_text(timeout=2000)).strip()
        log(f"clicking: {label}")
        if not await call.press(ask):
            raise await failed("no_join_button", "Meet's join button didn't work. Try again.")
        asked = "ask" in label.lower()
        if asked:
            on_waiting()
            log("waiting for you to admit Jarvis (up to 5 minutes)")
    deadline = time.monotonic() + ADMIT_WAIT
    while not await there(leave):
        await call.put_away()
        if await there(denied):
            raise await failed("not_admitted", "Jarvis's request to join was turned down.")
        if await there(refused):
            raise await failed("not_admitted", "Meet didn't let Jarvis into the call.")
        if time.monotonic() > deadline:
            raise await failed("not_admitted", "Nobody let Jarvis into the call within 5 minutes.")
        await asyncio.sleep(0.25)
    if await there(call.button(MICROPHONE)) and not await call.press(call.button(MICROPHONE)):
        log("  (couldn't turn on Jarvis's microphone in Meet: nobody may hear it)")
    return asked


async def unless(stop, work):
    """The result of work, or None if stop is set first."""
    both = work, stopped = asyncio.ensure_future(work), asyncio.ensure_future(stop.wait())
    try:
        await asyncio.wait(both, return_when=asyncio.FIRST_COMPLETED)
        return work.result() if work.done() else None
    finally:
        for task in both:
            task.cancel()
        await asyncio.gather(*both, return_exceptions=True)


def close_when_open(opening):
    """For a repo nobody is waiting for any more."""
    if not opening.cancelled() and not opening.exception():
        repos.close_repo(opening.result())


async def attend(url, open_repo, on_status=None, stop=None, changes=None, budget=None, on_line=None, asked=None):
    """Join the call and stay until it is over. Returns {"minutes", "questions", "cost", "ended"}, or raises CallError.
    open_repo() returns the Repo; it runs in a thread while Jarvis joins. on_status(status) gets a new dict at every change.
    stop: an asyncio.Event that makes Jarvis leave. changes: an asyncio.Queue; put another open_repo in it to change repo.
    budget: dollars this call may cost. on_line(who, text) gets each line as it is said; who is "heard", "asked", "jarvis" or "looked".
    asked: an asyncio.Queue; a question put in it is answered aloud, as if someone had asked Jarvis."""
    stop, changes = stop or asyncio.Event(), changes or asyncio.Queue()
    ended, arrived, greeted, typing = "Jarvis was told to leave.", None, asyncio.Event(), []
    backs, checked = 0, None  # times Jarvis went back into the call, and the last answer looked at for mistakes
    state = {"status": "joining", "minutes": 0, "questions": 0, "cost": 0, "error": None}

    def show(**news):
        state.update(news, questions=jarvis.answered, cost=jarvis.spent)
        if arrived:
            state["minutes"] = round((time.monotonic() - arrived) / 60, 1)
        if on_status:
            on_status({k: v for k, v in state.items() if v is not None})

    async def on_text(text, named):
        # The greeting has the name in it, and can come back through someone's speakers
        echo = named and difflib.SequenceMatcher(None, text.lower(), call.told.lower()).ratio() > 0.8
        named = named and not echo
        words("heard:", text, "  <- my name" if named else "  <- my own voice" if echo else "")
        if on_line and not echo:
            on_line("asked" if named else "heard", brain.tidy(text) if named else text)
        await pass_on(text, named)

    async def pass_on(text, named, typed=False):
        try:
            await jarvis.on_text(text, named, typed)
        except Exception:  # no reason to stop listening
            traceback.print_exc()

    def on_say(text):
        if on_line and text != brain.OPENER:
            on_line("jarvis", text)

    def on_look(text):
        words(f"  ({text})")
        if on_line:
            on_line("looked", text)

    async def typed():
        while asked:
            text = f"Jarvis, {await asked.get()}"
            words("typed:", text)
            if on_line:
                on_line("asked", text)
            await pass_on(text, True, typed=True)

    async def own_up():
        """The Jarvis class says sorry when the model fails or is slow. This is for any other mistake while answering."""
        nonlocal checked
        task = jarvis.task
        if task and task.done() and task is not checked:
            checked = task
            if not task.cancelled() and task.exception():
                traceback.print_exception(task.exception())
                jarvis.question = ""
                await call.tell(brain.SORRY)

    async def goodbye(text):
        await call.tell(text)
        await asyncio.sleep(call.talking_for() + 0.5)

    async def leave():
        nonlocal ended
        ended = "Someone on the call asked Jarvis to leave."
        asyncio.get_running_loop().call_later(call.talking_for() + 0.5, stop.set)  # not mid-goodbye

    async def follow_repos():
        opener = open_repo
        while True:
            show(repo={"name": None, "commit": None, "status": "reading"}, error=None)
            opening, old, repo, wrong = DESK.submit(opener), jarvis.repo, None, ""
            jarvis.unready = brain.READING
            try:
                repo = await asyncio.wrap_future(opening)
                await asyncio.to_thread(repo.brief)  # so that the first question doesn't wait for it
                words_of_repo = await asyncio.to_thread(repo.jargon, HINTS)
            except asyncio.CancelledError:
                opening.add_done_callback(close_when_open)
                raise
            except repos.RepoError as e:
                wrong = str(e)
            except Exception:
                traceback.print_exc()
                wrong = "Something went wrong while I was reading that repo."
            if wrong or not changes.empty():
                if repo:
                    DESK.submit(repos.close_repo, repo)
                    repo = None
                if not changes.empty():  # another was asked for meanwhile
                    opener = changes.get_nowait()
                    continue
                log(f"repo: {wrong}")
                wrong += f" I'll stay with {old.name}." if old else ""
                jarvis.unready = wrong
            else:
                jarvis.repo = repo
                call.expect(words_of_repo)
                log(f"repo: {repo.name} {repo.commit}")
            now = jarvis.repo
            show(repo={"name": now and now.name, "commit": now and now.commit, "status": "ready" if now else "failed"},
                 error={"code": "repo_failed", "message": wrong} if wrong else None)
            try:
                with suppress(Exception):  # it is voiced when needed instead
                    for text in (repo.checking.values() if repo else ()):
                        await voice.prepare(text)
                pending = jarvis.task and not jarvis.task.done()
                if old and repo and pending:
                    await asyncio.wait([jarvis.task])  # it may still be answering from the old one
                if not greeted.is_set():
                    pass  # the greeting will tell
                elif wrong:
                    await call.tell(wrong)
                elif old:
                    await call.tell(f"I've switched to {repo.name}. Ask me about it.")
                elif not pending:  # a question that was waiting for the repo is answered instead
                    await call.tell(f"I've read {repo.name} now, so go ahead and ask.")
            finally:
                if old and repo:
                    DESK.submit(repos.close_repo, old)
            opener = await changes.get()

    async def go_in():
        try:
            return await join(call, url, lambda: show(status="waiting_for_admission"))
        except Error:
            if not call.crashed:
                raise
            raise CallError("crashed", "Meet's page crashed while Jarvis was joining. Try again.") from None

    async def go_back():
        """Into the same call after an accident. Returns None, or why Jarvis isn't there."""
        nonlocal backs
        why = f"It had already gone back in {BACK} times."
        await jarvis.drop()  # the rest of an answer makes no sense after a gap
        while backs < BACK:
            backs += 1
            log("lost the call: going back in")
            show(status="joining")
            try:
                if call.crashed:
                    await call.new_page()
                await go_in()
            except CallError as e:
                why = e.message
                if e.code not in ("no_join_button", "crashed"):
                    break  # refused, or signed out. Asking again would only be a nuisance
                await asyncio.sleep(BREATH if backs < BACK else 0)
                continue
            show(status="in_call")
            log("back in the call")
            call.last_loud = time.monotonic()
            if greeted.is_set():
                await call.tell("Sorry, I dropped out for a moment. If you asked me something, please ask again.")
            return None
        return f"Jarvis lost its connection to the call. {why}"

    async def stay():
        """Returns why the call is over."""
        nonlocal arrived, typing
        let_in = await go_in()
        arrived = time.monotonic()
        show(status="in_call")
        typing = [asyncio.create_task(typed())] if asked else []
        log("in the call")
        await asyncio.sleep(2)
        before, call.last_loud = call.seconds_loud, time.monotonic()  # Meet's own chimes don't count
        for tick in range(MAX_MINUTES * 60):
            show()
            spoken = call.seconds_loud - before
            # If someone let Jarvis in, they are there to be greeted. Otherwise wait for a sound, and then a pause.
            if not greeted.is_set() and (let_in or spoken > 10 or spoken and call.quiet_for() > 1):
                greeted.set()
                if let_in or not jarvis.task:  # already asked something: answering is greeting enough
                    failed = state["error"] and not jarvis.repo
                    await call.tell(f"Hi, I'm Jarvis. {jarvis.unready}" if failed else brain.greeting(jarvis.repo))
            if tick % 60 == 0:
                await brain.warm(http)
            await asyncio.sleep(1)
            if call.page.is_closed():
                return "Jarvis's browser was closed."
            if call.crashed or tick % 5 == 4:
                now = await call.whereabouts()
                over = await go_back() if now == "lost" else None if now == "in" else now
                if over:
                    return over
            if tick % 20 == 19 and call.seconds_loud < 1:
                with suppress(Error):
                    log(f"only silence so far ({call.seconds:.0f} s received)",
                        await call.page.evaluate("window.__jarvis.report()"))
            await own_up()
            for needed in reading, *typing:
                if needed.done():
                    needed.result()
            if call.reader.done():
                log(f"  (no more transcribers: {call.reader.exception() or f'{EARS} have died'})")
                await goodbye("Sorry, I can't hear the call any more, so I have to leave. Bye!")
                raise CallError("crashed", "Jarvis stopped hearing the call, so it left.")
            if budget is not None and jarvis.spent >= budget:
                if jarvis.task:
                    await asyncio.wait([jarvis.task], timeout=15)
                show(error={"code": "budget_reached", "message": "Jarvis left because this month's budget is used up."})
                await goodbye("I've used up this month's budget, so I have to leave now. Bye!")
                return "This month's budget was used up."
            limit = MAX_SILENCE if call.seconds_loud > before else FIRST_WAIT
            if call.quiet_for() > limit * 60:
                return f"Nobody spoke for {limit} minutes."
            if time.monotonic() - arrived > MAX_MINUTES * 60:
                break
        return f"Jarvis leaves after {MAX_MINUTES} minutes."

    async def stay_or_closed():
        try:
            return await stay()
        except Error:
            if not call.page.is_closed():
                raise
            return "Jarvis's browser was closed."

    call = Call(on_text, on_say)
    with only_one(PROFILE):
        async with brain.client() as http:
            jarvis = brain.Jarvis(http, call.say, call.hush, call.quiet_for, words, leave=leave, on_look=on_look)
            reading = asyncio.create_task(follow_repos())
            try:
                if not voice.loaded():
                    log("loading Jarvis's voice")
                await unless(stop, get_ready())
                if not stop.is_set():
                    async with call:
                        try:
                            ended = await unless(stop, stay_or_closed()) or ended
                        finally:
                            for task in typing:
                                task.cancel()
                            show()
                            call.deaf = True  # what is still being transcribed must not start another answer
                            await jarvis.drop()
                            await call.part()
                    log(f"left the call: received {call.seconds:.0f} s of audio, {call.seconds_loud:.0f} s of it sound")
            finally:
                arrived = None  # the time it takes to clean up doesn't count
                reading.cancel()
                await asyncio.gather(reading, return_exceptions=True)
                if jarvis.repo:
                    closing = asyncio.wrap_future(DESK.submit(repos.close_repo, jarvis.repo))
                    await asyncio.gather(closing, return_exceptions=True)
                show(status="ended")
    return {k: state[k] for k in ("minutes", "questions", "cost")} | {"ended": ended}


def signin():
    print("Sign in to Jarvis's Google account, then quit that browser (Cmd+Q).")
    with sync_playwright() as p:
        browser = p.chromium.executable_path
    with only_one(PROFILE):
        # same keychain flag Playwright uses, otherwise it cannot read the saved session
        subprocess.run([browser, f"--user-data-dir={PROFILE}", "--use-mock-keychain", "--no-first-run",
                        "https://accounts.google.com/"], stderr=subprocess.DEVNULL)


def on_quit(stop):
    """The first Ctrl+C, or a polite request to end, sets stop. The next one doesn't wait."""
    me = asyncio.current_task()
    for sign in signal.SIGINT, signal.SIGTERM:
        asyncio.get_running_loop().add_signal_handler(sign, lambda: me.cancel() if stop.is_set() else stop.set())


async def by_hand(url, repo):
    stop = asyncio.Event()
    on_quit(stop)
    done = await attend(url, functools.partial(repos.open_repo, repo), stop=stop)
    log(f"{done['ended']} {done['minutes']} minutes, {done['questions']} questions, ${done['cost']:.4f}")


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    args.add_argument("link", metavar="LINK", help="a Google Meet link, or signin")
    args.add_argument("--repo", metavar="NAME_OR_LINK", help="a name from repos.json, or a link to a public repo")
    given = args.parse_args()
    link = meet_link(given.link)
    if given.link != "signin" and not link:
        args.error("that is not a Google Meet link, like https://meet.google.com/abc-defg-hij")
    try:
        signin() if given.link == "signin" else asyncio.run(by_hand(link, given.repo))
    except CallError as e:
        sys.exit(e.message)
    except (KeyboardInterrupt, asyncio.CancelledError):
        sys.exit("Stopped.")
