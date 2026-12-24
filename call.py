"""Subhi in a Google Meet call: say its name and ask it about the project in knowledge.md.

  python call.py signin                 open Subhi's browser so you can sign in to its Google account
  python call.py https://meet.google.com/abc-defg-hij
"""
import asyncio, base64, json, re, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from playwright.async_api import Error, async_playwright
from playwright.sync_api import sync_playwright

import brain
from voice import speech

HERE = Path(__file__).parent
PROFILE = HERE / "profile"  # holds Subhi's Google session: treat it like a password
MAX_MINUTES = 60
MAX_SILENCE = 5  # minutes without a sound before Subhi leaves, for when everyone else has gone


def build_ears():
    exe, src = HERE / "build/ears", HERE / "ears.swift"
    if not exe.exists() or exe.stat().st_mtime < src.stat().st_mtime:
        exe.parent.mkdir(exist_ok=True)
        subprocess.run(["swiftc", "-parse-as-library", "-O", src, "-o", exe], check=True)
    return exe


class Call:
    """A browser page whose microphone is Subhi and whose incoming audio is transcribed."""
    # not --mute-audio: in a visible window it also silences the call audio we receive
    ARGS = ["--autoplay-policy=no-user-gesture-required"]

    def __init__(self, on_text, profile=PROFILE):
        self.on_text, self.profile = on_text, Path(profile)
        self.seconds = self.seconds_loud = 0  # of call audio received, and how much of it was not silence
        self.last_loud = time.monotonic()
        self.mouth = ThreadPoolExecutor(1)

    async def __aenter__(self):
        for ready in (brain.OPENER, brain.CODE, brain.RESULTS):  # the first loads the voice, which took 40 s once
            await self._speech(ready)
        brain.lookup.outline()  # reads the project's code once, so the first question doesn't wait for it
        self.pw = await async_playwright().start()
        self.profile.mkdir(mode=0o700, exist_ok=True)
        self.ctx = await self.pw.chromium.launch_persistent_context(
            self.profile, channel="chromium", headless=False, locale="en-US",
            args=self.ARGS)
        self.ears = await asyncio.create_subprocess_exec(
            build_ears(), "Subhi", stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.reader = asyncio.create_task(self._read())
        await self.ctx.expose_function("__subhiHear", self._hear)
        await self.ctx.add_init_script(path=HERE / "hook.js")
        self.page = self.ctx.pages[0] if self.ctx.pages else await self.ctx.new_page()
        return self

    async def __aexit__(self, *_):
        for close in (self.ctx.close, self.pw.stop):
            try:
                await close()
            except Error:
                pass
        self.ears.stdin.close()
        await self.reader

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
            await self.on_text(r["text"], any(brain.NAME.search(t) for t in [r["text"], *r["guesses"]]))

    def quiet_for(self):
        return time.monotonic() - self.last_loud

    async def hush(self):
        await self.page.evaluate("window.__subhi.stop()")

    def _speech(self, text):
        return asyncio.get_running_loop().run_in_executor(self.mouth, speech, text)

    async def say(self, text):
        pcm, rate = await self._speech(text)
        return await self.page.evaluate("([b, r]) => window.__subhi.play(b, r)",
                                        [base64.b64encode(pcm).decode(), rate])


async def join(call, url):
    page = call.page
    await call.ctx.grant_permissions(["microphone"], origin="https://meet.google.com")
    await page.goto(url + "?hl=en")
    ask = page.get_by_role("button", name=re.compile(r"^(ask to join|join now)$", re.I))
    try:
        await ask.first.wait_for(timeout=45_000)
    except Error:
        shot = HERE / "build/join-failed.png"
        await page.screenshot(path=shot)
        sys.exit(f"No join button at {page.url}. Screenshot: {shot}")
    print(f"clicking: {await ask.first.inner_text()}", flush=True)
    await ask.first.click()
    print("waiting for you to admit Subhi (up to 5 minutes)", flush=True)
    leave = page.get_by_role("button", name=re.compile(r"leave call", re.I))
    try:
        await leave.first.wait_for(timeout=300_000)
    except Error:
        shot = HERE / "build/join-failed.png"
        await page.screenshot(path=shot)
        sys.exit(f"Not admitted. Screenshot: {shot}")
    unmute = page.get_by_role("button", name=re.compile(r"turn on microphone", re.I))
    if await unmute.count():
        await unmute.first.click()
    return leave


async def attend(url):
    async def on_text(text, named):
        print("heard:", text, "  <- my name" if named else "", flush=True)
        await subhi.on_text(text, named)

    print("loading Subhi's voice", flush=True)
    async with brain.client() as http, Call(on_text) as call:
        subhi = brain.Subhi(http, call.say, call.hush, call.quiet_for, lambda *a: print(*a, flush=True))
        leave = await join(call, url)
        print("in the call", flush=True)
        await asyncio.sleep(2)
        await call.say("Hi, I'm Subhi. Say my name and ask me about TraceWeave.")
        call.last_loud = time.monotonic()
        for tick in range(MAX_MINUTES * 12):
            if tick % 12 == 0:
                await brain.warm(http)
            await asyncio.sleep(5)
            if tick % 4 == 3 and call.seconds_loud < 1:
                print(f"only silence so far ({call.seconds:.0f} s received)",
                      await call.page.evaluate("window.__subhi.report()"), flush=True)
            if call.page.is_closed() or not await leave.count():
                break
            if call.quiet_for() > MAX_SILENCE * 60:
                print(f"nobody has spoken for {MAX_SILENCE} minutes", flush=True)
                break
        print(f"left the call: received {call.seconds:.0f} s of audio, {call.seconds_loud:.0f} s of it sound")


def signin():
    PROFILE.mkdir(mode=0o700, exist_ok=True)
    print("Sign in to Subhi's Google account, then quit that browser (Cmd+Q).")
    with sync_playwright() as p:
        browser = p.chromium.executable_path
    # same keychain flag Playwright uses, otherwise it cannot read the saved session
    subprocess.run([browser, f"--user-data-dir={PROFILE}", "--use-mock-keychain", "--no-first-run",
                    "https://accounts.google.com/"], stderr=subprocess.DEVNULL)


if __name__ == "__main__":
    arg = sys.argv[1] if len(sys.argv) == 2 else ""
    if arg == "signin":
        signin()
    elif m := re.match(r"https://meet\.google\.com/[a-z]{3}-[a-z]{4}-[a-z]{3}(?=$|\?)", arg):
        asyncio.run(attend(m[0]))
    else:
        sys.exit(__doc__)
