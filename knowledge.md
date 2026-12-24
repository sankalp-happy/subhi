# TraceWeave

**In one line:** static analysis misses about a third of the calls a Python program really makes. TraceWeave asks whether AI can find them, and whether an AI agent can edit code safely with what it finds.

A final-year research project. This part is the test harness. It takes its static call graphs from TraceWeave-Core, a research repo that is not published yet.

**Why it matters:** coding tools and AI agents use a call graph (which function calls which) to decide what code to look at. If calls are missing, an edit can break code the tool never saw.

**Terms**
- Static analysis: reading the code without running it. We use two tools, PyCG and Pyright, and combine their answers.
- Runtime trace: a record of the calls that happened while the program ran.
- Precision: of the calls it claimed, how many are real. Recall: of the real calls, how many it found. F1 balances the two.

## Ground truth
We run the project's own test suite under a tracer, using the monitoring built into Python 3.12. It records every call and the line it came from. Nothing is labelled by hand or by an AI. It takes about 5 seconds on click.

Test subjects: click, a library for command-line tools (1,939 passing tests), and toolz, small functional helpers (180 passing tests).
- click: 283,608 calls recorded, 704 distinct caller-to-callee paths. Static analysis finds 487 of them, 69%, and misses 217.
- toolz: 121 paths. Static analysis finds 81, 67%, and misses 40.

Static analysis misses calls made through shared method names, properties, callbacks and functions passed as values.

## Study 1: does this line of code call that function?
1,034 questions sampled from click and toolz; 240 are real calls.

| who answers | precision | recall | F1 |
|---|---|---|---|
| static analysis, both tools | 0.94 | 0.78 | 0.85 |
| gpt-oss-20b | 0.76 | 0.91 | 0.83 |
| gpt-oss-120b | 0.74 | 0.96 | 0.83 |
| qwen3.8-27b | 0.80 | 0.82 | 0.81 |
| learned combiner | 0.91 | 0.84 | 0.87 |

- AI finds more real calls but also claims false ones. Static analysis is the reverse.
- The learned combiner has the best F1, 0.87. The AI models alone score 0.81 to 0.83, below static analysis at 0.85. The combiner is a logistic regression over the static tools' answers, the three AI answers and how the name is written. It was scored with 5-fold cross-validation, so it never saw the functions it was scored on.
- AI helps most in click, where names are shared. In toolz, static analysis was already strong and the AI models mostly added false claims.
- When several functions share a name, static recall falls to 0.62 and gpt-oss-120b reaches 0.90.
- Recall is 78% here but 69% in the ground truth, because Study 1 only asks about functions the code mentions by name.

## Study 2: can an AI agent rename a function safely?
The function's name is shared with other functions, so a plain find-and-replace breaks things. 9 tasks, all in click. A run passes only if click's full test suite still passes.

| model | text search (grep) | static analysis | runtime trace |
|---|---|---|---|
| gpt-oss-20b | 7 of 9 | 8 of 9 | 9 of 9 |
| gpt-oss-120b | 7 of 9 | 7 of 9 | 7 of 9 |
| qwen3.8-27b | 8 of 9 | 8 of 9 | 9 of 9 |

- All three models together: text search 22 of 27, static 23 of 27, runtime 25 of 27. Lines wrongly edited: 20, 8 and 4.
- Without AI, find-and-replace with a regex passes 0 of 9.
- With only 9 tasks this is a hint that runtime information helps, not proof.

## Earlier pilot
17 rename tasks where only the runtime trace sees some caller, done by a perfect editor (a script, not an AI) to find the ceiling. With static context it passes 1 of 17. With runtime added, 9 of 17, p = 0.008. On 123 control tasks both pass 108, as expected. The other 8 fail because the function is used as a value, such as stored in a dictionary, which no call graph records.

## Limits
- Only two projects, both pure Python, and few rename tasks.
- The trace only sees code the tests run.
- We make no claim about other languages or bigger codebases.

## How it is built
- Python 3.12 or later, git and pytest. Study models ran on Groq at temperature 0.
- A local web page demo (tw.py ui) shows the results and can run a rename and the tests live. Recorded results work offline.
- No AI judges the results: only the tracer and the test suite do.
