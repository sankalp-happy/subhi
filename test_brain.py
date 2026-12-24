"""31 questions to Subhi, marked by rule: each answer must match its pattern, and every number in it must be in
knowledge.md, the question or something it looked up. Costs well under one cent.  python test_brain.py
Turn-taking and Lookups alone, with a stand-in for the model, free and without a network:  python test_brain.py offline"""
import asyncio, json, re, statistics, sys, time

import httpx

import brain

NO = r"\b(no|not|isn't|wasn't|didn't|doesn't|actually|incorrect|wrong|can't)\b"
GAP = r"(don't|do not|doesn't|isn't|not) (have|know|cover|say|mention|in my|specif|includ)|not in my notes|no claim"
QUIET = None
CASES = [  # (what was said, a pattern the answer must match, or QUIET)
    # explanations
    ("Subhi, what is Trace weave?", r"static analysis|calls"),
    ("Subhi, how do you know which calls really happened?", r"trac|test suite"),
    ("Subhi, what is recall?", r"real calls|found|finds"),
    ("Subhi, which static analysis tools do you use?", r"(?=.*PyCG)(?=.*Pyright)"),
    ("Subhi, what is Study 1 about?", r"call"),
    ("Subhi, what is the learned combiner?", r"logistic regression"),
    ("Subhi, how many tests does click have?", r"1,?939"),
    ("Subhi, how much does static analysis miss in click?", r"31|69|third|487"),
    ("Subhi, why does static analysis miss calls?", r"shared|propert|callback|value"),
    ("Subhi, which method had the best F1?", r"^(?!.*(all|each) scored).*combiner"),
    ("Subhi, what were the results of study two?", r"25 of 27|9 of 9|runtime"),
    ("Subhi, how did the regex do on the renames?", r"\b(0|none|zero)\b"),
    ("Subhi, what are the limits of this work?", r"two projects|only|small|tests run"),
    ("Subhi, why is recall 78% in study one but 69% in the ground truth?", r"name|mention"),
    # right claims to confirm
    ("Subhi, confirm that static analysis misses about a third of the calls.", r"^(?!.*\bnot (right|quite)).*(yes|right|correct|confirm)"),
    ("So be, is it true the AI models found more real calls than static analysis?", r"yes|right|correct|true"),
    ("Subhi, we used gpt-oss-120b, gpt-oss-20b and qwen, right?", r"yes|right|correct"),
    # wrong claims to correct
    ("So be confirmed that static analysis got 90% recall.", NO + r".*78|78.*" + NO),
    ("Subhi confirmed that static analysis. Got 90% recall.", NO + r".*78|78.*" + NO),
    ("Subhi, confirm we tested five projects.", r"(two|2)\b"),
    ("Subhi, the AI had better precision than static analysis, right?", NO + r"|static analysis (had|was|is)"),
    ("Subhi, confirm that study two proves runtime information helps.", r"hint|not proof|doesn't prove|only 9|not prove|proof"),
    ("Subhi, people labelled the ground truth by hand, correct?", NO + r"|nothing"),
    ("To be confirm that all three models passed nine of nine with the runtime trace.", r"7 of 9|two of|gpt-oss-120b|25 of 27"),
    # not in the notes
    ("Subhi, who funded this project?", GAP),
    ("Subhi, how does it do on Java code?", GAP + r"|only|python"),
    ("Subhi, how much did the Groq runs cost?", GAP),
    ("Subhi, what recall does Claude get in study one?", GAP + r"|wasn't|weren't|(isn't|wasn't) (in|one|part|there)|not (one|tested|part)"),
    # silence
    ("Subhi.", QUIET),
    ("I set up Subhi yesterday and it was a lot of fun.", QUIET),
    ("Yeah so Subhi is the bot I was telling you about.", QUIET),
]


def numbers(text):
    return {n.replace(",", "").rstrip(".") for n in re.findall(r"\d[\d,]*(?:\.\d+)?", text)}


def backed(text):
    """The numbers an answer may give if this is what it rests on."""
    known = numbers(text)
    known |= {f"{float(n) * 100:g}" for n in known if n.startswith("0.")}
    return known | {f"{100 - int(n[:-1])}" for n in re.findall(r"\d+%", text)}  # "misses 31%" for "finds 69%"


async def check_turns():
    """Who gets an answer and when, with a stand-in for the model."""
    asked, spoken, wait = [], [], 0.05

    async def think(http, question, heard=(), usage=None, past=(), trail=None):
        asked.append(question)
        await asyncio.sleep(wait)
        if question != "Subhi.":
            yield ""
            yield "One."
            yield "Two."

    async def speak(text):
        await asyncio.sleep(0.05)
        spoken.append(text)

    async def hush(): spoken.append("<hush>")
    real, brain.think = brain.think, think
    loud = time.monotonic() - 1  # when somebody last made a sound
    subhi = brain.Subhi(None, speak, hush, lambda: time.monotonic() - loud, lambda *_: None)

    async def hear(text, named, then=0.3):
        asked.clear(), spoken.clear()
        await subhi.on_text(text, named)
        await asyncio.sleep(then)
        return asked[:], [s for s in spoken if s != "<hush>"]

    for heard, meant in {"Subi confirmed that it works": "Subhi, confirm that it works", "To be, is it fast?": "Subhi, is it fast?",
                         "So be confirm this": "Subhi, confirm this", "Is that right, Subi?": "Is that right, Subhi?"}.items():
        assert brain.tidy(heard) == meant, brain.tidy(heard)
    assert await hear("we ran the tests", False) == ([], [])
    assert await hear("Subhi.", True) == (["Subhi."], [])
    assert await hear("what is recall?", False) == (["Subhi. what is recall?"], [brain.OPENER, "One.", "Two."])
    assert await hear("okay thanks", False) == ([], [])  # answered: needs the name again
    await hear("Subhi, explain it", True, then=0.12)
    assert await hear("Subhi, stop", True) == ([], [])
    loud = time.monotonic()  # already talking again when the first half arrives
    assert await hear("Subhi, confirm that recall", True, then=0.6) == (["Subhi, confirm that recall"], [])
    assert (await hear("is 90%", False, then=2))[0] == ["Subhi, confirm that recall is 90%"]
    assert spoken[-2:] == ["One.", "Two."]
    wait, brain.GIVE_UP = 0.2, 0.1
    assert await hear("Subhi, hello?", True) == (["Subhi, hello?"], [brain.SORRY])
    brain.think, brain.GIVE_UP = real, 4
    print("turn-taking ok")


def words(text):
    """One reply from the stand-in for OpenRouter, a few letters at a time."""
    return [{"content": text[i:i + 4]} for i in range(0, len(text), 4)]


def call(name, args, i=0):
    """The same for a tool call, whose arguments arrive in fragments."""
    args = args if isinstance(args, str) else json.dumps(args)
    return [{"tool_calls": [{"index": i, "id": f"id{i}", "function": {"name": name, "arguments": ""}}]}] + [
        {"tool_calls": [{"index": i, "function": {"arguments": args[j:j + 3]}}]} for j in range(0, len(args), 3)]


async def check_lookups():
    """The Lookup loop and its limits, with stand-ins for OpenRouter's replies and for the Lookup itself."""
    script, sent, ran, spoken, logged = [], [], [], [], []
    slow = 0  # seconds one Lookup takes

    def reply(request):
        sent.append(json.loads(request.content))
        bits = script.pop(0)
        if isinstance(bits, int):
            return httpx.Response(bits, text="out of order")
        return httpx.Response(200, text="".join(
            f"data: {json.dumps({'choices': [{'delta': b}]})}\n\n" for b in bits)
            + 'data: {"choices": [], "usage": {"cost": 0.5}}\n\ndata: [DONE]\n\n')

    def look_up(name, args):
        ran.append((name, args))
        time.sleep(slow)
        return "def fit(folds=5)"

    async def speak(text): spoken.append(text)
    async def hush(): pass
    real, brain.lookup.look_up = brain.lookup.look_up, look_up
    http = httpx.AsyncClient(transport=httpx.MockTransport(reply))
    code, results = brain.CODE, brain.RESULTS
    folds = call("search_code", {"text": "folds"})

    def reset(*replies):
        script[:] = replies
        for l in (sent, ran, spoken, logged):
            l.clear()

    async def think(question, *replies):
        reset(*replies)
        usage, trail = {}, []
        out = [p async for p in brain.think(http, question, (), usage, (), trail)]
        assert not script, f"replies not asked for: {script}"
        assert usage["cost"] == 0.5 * len(sent) and [t[:2] for t in trail] == ran
        return out

    # no Lookup needed: as before, one request
    assert await think("Subhi, what is recall?", words("Recall is a share. It is 78%.")) == ["", "Recall is a share.", "It is 78%."]
    assert await think("Subhi, hm?", words("-")) == []
    # arguments in fragments, two at once, and the stock sentence once and without the opener
    assert await think("Subhi, how many folds?", words("\n\n") + folds + call("read_function", {"name": "fit"}, 1),
                       call("read_results", {"topic": "study1"}), words("It uses 5 folds.")) == [code, "It uses 5 folds."]
    assert ran == [("search_code", {"text": "folds"}), ("read_function", {"name": "fit"}), ("read_results", {"topic": "study1"})]
    assert [m["role"] for m in sent[1]["messages"]] == ["system", "user", "assistant", "tool", "tool"]
    assert sent[1]["messages"][2]["tool_calls"][1] == {"id": "id1", "type": "function", "function": {
        "name": "read_function", "arguments": '{"name": "fit"}'}}
    assert sent[1]["messages"][4] == {"role": "tool", "tool_call_id": "id1", "content": "def fit(folds=5)"}
    assert sent[2]["messages"][-1] == brain.NO_MORE != sent[1]["messages"][-1]
    assert (await think("Subhi, the score?", call("read_results", {"topic": "study1"}), words("It is 5.")))[0] == results
    # the model announces the Lookup itself
    own = "I don't have that in my notes. Let me check the code."
    assert await think("Subhi, how many folds?", words(own) + folds, words("It uses 5 folds.")) == [
        code, "It uses 5 folds."]
    # "not in my notes" is only said after trying a Lookup, or after refusing one when told to look
    gap = "I don't have that in my notes."
    assert await think("Subhi, how many folds?", words(gap), folds, words("It uses 5 folds.")) == [code, "It uses 5 folds."]
    assert await think("Subhi, who paid?", words(gap), folds, words(gap)) == [code, gap]
    assert await think("Subhi, who paid?", words(gap), words(gap)) == ["", gap]
    assert await think("Subhi, check who paid.", words(gap), words(gap)) == [gap]
    assert await think("Subhi, how many folds?", words("Let me check the code.") + folds, words("It uses 5 folds.")) == [
        code, "It uses 5 folds."]
    # never more than three, even when four are asked for at once
    assert await think("Subhi, how many folds?", folds + call("search_code", {"text": "b"}, 1),
                       folds + call("search_code", {"text": "c"}, 1), words("It uses 5 folds.")) == [code, "It uses 5 folds."]
    assert len(ran) == 3 and "no lookups left" in sent[2]["messages"][-2]["content"]
    assert await think("Subhi, how many folds?", folds, folds, folds, folds, words("There are 5.")) == [code, "There are 5."]
    assert len(ran) == 3
    assert await think("Subhi, how many folds?", folds, folds, folds, folds, folds) == [code, brain.UNSURE] and len(ran) == 3
    assert await think("Subhi, how many folds?", folds, folds, folds, words("<｜DSML｜ calls>\n<｜DSML｜ invoke>")) == [
        code, brain.UNSURE]  # a call written out as text is never read aloud
    # broken arguments
    for broken in ('{"text": "fol', "", "[1]"):
        assert await think("Subhi, how many folds?", call("search_code", broken), folds, words("It uses 5 folds.")) == [
            code, "It uses 5 folds."]
        assert len(ran) == 1 and sent[1]["messages"][2]["tool_calls"][0]["function"]["arguments"] == "{}"
    # asked to check: no answer without a Lookup, but a Mention stays silent
    for asked in ("Subhi, check the folds.", "Subhi, can you verify that?", "Subhi, look it up.", "Subhi, look in the code for folds."):
        assert await think(asked, words("It uses 5 folds."), folds, words("I checked, and it uses 5 folds.")) == [
            code, "I checked, and it uses 5 folds."], asked
        assert sent[1]["messages"][-1] == brain.LOOK_NOW
    assert await think("I'll check with Subhi later.", words("-")) == [] and len(sent) == 1
    assert await think("Subhi, check the folds.", words("It uses 5."), words("It uses 5.")) == [brain.UNSURE]
    # a check it says it made, or will make, and did not
    for false in ("I checked the code, and it uses 5 folds.", "The code shows 5 folds.", "The recorded results say 5.",
                  "Let me look at that. It uses 5 folds."):
        assert await think("Subhi, how many folds?", words(false), folds, words("The code says 5 folds.")) == [
            code, "The code says 5 folds."], false
    assert await think("Subhi, how many folds?", words("It uses folds. I've checked the code."), folds, words("There are 5 folds.")) == [
        "", "It uses folds.", code, "There are 5 folds."]

    async def hear(question, *replies, then=0.15, named=True):
        reset(*replies)
        await subhi.on_text(question, named)
        await asyncio.sleep(then)
        return spoken[:]

    subhi = brain.Subhi(http, speak, hush, lambda: 2, lambda *a: logged.append(" ".join(map(str, a))))
    # past answers stay in view after their lines have gone
    assert await hear("Subhi, how many folds?", folds, words("It uses 5 folds.")) == [code, "It uses 5 folds."]
    for n in range(12):
        await subhi.on_text(f"line {n}", False)
    assert await hear("Subhi, what did you say earlier?", words("I said 5 folds.")) == [brain.OPENER, "I said 5 folds."]
    seen = sent[0]["messages"][1]["content"]
    assert '- Asked: "Subhi, how many folds?" You answered: "It uses 5 folds." You looked up: search_code \'folds\'' in seen, seen
    assert "line 1\n" not in seen and "line 2\n" in seen and "line 11\n" in seen
    # a wrong note is flagged, but only when something was looked up
    wrong = "My notes say 4 folds, but the code says 5."
    assert await hear("Subhi, check the folds.", folds, words(wrong)) == [code, "My notes say 4 folds,", "but the code says 5."]
    assert f"NOTE TO FIX: {wrong}" in logged, logged
    await hear("Subhi, how many folds?", words("My notes say 4 folds, but not why."))
    assert spoken and not any("NOTE TO FIX" in l for l in logged)
    await hear("Subhi, how many folds?", folds, words("My notes don't say, but the code says 5."))
    assert spoken and not any("NOTE TO FIX" in l for l in logged)
    # OpenRouter fails after "Let me check"
    assert await hear("Subhi, how many folds?", folds, 500) == [code, brain.UNSURE]
    assert await hear("Subhi, how many folds?", 500) == [brain.SORRY]
    # cancelled during a Lookup: told to stop, and a new question
    slow = 0.2
    assert await hear("Subhi, how many folds?", folds, words("It uses 5 folds."), then=0.1) == [code]
    assert await hear("Subhi, stop", then=0.4) == [] and not sent
    await hear("Subhi, how many folds?", folds, words("It uses 5 folds."), then=0.1)
    assert await hear("Subhi, what is recall?", words("Recall is a share."), then=0.4) == [brain.OPENER, "Recall is a share."]
    assert "folds" not in sent[0]["messages"][1]["content"].split("Just said")[1] and len(sent) == 1
    # an "okay", or an echo of Subhi's own voice, does not start the Lookup over
    reset(folds, words("It uses 5 folds."))
    await subhi.on_text("Subhi, how many folds?", True)
    await asyncio.sleep(0.1)
    await subhi.on_text("Let me check the code.", False)
    await asyncio.sleep(0.4)
    assert spoken == [code, "It uses 5 folds."] and len(ran) == 1, spoken
    # too slow
    brain.CONFIRM_BY = 2.1  # the question ended 2 s ago
    assert await hear("Subhi, how many folds?", folds, words("It uses 5 folds."), then=0.4) == [code, brain.LATE]
    brain.CONFIRM_BY = 8
    assert await hear("okay thanks", named=False) == []  # answered: needs the name again
    brain.lookup.look_up = real
    print("lookups ok")


async def main():
    await check_turns()
    await check_lookups()
    if "offline" in sys.argv:
        return
    notes = brain.NOTES.read_text()
    async with brain.client() as http:
        limit = asyncio.Semaphore(4)

        async def one(said, want):
            async with limit:
                usage, trail, first, t = {}, [], None, time.monotonic()
                out = []
                async for piece in brain.think(http, brain.tidy(said) if want else said, (), usage, (), trail):
                    first = first or time.monotonic() - t
                    out.append(piece)
                answer = " ".join(out).strip()
                invented = numbers(answer) - backed("\n".join([notes, *(t[2] for t in trail)])) - numbers(said)
                right = not answer if want is QUIET else bool(re.search(want, answer, re.I | re.S))
                return said, answer, right, invented, first, usage.get("cost", 0), trail

        rows = await asyncio.gather(*(one(*c) for c in CASES))
    for said, answer, right, invented, first, _, trail in rows:
        print("ok  " if right and not invented else "FAIL", said, "\n       ->", answer or "(silent)",
              f"  INVENTED {invented}" if invented else "", *(f"\n       looked up {brain.brief(*t[:2])}" for t in trail))
    good, invented = sum(r[2] for r in rows), sum(bool(r[3]) for r in rows)
    print(f"\n{good} of {len(rows)} right, {invented} with an invented number; first words after "
          f"{statistics.median(r[4] for r in rows if r[4]):.2f} s (median); "
          f"{sum(bool(r[6]) for r in rows)} looked something up; ${sum(r[5] for r in rows):.4f} in all")
    assert good >= 28 and not invented


if __name__ == "__main__":
    asyncio.run(main())
