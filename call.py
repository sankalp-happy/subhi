"""Subhi in a Google Meet call: say its name and ask it about the repo it was given.

  python call.py signin                 open Subhi's browser so you can sign in to its Google account
  python call.py https://meet.google.com/abc-defg-hij [--repo NAME_OR_LINK]

Without --repo it reads the last one it was given. To call Subhi from another device, see server.py."""
import argparse, asyncio, base64, difflib, fcntl, functools, json, os, re, signal, subprocess, sys, time, traceback
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

import numpy as np
from playwright.async_api import Error, TimeoutError as PageTimeout, async_playwright
from playwright.sync_api import sync_playwright

import brain, repos, voice

HERE = Path(__file__).resolve().parent
SHOT = HERE / "build/join-failed.png"
PROFILE = HERE / "profile"  # holds Subhi's Google session: treat it like a password
MEET = "https://meet.google.com"  # test_call.py puts its own page here. Nothing in a request can
MAX_MINUTES = 60
MAX_SILENCE = 5  # minutes without a sound before Subhi leaves, for when everyone else has gone
FIRST_WAIT = 15  # the same, before anyone has made a sound: Subhi may be early
JOIN_WAIT, ADMIT_WAIT = 45, 300  # seconds for Meet to show its join button, and for someone to let Subhi in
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
                 "Let me check the code."):
        await voice.prepare(text)


@contextmanager
def only_one(profile):
    """Keep the browser profile to ourselves. Two browsers on it would fight over Subhi's Google session."""
    profile.mkdir(mode=0o700, exist_ok=True)
    folder = os.open(profile, os.O_RDONLY)
    try:
        try:
            fcntl.flock(folder, fcntl.LOCK_EX | fcntl.LOCK_NB)  # gone when this process is, however it ends
        except BlockingIOError:
            raise CallError("crashed", "Subhi is already running on the Mac, started some other way. "
                                       "End that call, or close its sign-in window, then try again.") from None
        theirs = profile / "SingletonLock"  # Chromium's own lock, a link to "computer-pid"
        if theirs.is_symlink():
            pid = os.readlink(theirs).rpartition("-")[2]
            if pid.isdigit() and str(profile) in subprocess.run(["ps", "-ww", "-o", "command=", "-p", pid],
                                                                capture_output=True, text=True).stdout:
                raise CallError("crashed", "Subhi's browser is still open on the Mac from before. "
                                           "Quit it (Cmd+Q), then try again.")
            theirs.unlink(missing_ok=True)  # its browser has ended, but Chromium would balk if the Mac's name has changed since
        yield
    finally:
        os.close(folder)


class Call:
    """A browser page whose microphone is Subhi and whose incoming audio is transcribed."""
    # not --mute-audio: in a visible window it also silences the call audio we receive
    ARGS = ["--autoplay-policy=no-user-gesture-required"]

    def __init__(self, on_text, on_say):
        self.on_text, self.on_say = on_text, on_say
        self.seconds = self.seconds_loud = 0  # of call audio received, and how much of it was not silence
        self.last_loud = time.monotonic()
        self.talk_until, self.told = 0, ""
        self.page, self.closing, self.deaf = None, [], False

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
            handle_sigint=False, handle_sigterm=False)  # Ctrl+C is ours to handle, so that Subhi can leave first
        self.closing.append(ctx.close)
        self.ears = await asyncio.create_subprocess_exec(
            build_ears(), "Subhi", stdin=subprocess.PIPE, stdout=subprocess.PIPE, start_new_session=True)
        self.reader = asyncio.create_task(self._read())
        self.closing.append(self._deafen)
        await ctx.expose_function("__subhiHear", self._hear)
        await ctx.add_init_script(path=HERE / "hook.js")
        self.page = ctx.pages[0] if ctx.pages else await ctx.new_page()

    async def __aexit__(self, *_):
        while self.closing:
            close = self.closing.pop()
            try:
                await asyncio.wait_for(close(), 40)  # the browser gets 30 s from Playwright before it is ended by force
            except Exception as e:
                log(f"  (while closing: {type(e).__name__})")

    async def _deafen(self):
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
        if not self.ears.stdin.is_closing():
            self.ears.stdin.write(pcm)

    async def _read(self):
        async for line in self.ears.stdout:
            r = json.loads(line)
            if self.deaf:
                continue
            await self.on_text(r["text"], any(brain.NAME.search(t) for t in [r["text"], *r["guesses"]]))

    def quiet_for(self):
        return time.monotonic() - self.last_loud

    async def hush(self):
        self.talk_until = 0
        try:
            await self.page.evaluate("window.__subhi.stop()")
        except Error:
            pass  # the page has gone, and Subhi's voice with it

    async def say(self, text):
        self.on_say(text)
        pcm, rate = await voice.speech(text)
        left = await self.page.evaluate("([b, r]) => window.__subhi.play(b, r)", [base64.b64encode(pcm).decode(), rate])
        self.talk_until = time.monotonic() + left
        return left

    async def tell(self, text):
        """Say something that isn't an answer. Failing to is no reason to end the call."""
        words("Subhi:", text)
        self.told = text
        try:
            await self.say(text)
        except Exception as e:
            log(f"  (couldn't say that: {type(e).__name__})")

    def talking_for(self):
        return max(self.talk_until - time.monotonic(), 0)

    async def part(self):
        """Leave by the button, so that Subhi doesn't linger in the call as a ghost."""
        try:
            button = self.page.get_by_role("button", name=LEAVE).first
            if await button.is_visible():
                await button.click(timeout=2000)
                await asyncio.sleep(1)
        except Error:
            pass


LEAVE = re.compile(r"leave call", re.I)
SIGNED_OUT = "Subhi is signed out of its Google account. On the Mac, run: python call.py signin"


async def join(call, url, on_waiting):
    """Returns the Leave button, and whether someone had to let Subhi in."""
    page = call.page

    async def there(locator):
        try:
            return await locator.first.is_visible() and await locator.first.is_enabled(timeout=1000)
        except Error:
            if page.is_closed():
                raise
            return False  # the page was just moving on

    async def failed(code, message):
        try:
            await page.screenshot(path=SHOT)
            log(f"{code} at {page.url}. Screenshot: {SHOT}")
        except Error:
            pass
        return CallError(code, message)

    await call.ctx.grant_permissions(["microphone"], origin=MEET)
    try:
        await page.goto(url.replace("https://meet.google.com", MEET, 1) + "?hl=en")
    except PageTimeout:
        pass  # slow, but the button may be there all the same
    except Error:
        if page.is_closed():
            raise
        raise await failed("no_join_button", "Meet's page didn't open. Check the Mac's internet connection.") from None

    ask = page.get_by_role("button", name=re.compile(r"^(ask to join|join now)$", re.I))
    # Meet asks a guest for a name, and never someone who is signed in
    guest = page.get_by_role("textbox", name=re.compile("your name", re.I)).or_(
        page.get_by_placeholder(re.compile("your name", re.I)))
    deadline = time.monotonic() + JOIN_WAIT
    while not await there(ask):  # greyed out for a guest who has given no name
        if await there(guest):
            raise await failed("signed_out", SIGNED_OUT)
        if time.monotonic() > deadline:
            sign_in = re.compile(r"^sign in$", re.I)
            if page.url.startswith("https://accounts.google.com/") or await there(
                    page.get_by_role("link", name=sign_in).or_(page.get_by_role("button", name=sign_in))):
                raise await failed("signed_out", SIGNED_OUT)
            raise await failed("no_join_button", "Meet didn't show a way to join. Check that the link is right and the call "
                                                 "is open to Subhi's account.")
        await asyncio.sleep(0.25)
    try:
        label = (await ask.first.inner_text()).strip()
        log(f"clicking: {label}")
        await ask.first.click()
    except Error:
        if page.is_closed():
            raise
        raise await failed("no_join_button", "Meet's join button didn't work. Try again.") from None
    asked = "ask" in label.lower()
    if asked:
        on_waiting()
        log("waiting for you to admit Subhi (up to 5 minutes)")
    leave = page.get_by_role("button", name=LEAVE)
    refused = page.get_by_text(re.compile(r"denied your request|you can[’']t join this", re.I))
    deadline = time.monotonic() + ADMIT_WAIT
    while not await there(leave):
        no = await there(refused)
        if no or time.monotonic() > deadline:
            raise await failed("not_admitted", "Subhi's request to join was turned down." if no else
                               "Nobody let Subhi into the call within 5 minutes.")
        await asyncio.sleep(0.25)
    unmute = page.get_by_role("button", name=re.compile(r"turn on microphone", re.I))
    if await unmute.count():
        await unmute.first.click()
    return leave, asked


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
    open_repo() returns the Repo; it runs in a thread while Subhi joins. on_status(status) gets a new dict at every change.
    stop: an asyncio.Event that makes Subhi leave. changes: an asyncio.Queue; put another open_repo in it to change repo.
    budget: dollars this call may cost. on_line(who, text) gets each line as it is said; who is "heard", "asked", "subhi" or "looked".
    asked: an asyncio.Queue; a question put in it is answered aloud, as if someone had asked Subhi."""
    stop, changes = stop or asyncio.Event(), changes or asyncio.Queue()
    ended, arrived, greeted, typing = "Subhi was told to leave.", None, asyncio.Event(), []
    state = {"status": "joining", "minutes": 0, "questions": 0, "cost": 0, "error": None}

    def show(**news):
        state.update(news, questions=subhi.answered, cost=subhi.spent)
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
        await subhi.on_text(text, named)

    def on_say(text):
        if on_line and text != brain.OPENER:
            on_line("subhi", text)

    def on_look(text):
        words(f"  ({text})")
        if on_line:
            on_line("looked", text)

    async def typed():
        while asked:
            text = f"Subhi, {await asked.get()}"
            words("typed:", text)
            if on_line:
                on_line("asked", text)
            await subhi.on_text(text, True, typed=True)

    async def leave():
        nonlocal ended
        ended = "Someone on the call asked Subhi to leave."
        asyncio.get_running_loop().call_later(call.talking_for() + 0.5, stop.set)  # not mid-goodbye

    async def follow_repos():
        opener = open_repo
        while True:
            show(repo={"name": None, "commit": None, "status": "reading"}, error=None)
            opening, old, repo, wrong = DESK.submit(opener), subhi.repo, None, ""
            subhi.unready = brain.READING
            try:
                repo = await asyncio.wrap_future(opening)
                await asyncio.to_thread(repo.brief)  # so that the first question doesn't wait for it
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
                subhi.unready = wrong
            else:
                subhi.repo = repo
                log(f"repo: {repo.name} {repo.commit}")
            now = subhi.repo
            show(repo={"name": now and now.name, "commit": now and now.commit, "status": "ready" if now else "failed"},
                 error={"code": "repo_failed", "message": wrong} if wrong else None)
            try:
                for text in (repo.checking.values() if repo else ()):
                    await voice.prepare(text)
                pending = subhi.task and not subhi.task.done()
                if old and repo and pending:
                    await asyncio.wait([subhi.task])  # it may still be answering from the old one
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

    async def stay():
        """Returns why the call is over."""
        nonlocal arrived, typing
        button, let_in = await join(call, url, lambda: show(status="waiting_for_admission"))
        arrived = time.monotonic()
        show(status="in_call")
        typing = [asyncio.create_task(typed())] if asked else []
        log("in the call")
        await asyncio.sleep(2)
        before, call.last_loud = call.seconds_loud, time.monotonic()  # Meet's own chimes don't count
        for tick in range(MAX_MINUTES * 60):
            show()
            spoken = call.seconds_loud - before
            # If someone let Subhi in, they are there to be greeted. Otherwise wait for a sound, and then a pause.
            if not greeted.is_set() and (let_in or spoken > 10 or spoken and call.quiet_for() > 1):
                greeted.set()
                if let_in or not subhi.task:  # already asked something: answering is greeting enough
                    failed = state["error"] and not subhi.repo
                    await call.tell(f"Hi, I'm Subhi. {subhi.unready}" if failed else brain.greeting(subhi.repo))
            if tick % 60 == 0:
                await brain.warm(http)
            await asyncio.sleep(1)
            if call.page.is_closed():
                return "Subhi's browser was closed."
            if tick % 20 == 19 and call.seconds_loud < 1:
                log(f"only silence so far ({call.seconds:.0f} s received)", await call.page.evaluate("window.__subhi.report()"))
            if tick % 5 == 4 and not await button.count():
                return "The call ended."
            for needed in call.reader, reading, *typing:
                if needed.done():
                    needed.result()
                    raise CallError("crashed", "Subhi stopped hearing the call, so it left.")
            if budget is not None and subhi.spent >= budget:
                if subhi.task:
                    await asyncio.wait([subhi.task], timeout=15)
                show(error={"code": "budget_reached", "message": "Subhi left because this month's budget is used up."})
                await call.tell("I've used up this month's budget, so I have to leave now. Bye!")
                await asyncio.sleep(call.talking_for() + 0.5)
                return "This month's budget was used up."
            limit = MAX_SILENCE if call.seconds_loud > before else FIRST_WAIT
            if call.quiet_for() > limit * 60:
                return f"Nobody spoke for {limit} minutes."
            if time.monotonic() - arrived > MAX_MINUTES * 60:
                break
        return f"Subhi leaves after {MAX_MINUTES} minutes."

    async def stay_or_closed():
        try:
            return await stay()
        except Error:
            if not call.page.is_closed():
                raise
            return "Subhi's browser was closed."

    call = Call(on_text, on_say)
    with only_one(PROFILE):
        async with brain.client() as http:
            subhi = brain.Subhi(http, call.say, call.hush, call.quiet_for, words, leave=leave, on_look=on_look)
            reading = asyncio.create_task(follow_repos())
            try:
                if not voice.loaded():
                    log("loading Subhi's voice")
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
                            await subhi.drop()
                            await call.part()
                    log(f"left the call: received {call.seconds:.0f} s of audio, {call.seconds_loud:.0f} s of it sound")
            finally:
                arrived = None  # the time it takes to clean up doesn't count
                reading.cancel()
                await asyncio.gather(reading, return_exceptions=True)
                if subhi.repo:
                    closing = asyncio.wrap_future(DESK.submit(repos.close_repo, subhi.repo))
                    await asyncio.gather(closing, return_exceptions=True)
                show(status="ended")
    return {k: state[k] for k in ("minutes", "questions", "cost")} | {"ended": ended}


def signin():
    print("Sign in to Subhi's Google account, then quit that browser (Cmd+Q).")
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
