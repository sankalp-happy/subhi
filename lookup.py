"""Lookups: read-only checks in one local git repo.

Both sides are untrusted. The arguments come from a language model, so they are only ever compared with text already
read. The repo may be anyone's: its files are read, never run, never through a link, and secrets are masked as each file
is read, before anything else sees the text."""
import ast, difflib, html, importlib, math, os, re, stat, subprocess, time, warnings
from bisect import bisect_right
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from functools import cached_property
from pathlib import Path

CAP = 12000             # characters in any result
HITS = 12               # lines in a search result
BRIEF = 5500            # characters in Repo.brief()
FILE_MAX = 400_000      # bytes: longer files are data, or generated
REPO_MAX = 80_000_000   # bytes and files read from one repo, main code first
FILES_MAX = 20_000
READ_FOR = 25           # seconds: what a hostile repo can cost. A few thousand files take about four
PARSE_MAX = 600_000     # characters of Python parsed properly in one Lookup, the rest is read by indentation
CODE_FIRST, RESULTS_FIRST = "Let me check the code.", "Let me check the results."
RELATED = 4500          # characters in Repo.related()
INDEX_MAX = 1_500_000   # words, counted once per part, that Repo.related() can find, main code first: about 200 MB
FILLER = set("a an and are as at be by can code do does for from function how in is it its of on or that the their "
             "this to use used uses using was we what when where which who why with you".split())
TALK = FILLER | set("jarvis check verify confirm tell explain right correct actually say please look question project repo".split())
warnings.filterwarnings("ignore", category=SyntaxWarning)       # about the repo's code, not ours


# ---------------------------------------------------------------- which files

CODE = set("py pyi js mjs cjs jsx ts mts cts tsx vue svelte go rs rb rbi java kt kts scala c h cc cpp cxx hpp hh m mm cs fs swift php "
           "pl pm lua r jl ex exs erl hs ml clj dart sh bash zsh fish ps1 sql proto graphql sol zig nim groovy gradle tf".split())
DOCS, DATA = {"md", "mdx", "markdown", "rst", "txt", "adoc"}, {"json", "jsonl", "csv", "tsv", "xml", "ipynb", "log"}
BINARY = set("png jpg jpeg gif ico webp svg pdf psd zip gz bz2 xz tgz tar 7z jar war whl woff woff2 ttf otf eot mp3 mp4 wav ogg mov avi so "
             "dylib dll exe bin o a pyc class wasm sqlite sqlite3 db parquet pkl npy npz onnx pt h5 xls xlsx doc docx ppt pptx".split())
TESTS = re.compile(r"(^|/)(tests?|specs?|__tests__|testdata|fixtures|e2e|examples?|benchmarks?)/|(^|/)(test_|conftest\.)[^/]*$|[._-](test|spec)s?\.\w+$", re.I)
JUNK = re.compile(r"(^|/)(node_modules|bower_components|vendor|vendored|third[_-]?party|dist|\.?venv|site-packages|__pycache__|pods|\.yarn|\.git)/"
                  r"|(^|/)(package-lock\.json|npm-shrinkwrap\.json|pnpm-lock\.yaml|go\.sum|bun\.lockb)$"
                  r"|\.(lock|map|snap)$|[.-]min\.\w+$|_pb2(_grpc)?\.pyi?$|\.pb\.\w+$|\.g\.dart$|\.(generated|designer)\.\w+$", re.I)
GENERATED = re.compile(r"@generated\b|\bcode generated\b.{0,80}\bdo not edit|\b(auto-?generated|automatically generated) by\b", re.I)
KEY_FILE = re.compile(r"\.(pem|key|p12|pfx|p8|jks|keystore|kdbx|ppk|gpg|tfstate|tfvars)(\.backup)?$|(^|/)id_(rsa|dsa|ecdsa|ed25519)[^/]*$"
                      r"|(^|/)\.(ssh|aws|gnupg|kube)/", re.I)
SECRET_FILE = re.compile(r"(^|/)(\.env[^/]*|[^/]*\.env|\.?netrc|_netrc|\.pgpass|\.my\.cnf|\.npmrc|\.pypirc|\.htpasswd|\.git-credentials|\.dockercfg|\.vault[^/]*|kubeconfig"
                         r"|[^/]*(credentials?|secrets?)(\.(json|ya?ml|toml|ini|cfg|conf|xml|txt|csv|properties|enc|bak))?"
                         r"|(service[_-]?account|client_secret)[^/]*\.json)$|(^|/)\.docker/config\.json$", re.I)
EXAMPLE = re.compile(r"example|sample|template|\.dist$|\.defaults?$", re.I)


def ext(path):
    return os.path.splitext(path)[1][1:].lower()


def kind(path):
    """The order results are shown in: 0 code, 1 docs, 2 settings, pages and the rest, 3 tests and examples, 4 data."""
    if TESTS.search(path):
        return 3
    if path.startswith("."):
        return 2
    if ext(path) in CODE:
        return 0
    if ext(path) in DATA:
        return 2 if "/" not in path else 4
    docs = ext(path) in DOCS or path.rsplit("/", 1)[-1].lower().startswith("readme")
    return 1 if docs and "requirements" not in path.lower() else 2


def wanted(path):
    return not (ext(path) in BINARY or JUNK.search(path) or KEY_FILE.search(path)
                or (SECRET_FILE.search(path) and not EXAMPLE.search(path.rsplit("/", 1)[-1])))


def git(root, *args):
    """git's answer as bytes, or None. A repo's own config can name programs for git to run, so every way in is shut."""
    env = {k: os.environ[k] for k in ("PATH", "HOME") if k in os.environ} | {
        "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_OPTIONAL_LOCKS": "0", "GIT_NO_LAZY_FETCH": "1",
        "GIT_TERMINAL_PROMPT": "0", "GIT_PAGER": "cat", "GIT_CEILING_DIRECTORIES": str(root.parent), "LC_ALL": "C"}
    safe = ["core.fsmonitor=false", f"core.hooksPath={os.devnull}", "protocol.allow=never", "core.sshCommand=false", "credential.helper="]
    try:
        out = subprocess.run(["git", "--no-pager", *(x for s in safe for x in ("-c", s)), *args], cwd=root, env=env,
                             stdin=subprocess.DEVNULL, capture_output=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout if out.returncode == 0 else None


# ---------------------------------------------------------------- secrets

HIDDEN = "[secret hidden]"
KEY_BLOCK = re.compile(r"(-----BEGIN [A-Z0-9 ]{0,40}PRIVATE KEY(?: BLOCK)?-----)((?:(?!-----(?:BEGIN|END))[\w+/=\s\\\"',:.()#>*|;-])*)")
KNOWN = re.compile(r"""(?<![A-Za-z0-9])(?:
    sk-(?=[A-Za-z_-]{0,40}\d)[\w-]{20,} | [srp]k_(?:live|test)_\w{16,} | whsec_\w{16,} | gh[pousr]_\w{30,} | github_pat_\w{22,} | glpat-[\w-]{18,}
    | xox[a-z]-[\w-]{10,} | xapp-[\w-]{20,} | A[KS]IA[A-Z0-9]{16} | AIza[\w-]{30,} | ya29\.[\w-]{20,} | gsk_\w{20,} | hf_[A-Za-z0-9]{30,}
    | npm_[A-Za-z0-9]{30,} | pypi-[\w-]{40,} | SG\.[\w-]{16,99}\.[\w-]{16,} | shp[a-z]{2}_[a-fA-F0-9]{30,} | do[opr]_v1_\w{30,} | AGE-SECRET-KEY-\w{20,}
    | eyJ[\w-]{10,2000}\.eyJ[\w-]{10,2000}\.[\w-]{10,} | \d{8,10}:AA[\w-]{32,} )""", re.X)
LINK = re.compile(r"(://[^\s:/@\"'<>]{0,100}:)([^\s:/@\"'<>${}]{3,200})(?=@)|(hooks\.slack\.com/services/)([\w/]{20,})")
BEARER = re.compile(r"(\b(?:bearer|basic)[ \t]+)(?=[A-Za-z._~+/-]{0,60}\d)([\w.~+/-]{16,}=*)", re.I)
HINTS = ("secret token passw passphrase pwd key credential :// bearer basic hooks.slack sk- sk_ rk_ pk_ whsec_ ghp_ gho_ ghu_ ghs_ ghr_ "
         "github_pat glpat xox xapp akia asia aiza ya29 hf_ npm_ pypi- sg. shp dop_ doo_ dor_ eyj :aa").split()
# a name ending in one of these, then an equals sign, colon or the like. Matched without what comes before the word, which
# would take quadratic time on one endless word.
NAMED = (r"((secret|token|passw(?:or)?d|passphrase|(?<!\$)pwd|api[_-]?key|access[_-]?key|private[_-]?key|auth[_-]?key|encryption[_-]?key|credentials?)"
         r"(?:[_-]?(?:key|value|base|default)|[_-]?v?\d{1,3}){0,2}")
QUOTED = re.compile(NAMED + r"(?:[\"'`]?\]?(?:[ \t]*\??:[ \t]*[A-Za-z][\w.\[\]| ]{0,40})?[ \t]{0,20}[!:=]{1,3}>?|[\"'],)[ \t]{0,20}[rbuf]?)([\"'`])([^\s\"'`]{8,})(?=[\"'`])", re.I)
BARE = re.compile(NAMED + r"[\"']?[ \t]{0,20}(?:[:=]{1,2}|>)[ \t]{0,20})([^\s\"'`,;<>(){}\[\]]{8,})(?=[\s\"'`,;<)\\]|$)", re.I)


def lower(text):
    """Lower case, with every character still in its place: one letter's lower case is two characters long."""
    return text.replace("İ", "I").lower()


def secretive(word, value, quoted):
    """Does this literal look like a secret, rather than a setting's name, a placeholder or an expression?"""
    if value[0] in "$%<{*&?" or value.startswith(HIDDEN[:7]) or "://" in value or re.search(r"[#$%{]\{|\{\w*\}", value):
        return False
    if not quoted and re.fullmatch(r"[\d.,_]+|[A-Za-z_]\w*(\.[A-Za-z_]\w*)+", value):       # a number, or config.db.password
        return False
    if word[:2].lower() in ("pa", "pw") or word.lower() == "secret" and len(value) >= 20:    # these need not look random
        return True
    return bool(re.search(r"[^A-Za-z_./:-]", value)) or len(value) >= 16 and not re.search(r"[_./:-]", value)


def mask(text, code=True):
    """The text with secrets blanked out and every line still in its place. In code an unquoted value is an expression,
    such as token = next(it), and only taken for a secret if it is written like a shell's: API_KEY=..."""
    def block(m):
        body, runs = m[2], list(re.finditer(r"[A-Za-z0-9+/=]{24,}", m[2]))
        ended = text.startswith("-----END", m.end())
        if not runs or not ended and not re.fullmatch(r"[^A-Za-mo-qs-z]*|.*(Proc-Type|DEK-Info|Version):.*", body[:runs[0].start()], re.S):
            return m[0]     # the words alone, as in code that looks for a key
        end = len(body) if ended else runs[-1].end()
        return m[1] + HIDDEN + "\n" * body.count("\n", 0, end) + body[end:]

    def bare(m):
        prose = m.end() < len(m.string) and m.string[m.end()] == " " and "=" not in m[1] and not re.search(r"[^A-Za-z_./:-]", m[3])
        shell = m[2].isupper() and re.search(r"\w=$", m[1])
        return m[1] + HIDDEN if (shell or not code) and not prose and secretive(m[2], m[3], False) else m[0]

    low = lower(text)
    if "private key" in low:
        text = KEY_BLOCK.sub(block, text)
        low = lower(text)
    # the patterns are slow, so they only see lines with a word that hints at a secret
    starts = set()
    for hint in HINTS:
        at = low.find(hint)
        while at >= 0:
            starts.add(low.rfind("\n", 0, at) + 1)
            end = low.find("\n", at)
            at = low.find(hint, end) if end >= 0 else -1
    out, done = [], 0
    for start in sorted(starts):
        end = low.find("\n", start)
        end = len(text) if end < 0 else end
        line = KNOWN.sub(HIDDEN, text[start:end])
        line = LINK.sub(lambda m: (m[1] or m[3]) + HIDDEN, line)
        line = BEARER.sub(lambda m: m[1] + HIDDEN, line)
        line = QUOTED.sub(lambda m: m[1] + m[3] + HIDDEN if secretive(m[2], m[4], True) else m[0], line)
        line = BARE.sub(bare, line)
        out += [text[done:start], line]
        done = end
    return "".join(out) + text[done:]


# ---------------------------------------------------------------- one file

DEF = re.compile(r"""^[ \t]*(?:
    (?:(?:export|default|declare|pub(?:\([a-z]+\))?|public|private|protected|internal|static|async|abstract|final|override|open|sealed|data|unsafe|local)[ \t]+)*
      (?:function\*?|class|def|defp|defmodule|fn|func|fun|interface|struct|enum|trait|impl|type|module|object|protocol|extension)[ \t]+
      (?:\([^()\n]{0,80}\)[ \t]*)?(?:self\.)?([^\W\d][\w$]*)
  | (?:export[ \t]+)?(?:const|let|var)[ \t]+([\w$]+)[^=\n]{0,80}=[ \t]*(?:async[ \t]*)?(?:function\b|\(|[\w$]+[ \t]*=>)
  | (?:[\w<>\[\],.*&:]+[ \t]+){0,6}([\w$~]+)[ \t]*\([^;\n]{0,300}\)[^;=()\n]{0,80}\{[ \t]*$
)""", re.M | re.X)
NOT_NAMES = {"if", "for", "while", "switch", "catch", "return", "else", "elif", "with", "using", "lock", "match", "function", "foreach", "when", "until"}
SETTING = re.compile(r"^(?:export |const |static |final |public )*[A-Z][A-Z0-9_]+\b[^=\n(]{0,60}=(?!=).*", re.M)
BOILERPLATE = re.compile(r"copyright|licen[sc]e|spdx|coding[:=]|frozen_string_literal|eslint|pylint|noqa|@ts-|use strict|^typed: ", re.I)

# What defines something, in the languages where it can be read by name. The groups, joined by dots, are the name. A match that
# ends with "(" may only be a call: Marks.defines() looks at what follows the closing bracket. Tried on one line at a time.
LANG = {e: lang for lang, exts in {"js": "js mjs cjs jsx ts mts cts tsx vue svelte", "c": "c h cc cpp cxx hpp hh", "java": "java cs", "go": "go", "rs": "rs",
                                   "kt": "kt kts", "swift": "swift", "php": "php", "rb": "rb rbi", "sh": "sh bash zsh"}.items() for e in exts.split()}
MODS = (r"[ \t]*(?:(?:@\w+|export|default|declare|abstract|async|const|constexpr|public|private|protected|internal|fileprivate|static|final|sealed|partial|readonly|unsafe"
        r"|override|virtual|open|data|inline|value|inner|suspend|operator|infix|tailrec|external|companion|expect|actual|annotation|enum|extern|pub|mutating|nonmutating"
        r"|convenience|required|indirect|dynamic|nonisolated|class|get|set)(?:\([\w:., ]{0,60}\))?(?:[ \t]+\"C\")?[ \t]+)*")
CALL = (r"|[ \t]*(?!(?:return|else|throw|new|delete|goto|case|await|yield|do)\b)(?:[\w:<>,*&\[\]?.@]+[ \t]+){0,8}[*&]*"
        r"((?:\w+(?:<[\w, ]{0,60}>)?::)*~?(?:operator[^\w\s(]{1,3}|\w+))[ \t]*(?:<[^()\n]{0,80}>[ \t]*)?\(")
DEFS = {lang: re.compile(p.replace("MODS", MODS)) for lang, p in {
    "js": r"MODS(?:function\b[ \t]*\*?[ \t]*|(?:class|interface|enum|namespace|module)[ \t]+|type[ \t]+(?=[\w$]+[ \t]*[<=]))([\w$]+)"
          r"|[ \t]*(?:(?:export|const|let|var|public|private|protected|static|readonly|override)[ \t]+)*(?:(?:module\.)?exports\.)?([\w$.#]+)"
          r"[ \t]*(?::(?:[^=\n]|=>){0,200}=|[:=])[ \t]*(?:(?:React\.)?(?:useCallback|memo|forwardRef)(?:<[^()\n]{0,80}>)?\([ \t]*)?(?:async\b[ \t]*)?"
          r"(?:<[^()\n]{0,80}>[ \t]*)?(?:function\b|[\w$]+[ \t]*=>|\()"
          r"|(?:export[ \t]+)?(?:const|let|var)[ \t]+([\w$]+)[^=\n]{0,200}=(?![=>]).*[({\[][ \t]*$"      # settings, stores and schemas, not in a function
          r"|[ \t]+(?:(?:public|private|protected|static|async|override|readonly|get|set)[ \t]+|\*[ \t]*)*([\w$#]+)[ \t]*(?:<[^()\n]{0,200}>[ \t]*)?\(",
    "c": r"[ \t]*#[ \t]*define[ \t]+(\w+)(?=\()|[ \t]*(typedef)[ \t]+(?:struct|union|enum)\b[^;()*\n]*$"
         r"|MODS(?:class|struct|union|enum|namespace)[ \t]+(?:(?:[A-Z][A-Z0-9_]+(?:\([^()\n]{0,80}\))?|\[\[[^\[\]\n]{0,80}\]\])[ \t]+)?([\w:]+)(?=[^;()=*&\n]*(?:\{|$))" + CALL,
    "java": r"MODS(?:class|interface|enum|@interface|struct|namespace|record(?:[ \t]+(?:class|struct))?)[ \t]+([\w.]+)" + CALL,
    "go": r"func[ \t]+(?:\([ \t]*(?:\w+[ \t]+)?\*?[ \t]*(\w+)[^()\n]{0,100}\)[ \t]*)?(\w+)|type[ \t]+(\w+)|[ \t]+(\w+)[ \t]+(?:struct|interface)[ \t]*\{[ \t]*$",
    "rs": r"MODS(?:fn|struct|enum|union|trait|mod|type|macro_rules!)[ \t]+(\w+)"
          r"|[ \t]*(?:unsafe[ \t]+)?impl(?><.{0,200}?(?<!-)>(?=[ \t]))?[ \t]++(?>.{0,200}?[ \t]for[ \t]+)?&?(?:'\w+[ \t]+)?(?:mut[ \t]+)?(?:\w+::)*(\w+)",
    "kt": r"MODS(?:(?:(?:fun[ \t]+)?interface|class|object|typealias)[ \t]+(\w+)|fun[ \t]+(?:<[^()\n]{0,100}>[ \t]*)?(?:([\w.]+)(?:<[^()\n]{0,100}>)?\??\.)?(\w+))",
    "swift": r"MODS(?:(?:class|struct|enum|protocol|extension|actor|typealias|func)[ \t]+([\w.]+|[^\w\s(]{1,3})|(init|subscript)[?!]?(?:<[^()\n]{0,80}>)?(?=\()|(deinit)\b"
             r"|(?:lazy[ \t]+)?var[ \t]+(\w+)[ \t]*:[^={\n]+\{[ \t]*$)",
    "php": r"MODS(?:class|interface|trait|enum|function)[ \t]+&?(\w+)",
    "rb": r"[ \t]*(?:(?:private|protected|public|private_class_method|module_function)[ \t]+)?(?:(?:class|module)[ \t]+([\w:]+)|def[ \t]+(?:self\.)?([\w.]+[?!]?|[^\w\s(]{1,3}))",
    "sh": r"[ \t]*(?:function[ \t]+)?([\w:.-]+)[ \t]*\([ \t]*\)[ \t]*(?=[{(#]|$)|[ \t]*function[ \t]+([\w:.-]+)",
}.items()}
NOT_DEFS = NOT_NAMES | {"extends", "implements", "super", "do", "try", "synchronized", "sizeof", "defined", "await", "new", "typeof"}
LEAD = re.compile(r"//|/?\*|#|@[\w.:]+[ \t]*(?:\(.*)?$|\[.*\]$|template[ \t]*<[^;{]*$")
BODY = re.compile(r"[^;{}()=\n]{0,200}(?:\n[ \t]+(?:throws|where|const|noexcept|override)\b[^;{}()=\n]{0,200})?(?:=>|\n?[ \t]*\{)|\s{0,80}:[^;{}=?]{0,1000}\{")
# Brackets, and the comments and strings to skip on the way. Each branch starts with a plain character, which keeps the search fast,
# and matches even when the end is missing, which keeps it linear.
SLASHED, DOUBLE = r"//(?<!://)[^\n]*|/\*(?:[^*]|\*(?!/))*+(?:\*/)?", r'"(?:[^"\\\n]|\\[\s\S])*+"?'
SINGLE, LINES = r"'(?<!\w')(?:[^'\\\n]|\\[\s\S])*+'?", r"\\[\s\S]|" + r"""'(?<!\w')[^'\\]*+(?:\\[\s\S][^'\\]*+)*+'?|"(?:[^"\\]|\\[\s\S])*+"?"""
TOKENS = {
    "js": SLASHED + r"|/(?:(?<=[(,=:\[!&|?{]/)|(?<=[(,=:\[!&|?{] /)|(?<=return /))(?:[^\\/\[\n]|\\.|\[(?:[^\]\\\n]|\\.)*+\]?)*+/?"
          + "|" + DOUBLE + "|" + SINGLE + r"|`(?:[^`\\]|\\[\s\S])*+`?|[(){}\[\]]",
    "php": SLASHED + r"|#(?!\[)[^\n]*|" + LINES + r"|[(){}\[\]]",
    "sh": r"#(?<=[\s;]#)[^\n]*|" + LINES + "|[{}]",                   # not round ones: a case has them alone
    "": SLASHED + r"|#[ \t]*el(?:se|if)\b(?:[^#]|#(?![ \t]*endif))*+"      # one side of an #if is enough
        r'|"""(?:[^"]|"(?!""))*+(?:""")?|"(?<=r#")(?:[^"]|"(?!#))*+(?:"#)?|"(?<=R")\((?:[^)]|\)(?!"))*+(?:\)")?|"(?<=@")[^"]*+(?:""[^"]*+)*+"?|'
        + DOUBLE + r"|'(?:\\[^\n]{1,10}?'|[^\\'\n]')?|`[^`]*+`?|[(){}\[\]]"}
TOKENS = {lang: re.compile(p) for lang, p in TOKENS.items()}


class Marks:
    """What a file's brackets say about where things end. Empty if they don't balance: then something was misread, or is broken."""

    def __init__(self, text, lang):
        self.text, self.lang = text, lang
        self.ends = {}          # line: (last line of what its brackets open, whether that is a brace)
        self.partner = {}       # place of a bracket: place of the one that closes it
        self.quiet = set()      # lines that begin inside a comment or string
        if lang and lang != "rb" and not self.scan():
            self.ends, self.partner, self.quiet = {}, {}, set()

    def scan(self):
        text, stack, line, at = self.text, [], 1, 0
        for m in TOKENS.get(self.lang, TOKENS[""]).finditer(text):
            line += text.count("\n", at, m.start())
            at, end = m.span()
            c = text[at]
            if c in "([{":
                stack.append((c, line, at))
            elif c in ")]}":
                if not stack or stack[-1][0] + c not in ("()", "[]", "{}"):
                    return False
                _, opened, place = stack.pop()
                self.ends[opened] = line, c == "}"
                self.partner[place] = at
            elif more := text.count("\n", at, end):
                if end == len(text):
                    return False        # never closed
                self.quiet.update(range(line + 1, line + more + 1))
        return not stack

    def defines(self, m, start, line):
        """The name that a match of DEFS defines, or ""."""
        name = ".".join(filter(None, m.groups()))
        if name in NOT_DEFS:
            return ""
        if m[0][-1] == "(":
            close = self.partner.get(start + m.end() - 1)
            if not (BODY.match(self.text, close + 1) if close else re.search(r"\)[^;=()]{0,80}\{[ \t]*$|=>", line)):
                return ""
        if name == "typedef":           # typedef struct {...} Name;
            close = self.partner.get(self.text.find("{", start, start + 300), len(self.text))
            m = re.compile(r"\}[ \t]*(\w+)").match(self.text, close)
            return m[1] if m else ""
        return re.sub(r"<[^<>]*>", "", name).replace("::", ".").replace(".prototype.", ".")


def key(name):
    """'ml.py', 'Bundle.callers()' and 'cross val' in one form, so they can be compared: lower case, letters, digits, dots."""
    name = re.sub(r"(?<=\w)\(.*", "", name.lower(), flags=re.S)
    return re.sub(r"[^\w.]|_", "", re.sub(r"[:/#>\\]+", ".", name)).strip(".")


def short(text, n=120):
    text = " ".join(text.split())
    return text if len(text) <= n else text[:n].rsplit(" ", 1)[0] + "..."


class File:
    """One file's text, already masked, and what is defined in it: [(dotted name, first line, last line, docstring's first line)]."""

    def __init__(self, path, text):
        self.path, self.kind, self.ext = path, kind(path), ext(path)
        self.code = self.ext in CODE or self.ext in ("html", "htm") or text.startswith("#!")
        if self.kind == 2 and text.startswith("#!") and path[0] != ".":
            self.kind = 0
        self.markdown = self.ext in ("md", "mdx", "markdown")
        self.lang = LANG.get(self.ext) or ("sh" if self.ext not in CODE and re.match(r"#!.*sh\b", text) else "")
        self.text = mask(text, self.code and self.ext not in ("sh", "bash", "zsh", "fish") and not re.match(r"#!.*sh\b", text))
        self.lower = lower(self.text)
        self.size = len(self.text)

    @cached_property
    def lines(self):
        return self.text.split("\n")

    @cached_property
    def names(self):
        """Everything defined here, quickly: enough to know which files are worth parsing."""
        if self.markdown:
            return [d[0] for d in self.rough]
        if self.lang:
            return [d[0].rsplit(".", 1)[-1] for d in self.rough[:5000]]
        found = [a or b or c for a, b, c in DEF.findall(self.text) if c not in NOT_NAMES] if self.code else []
        return found[:5000]

    @cached_property
    def keys(self):
        return {key(n) for n in self.names}

    @cached_property
    def rough(self):
        """Definitions by indentation, for any language, and by brackets where they are known. A Markdown heading defines its section."""
        out, open_, last, lead, fence, at = [], [], 0, 0, "", 0
        marks = Marks(self.text, self.lang)
        # open_: [depth, place in out, line its brackets end on, whether that ends it, is it a function in C or the like]

        def close(depth, chained=False):
            while open_ and n > open_[-1][2] and (open_[-1][0] >= depth or open_[-1][3] and not chained):
                out[open_.pop()[1]][2] = last

        if not self.code and not self.markdown:
            return out
        ends = defaultdict(list)        # in Ruby: {depth: lines with an "end" there}
        for n, line in enumerate(self.lines if self.lang == "rb" else (), 1):
            if re.match(r"[ \t]*end\b", line):
                ends[len(line) - len(line.lstrip())].append(n)
        for n, line in enumerate(self.lines, 1):
            start, at = at, at + len(line) + 1
            bare = line.strip()
            if not bare:
                lead = 0
                continue
            if n in marks.quiet:
                last = n
                continue
            call = False
            if self.markdown:
                if bare.startswith(("```", "~~~")):
                    fence = "" if fence == bare[:3] else fence or bare[:3]
                m = re.match(r"(#{1,6})[ \t]+(.+)", line[:300]) if not fence else None
                depth, name = (len(m[1]), m[2].strip("# \t*`")) if m else (0, "")
            else:
                depth = len(line) - len(line.lstrip())
                close(depth + (bare[0] in "{)}]" or bool(self.lang) and bare[:5] == "where"), bare[0] == ".")      # a bracket belongs to what is open at its own depth
                if self.lang:
                    m = DEFS[self.lang].match(line[:400])
                    name = marks.defines(m, start, line[:400]) if m else ""
                    call = bool(name) and m[0][-1] == "(" and self.lang in ("c", "java")
                    if call and open_ and open_[-1][4]:         # LIST_FOREACH(x, y) { inside a function
                        name = ""
                else:
                    m = DEF.match(line[:400])
                    name = m[m.lastindex] if m and m[3] not in NOT_NAMES else ""
            if name:
                if self.markdown:
                    close(depth)
                prefix = out[open_[-1][1]][0] + "." if open_ and not self.markdown else ""
                open_ = open_[:50]              # deeper than any real code
                end = 0
                if self.lang == "rb":
                    after = next((l for l in self.lines[n:n + 50] if l.strip()), "")
                    there = ends[depth][bisect_right(ends[depth], n):][:1] if len(after) - len(after.lstrip()) > depth or after.strip() == "end" else ()
                    end = there[0] if there else 0
                open_.append([depth, len(out), end, False, call])
                out.append([prefix[-200:] + name, lead or n, n, ""])
            if open_ and n in marks.ends and marks.ends[n][0] >= open_[-1][2]:
                end, brace = marks.ends[n]
                open_[-1][2:4] = end, brace and self.lines[end - 1].rstrip().endswith(("}", ";", ")"))
            comment = not self.markdown and bare.startswith(("@", "//", "/*", "*", "#", "--"))
            if self.lang:       # @State var x and #include are not about the next line, but [HttpGet] and template <T> are
                comment = bool(LEAD.match(bare[:400])) and not (self.lang == "c" and bare[0] == "#")
                if comment and n in marks.ends:         # @Component({, and what it holds
                    marks.quiet.update(range(n + 1, marks.ends[n][0] + 1))
            lead = (lead or n) if comment else 0
            last = n
        n = math.inf
        close(-1)
        return out

    @cached_property
    def exact(self):
        """Definitions as Python itself sees them, or by indentation if it can't read the file."""
        if self.ext not in ("py", "pyi"):
            return self.rough
        out = []

        def walk(node, prefix):
            for child in ast.iter_child_nodes(node):
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    first = min([child.lineno] + [d.lineno for d in child.decorator_list])
                    out.append((prefix + child.name, first, child.end_lineno, short((ast.get_docstring(child) or "").split("\n")[0])))
                    walk(child, f"{prefix}{child.name}.")
                elif isinstance(child, (ast.stmt, ast.ExceptHandler, ast.match_case)):
                    walk(child, prefix)
        try:
            walk(ast.parse(self.text), "")
        except (SyntaxError, ValueError, RecursionError, MemoryError):
            return self.rough
        return out

    @cached_property
    def about(self):
        """What the file is for, in a few words: its title, its opening comment or docstring, or else what it defines."""
        head = self.text[:3000].lstrip()
        if self.markdown and self.names:
            return short(self.names[0], 90)
        if self.kind == 1 or self.markdown:
            title = next((l for l in plain(head).split("\n") if l.strip("=-~* \t")), "")
            return short(title.strip("# "), 90)
        lines = head.split("\n")
        while lines and (not lines[0].strip() or lines[0].startswith("#!") or len(lines[0]) < 200 and BOILERPLATE.search(lines[0])):
            lines.pop(0)
        head, said = "\n".join(lines), ""
        if m := re.match(r"[rRuU]?(\"\"\"|''')(.*?)(?:\1|\n[ \t]*\n|\Z)", head, re.S):
            said = m[2]
        elif re.match(r"/\*|//|#(?!include|define|if|pragma|\[)|--|<!--", head):
            for line in lines:
                bare = line.strip()
                if not bare.startswith(("//", "/*", "*", "#", "--", "<!--")) or said and not bare.strip("/*#-<!> "):
                    break
                said += " " + bare.strip("/*#-<!> =")
        if len(said.strip()) > 8 and not BOILERPLATE.search(said):
            return short(said)
        names = [n for n in dict.fromkeys(self.names) if not n.startswith("_")]
        return short("defines " + ", ".join(names[:6])) if names and self.kind != 2 else ""


def plain(text):
    """Markdown as plain text: no HTML, images, badges, code blocks or link targets."""
    text = re.sub(r"\A---\n.{0,2000}?\n---\n|<!--.*?(?:-->|\Z)", "", text[:20000], flags=re.S)
    text = re.sub(r"^[ \t]*(```|~~~).*?(?:^[ \t]*\1[^\n]*$|\Z)", "", text, flags=re.S | re.M)
    text = re.sub(r"</?[a-zA-Z][^<>]{0,600}>", "", text)
    text = re.sub(r"!\[[^\[\]]{0,300}\](\([^()]{0,600}\)|\[[^\[\]]{0,100}\])", "", text)
    text = re.sub(r"\[([^\[\]]{0,300})\](\([^()]{0,600}\)|\[[^\[\]]{0,100}\])", r"\1", text)
    text = re.sub(r"^(\[[^\[\]]{1,100}\]:.*|[|:\- \t=*_]+)$\n?", "", text, flags=re.M)
    text = re.sub(r"\*\*|`", "", html.unescape(text))
    return re.sub(r"\n\s*\n", "\n\n", re.sub(r"[ \t]+", " ", text)).strip()


def terms(text):
    """The words of code or speech in one form: "openRepo", "open_repo" and "opened repos" share open and repo."""
    out = []
    for word in re.findall(r"[^\W_]+", re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", text).lower()):
        if len(word) > 4:
            word = re.sub(r"(?<=[a-z]{3})(ings?|ed|ers?|es|s|e)$", "", word)
            word = word[:-1] if word[-1] == word[-2] else word      # running, run
        out.append(word)
    return out


# ---------------------------------------------------------------- the repo

def tool(name, description, arg, about, **extra):
    return {"type": "function", "function": {"name": name, "description": description, "parameters": {
        "type": "object", "properties": {arg: {"type": "string", "description": about, **extra}},
        "required": [arg], "additionalProperties": False}}}


class Repo:
    """A read-only view of one local git repo. adapter: the name of a module in adapters/, chosen by us, never by the repo."""

    def __init__(self, path, name=None, adapter=None):
        if adapter and not adapter.isidentifier():
            raise ValueError("an adapter is the name of a module in adapters/")
        self.path = Path(path).expanduser().resolve()
        self.name = name or self.path.name
        listed = git(self.path, "ls-files", "-s", "-z")
        if listed is None:
            raise ValueError(f"{self.path.name} is not a git repo I can read")
        self.tracked = []       # ordinary files only: no links (mode 120000) and no submodules (160000)
        for entry in listed.split(b"\0"):
            mode, _, file = entry.partition(b" ")[0], *entry.partition(b"\t")[1:]
            file = os.fsdecode(file)
            if mode.startswith(b"100") and file.isprintable() and self.inside(file):
                self.tracked.append(file)
        self.tracked = sorted(set(self.tracked), key=lambda p: (kind(p), p.count("/"), p))
        self.readable = [p for p in self.tracked if wanted(p)]
        head = (git(self.path, "rev-parse", "--short", "--verify", "-q", "HEAD") or b"").decode(errors="replace").strip()
        self.commit = head if re.fullmatch(r"[0-9a-f]{4,64}", head) else ""

        self.seen = {}          # path: (what lstat said, File or None if it is not to be read)
        self.run = {"search": (self.search, "text"), "read": (self.read, "name")}
        self.checking = {"search": CODE_FIRST, "read": CODE_FIRST}
        self.tools = [
            tool("search", "Find where something is in the project's code, docs and settings. Returns matching lines with file, line number "
                 "and function. Use it when you don't know which file or function to read.",
                 "text", "A word or short phrase likely to be there, such as a setting's name or 'retry'."),
            tool("read", "Read one function, method, class or whole file by its name. Code settles how something works. For a long document, name "
                 "a section too.", "name", "Such as 'parse_args', 'Config.load', 'server.py', 'README.md: Install', or 'server.py:120' for the "
                 "part around line 120.")]
        self.note = ""
        if adapter:
            module = importlib.import_module(f"adapters.{adapter}")
            self.note = getattr(module, "NOTE", "")
            for name, schema, run, sentence in module.tools(self):
                self.tools.append(schema)
                self.run[name], self.checking[name] = (run, schema["function"]["parameters"]["required"][0]), sentence
        self.read_all()
        self.related("get the index ready")

    # ------------------------------------------------------------ reading, safely

    @staticmethod
    def inside(file):
        parts = file.split("/")
        return bool(file) and "\\" not in file and not {"", ".", ".."} & set(parts) and ".git" not in file.lower().split("/")

    def raw(self, file, limit=FILE_MAX):
        """The bytes of an ordinary file inside the repo. Raises OSError for anything else, or if it is over the limit."""
        if not self.inside(file):
            raise OSError("not a path inside the repo")
        full = os.path.join(self.path, file)
        if os.path.realpath(full) != full:      # it, or a folder above it, is a link
            raise OSError("a link")
        if not stat.S_ISREG(os.lstat(full).st_mode):            # before opening: opening a pipe or device can hang or act
            raise OSError("not an ordinary file")
        # and macOS refuses a link anywhere in the path as part of opening it, in case one was swapped in since
        fd = os.open(full, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC | getattr(os, "O_NOFOLLOW_ANY", os.O_NOFOLLOW))
        with os.fdopen(fd, "rb") as f:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
                raise OSError("not an ordinary file, or too big")
            return f.read(limit)

    def load(self, file):
        """A File, or None if it is binary, minified or generated."""
        try:
            data = self.raw(file)
        except (OSError, ValueError):
            return None
        wide = data[:2] in (b"\xff\xfe", b"\xfe\xff")
        if b"\0" in data and not wide:
            return None
        text = data.decode("utf-16" if wide else "utf-8-sig", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
        if len(text) > 5000 and len(text) / (text.count("\n") + 1) > 500 or GENERATED.search(text[:600]):
            return None
        return File(file, text)

    def current(self, file):
        """The File as it is now, or None if there is nothing to read. It is only read again if it has changed."""
        try:
            s = os.lstat(os.path.join(self.path, file))
            now = (s.st_ino, s.st_dev, s.st_mode, s.st_size, s.st_mtime_ns, s.st_ctime_ns)
        except (OSError, ValueError):
            now = None          # deleted since
        if file not in self.seen or self.seen[file][0] != now:
            self.seen[file] = now, now and self.load(file)
        return self.seen[file][1]

    def read_all(self):
        """Read everything once, so that no Lookup has to wait for it, within limits, since the repo may be huge or hostile."""
        stop, size = time.monotonic() + READ_FOR, 0

        def first(file):
            nonlocal size
            if time.monotonic() < stop and size < REPO_MAX and (f := self.current(file)):
                size += f.size
                f.keys
        with ThreadPoolExecutor(16) as pool:    # macOS checks each file the first time it is opened: 3 ms, but many at once
            list(pool.map(first, self.readable[:FILES_MAX]))
        read = [p for p in self.readable if p in self.seen]
        self.readable, self.partial = read, len(read) < len(self.readable)

    def files(self):
        """Every readable file as it is now, main code first."""
        return [f for p in self.readable if (f := self.current(p))]

    # ------------------------------------------------------------ search

    def search(self, text):
        phrase = " ".join(lower(text).split()).strip("\"'` ")
        if not phrase:
            return "Give a word or short phrase to look for."
        files, hits, count = self.files(), [], 0        # hits: (file, line number or None, start of the line, does it define something)
        for f in files:
            at, before = f.lower.find(phrase), len(hits)
            most = 500 if len(hits) < 20_000 else 3         # a line or two is enough once there are this many
            while at >= 0 and len(hits) - before < most:
                start = f.lower.rfind("\n", 0, at) + 1
                end = f.lower.find("\n", at)
                line = f.text[start:min(start + 200, end if end >= 0 else f.size)]
                hits.append((f, None, start, bool(DEF.match(line) or SETTING.match(line) or f.markdown and line.startswith("#"))))
                at = f.lower.find(phrase, end) if end >= 0 else -1
            count += len(hits) - before + (f.lower.count(phrase, at) if at >= 0 else 0)
        head = f'{count} lines contain "{phrase}"' if count != 1 else f'1 line contains "{phrase}"'
        hits.sort(key=lambda h: (h[0].kind, not h[3]))          # definitions and settings first
        if not hits:
            telling = [w for w in re.findall(r"[^\W_]+", phrase) if w not in FILLER]
            if len(telling) == 1 and telling[0] != phrase:      # "what is recall?"
                return self.search(telling[0])
            hits, count = self.loosely(files, phrase)
            head = f'No line contains "{phrase}" exactly. {count} lines match some of the words, best first'
        named = [f.path for f in files if phrase.replace(" ", "") in f.path.lower()] if len(phrase) > 3 else []
        named = "Files with that name: " + ", ".join(named[:6]) + (f" and {len(named) - 6} more" if len(named) > 6 else "") if named else ""
        tail = [f"[This repo is very large: only its first {len(files):,} files were searched.]"] if self.partial else []
        if not hits:
            return "\n".join([named] * bool(named) + [f'Nothing in {self.name} matches "{phrase}". Try one distinctive word, or a function name.'] + tail)
        # leave room for docs beside code, and for more than one file
        chosen, rest, per_kind, per_file = [], [], Counter(), Counter()
        for h in hits:
            f = h[0]
            if len(chosen) < HITS and per_kind[f.kind] < (8, 4, 2, 2, 1)[f.kind] and per_file[f.path] < 4:
                chosen.append(h)
                per_kind[f.kind] += 1
                per_file[f.path] += 1
            elif len(rest) < HITS:
                rest.append(h)
        chosen = sorted((chosen + rest)[:HITS], key=lambda h: h[0].kind)
        out = []
        for f, n, start, _ in chosen:
            n = n or f.text.count("\n", 0, start) + 1
            line = f.lines[n - 1]
            at = max(0, f.lower[start:start + len(line)].find(phrase) - 100) if len(line) > 240 else 0
            where = ""
            for name, first, last, _ in f.rough:                # outer before inner, so the innermost wins
                where = name if first <= n <= last else where
            out.append(f"{f.path}:{n}: {line[at:at + 240].strip()}" + (f"   [in {where[:80]}]" if where else ""))
        more = f", {count - len(out)} left out" if count > len(out) else ""
        return "\n".join([f"{head}{more}:"] + out + [named] * bool(named) + tail)

    def loosely(self, files, phrase):
        """Lines that share words with the phrase, best first, and how many there are."""
        words = {re.sub(r"(ing|ed|es|s)$", "", w) if len(w) > 5 else w for w in re.findall(r"[^\W_]+", phrase)
                 if w not in FILLER and len(w) > 1}
        words = set(sorted(words, key=len)[-12:])
        within = [(f, {w for w in words if w in f.lower or w in f.path.lower()}) for f in files]
        rarity = {w: 1 / n for w, n in Counter(w for _, ws in within for w in ws).items()}
        within = [(f, ws) for f, ws in within if ws and 2 * len(ws) >= len(words)]
        # ponytail: only the most promising files are looked at line by line, which keeps thousands of files quick
        within.sort(key=lambda x: (-len(x[1]), -sum(rarity[w] for w in x[1]), x[0].kind))
        hits, left = [], 5_000_000
        for f, ws in within[:40] + [x for x in within[40:] if x[0].kind == 1][:10]:
            left -= f.size
            if left < 0:
                break
            nearby, found, start, defs, open_ = defaultdict(set), [], 0, f.rough, []
            i = 0
            for n, line in enumerate(f.lower.split("\n"), 1):
                while i < len(defs) and defs[i][1] <= n:
                    open_.append(defs[i])
                    i += 1
                while open_ and open_[-1][2] < n:
                    open_.pop()
                if has := {w for w in ws if w in line}:
                    place = open_[-1][1] if open_ else -(n // 25)       # its function, or the lines around it
                    nearby[place] |= has
                    found.append((n, start, has, place))
                start += len(line) + 1
            in_path = {w for w in ws if w in f.path.lower()}
            for n, start, has, place in found:
                near = nearby[place] | in_path
                if 2 * len(near) >= len(words):
                    hits.append((-len(has) - len(near), -sum(rarity[w] for w in has), f.kind, len(hits), (f, n, start, False)))
        return [h[-1] for h in sorted(hits, key=lambda h: h[:4])], len(hits)

    # ------------------------------------------------------------ what probably answers it, found before the model is asked

    @cached_property
    def index(self):
        """Every function, class opening and section: ([(File, name, first line, last line, length)], {term: {place: weight}})."""
        parts, where, size = [], defaultdict(dict), 0
        for f in self.files():
            if f.kind == 4 or not f.text.strip():
                continue
            # each line belongs to the innermost thing it is in; what is left over, such as settings, goes in blocks
            owner = [None] * len(f.lines)
            for i, (_, first, last, _) in enumerate(f.rough):
                owner[first - 1:last] = [i] * (last - first + 1)
            start = 0
            while start < len(owner) and size < INDEX_MAX:
                end = start + 1
                while end < len(owner) and owner[end] == owner[start] and end - start < 60:
                    end += 1
                text = "\n".join(f.lines[start:end])
                if text.strip():
                    name = f.rough[owner[start]][0] if owner[start] is not None else ""
                    count = Counter(terms(text))
                    length = sum(count.values())
                    for t in terms(f"{name[-100:]} {f.path[-100:]}"):     # what it is called says most about it
                        count[t] += 3
                    size += len(count)
                    for t, n in count.items():
                        where[t][len(parts)] = n
                    parts.append((f, name, start + 1, end, length))
                start = end
        return parts, where

    def related(self, question, before=""):
        """The parts of the repo that share the most telling words with the question (BM25), or "" if none do. Never raises.
        before: what was last asked, for a question like "how does it do that?"."""
        try:
            words = [w for w in re.findall(r"[^\W_]+", question[:1000]) if w.lower() not in TALK]
            if len(words) < 3:
                words += [w for w in re.findall(r"[^\W_]+", before[:300]) if w.lower() not in TALK]
            return self.rank(words, RELATED)
        except Exception as e:
            print(f"  (the quick search failed: {e!r})", flush=True)
            return ""

    def rank(self, words, room):
        parts, where = self.index
        asked = Counter(set(t for w in words for t in terms(w)))
        for a, b in zip(words, words[1:]):      # "trace weave" was TraceWeave
            asked.update(t for t in terms(a + b) if t in where)
        usual = sum(p[4] for p in parts) / max(len(parts), 1)
        score = Counter()
        for t in asked:
            found = where.get(t, {})
            rare = math.log(1 + (len(parts) - len(found) + 0.5) / (len(found) + 0.5))
            for i, n in found.items():
                score[i] += rare * n * 2.2 / (n + 1.2 * (0.25 + 0.75 * parts[i][4] / usual))
        for i in score:
            score[i] *= (1, 1, 0.7, 0.4)[parts[i][0].kind]
        out = []
        for i, _ in score.most_common(12):
            f, name, first, last, _ = parts[i]
            if self.current(f.path) is not f:       # changed since: a Lookup will read it as it is now
                continue
            text = f"[{f.path}, lines {first} to {last}{': ' + name if name else ''}]\n" + cut("\n".join(f.lines[first - 1:last]), 1800, "[...]")
            if len(text) > room:
                continue
            room -= len(text)
            out.append(text)
        return "\n\n".join(out)

    # ------------------------------------------------------------ read

    def read(self, name):
        files, want = self.files(), key(name)
        if m := re.fullmatch(r"\s*([^:]+?)\s*(?::|#L|, lines? )(\d{1,7})(?:\s*-\s*L?\d+)?\s*", name):
            if at := [f for f in files if ("." + key(f.path)).endswith("." + key(m[1]))]:
                return self.around(at[0], int(m[2]))
        if not want:
            return "Give the name of a function, class or file, such as main or README.md."
        full = lambda f: key(f.path)
        stem = lambda f: key(f.path.rpartition(".")[0]) or full(f)
        by_file = [f for f in files if ("." + full(f)).endswith("." + want)]
        # a file if the whole path or an ending such as .py was given, or for README and the like. Else a function comes first
        sure = ([f for f in by_file if f.path.lower() == name.strip().lower().removeprefix("./")]
                or [f for f in by_file if f.ext and want.endswith("." + f.ext)]
                or [f for f in files if f.kind == 1 and "/" not in f.path and stem(f) == want])
        found, within, left = [], [], PARSE_MAX
        if not sure:
            tail = want.rsplit(".", 1)[-1]
            said = re.sub(r"\(.*", "", name.strip().lower().replace("::", "."), flags=re.S)
            for f in files:
                if len(found) > 2000:
                    break
                # a heading may hold dots of its own, so those are compared whole
                if tail in f.keys or f.markdown and any(k.endswith(tail) for k in f.keys):
                    left -= f.size
                    for d in f.exact if left > 0 else f.rough:
                        k = key(d[0])
                        if (f".{full(f)}.{k}").endswith("." + want) or (f".{stem(f)}.{k}").endswith("." + want):
                            found.append((f, d))
                        elif f.lang and k.endswith("." + tail) and (f".{full(f)}.{tail}".endswith("." + want) or f".{stem(f)}.{tail}".endswith("." + want)):
                            within.append((f, d))       # main.go: Serve, for Server.Serve
            found = found or within
            # step_43_2 and step_4_32 look the same without their underscores
            found = [x for x in found if ("." + x[1][0].lower()).endswith("." + said)] or found
        if not found and (at := sure or by_file or [f for f in files if ("." + stem(f)).endswith("." + want)]):
            others = [o.path for o in by_file or at if o is not at[0]][:5]
            return self.whole(at[0]) + ("\n[Other files with that name: " + ", ".join(others) + "]" if others else "")
        if not found and " " in name:            # part of a heading will do
            found = [(f, d) for f in files if f.markdown for d in f.rough if want in f"{full(f)}.{key(d[0])}" and
                     want.rsplit(".", 1)[-1] in key(d[0])][:20]
        if found:
            size = sum(min(CAP, sum(map(len, f.lines[d[1] - 1:d[2]]))) for f, d in found[:50])
            if len(found) == 1 or len(found) <= 50 and size + 100 * len(found) < CAP - 100:
                shown = [f"{f.path}, lines {first} to {last}: {q}\n" + "\n".join(f.lines[first - 1:last]) for f, (q, first, last, _) in found]
                return "\n\n".join([f"{len(found)} definitions match {want}."] * (len(found) > 1) + shown)
            # the likeliest first: in the main code, in a file of that name, and not inside something else
            found.sort(key=lambda x: (x[0].kind, not stem(x[0]).endswith(want.rsplit(".", 1)[-1]), x[1][0].count(".")))
            f, (q, first, last, _) = found[0]
            return "\n".join([f"{len(found)} definitions match {want}. Ask again for one of these if the first isn't it:"]
                             + [f"- {f.path}: {q}" + (f" ({doc})" if doc else "") for f, (q, _, _, doc) in found[:25]]
                             + [f"\nThe first, {f.path}, lines {first} to {last}: {q}", *f.lines[first - 1:last]])
        folder = name.strip().lower().removeprefix("./").strip("/") + "/"
        if listing := [f for f in files if f.path.lower().startswith(folder)]:
            return "\n".join([f"{folder} holds {len(listing)} files I can read:"] + [f"- {f.path}" + (f": {f.about}" if f.about else "") for f in listing[:60]])
        readable = {f.path for f in files}
        if shut := [p for p in self.tracked if p not in readable and ("." + key(p)).endswith("." + want)]:
            return f"{shut[0]} is in the repo, but it isn't something I read: it is binary, generated, very large, or may hold secrets."
        return f'No function, class, file or section is called "{name}". {self.closest(files, want)}Or try search.'

    def closest(self, files, want):
        last = want.removesuffix(".py").rsplit(".", 1)[-1]
        names = {}
        for f in files:
            names.setdefault(key(f.path.rsplit("/", 1)[-1]), f.path)
            for n in f.names:
                names.setdefault(key(n), f"{short(n, 80)} in {f.path}")
        names.pop("", None)
        near = [n for n in names if len(last) > 2 and last in n][:4]
        # ponytail: with very many names, only those with the same first letter are compared
        pool = [n for n in names if len(names) < 5000 or n[0] == last[:1]]
        near += difflib.get_close_matches(last[:60], pool[:20000], 4)
        return "Closest: " + "; ".join(names[n] for n in dict.fromkeys(near)) + ". " if near else ""

    def whole(self, f):
        """A file in full if it fits, else what is in it, and the start of one that is not code."""
        if f.size < CAP - 400:
            return f"All of {f.path}:\n{f.text}" if f.text.strip() else f"{f.path} is empty."
        out = [f"{f.path} is too long to show whole: {len(f.lines):,} lines." + (f" {f.about}" if f.about else "")]
        if settings := SETTING.findall(f.text) if f.code else []:
            out += ["", "Settings:"] + [s[:160] for s in settings[:40]]
        example = "a line number"
        if f.exact:
            out += ["", "Sections:" if f.markdown else "Defines:"]
            out += [f"- {q[:120]} (line {first})" + (f": {doc}" if doc else "") for q, first, _, doc in f.exact[:150]]
            example = f"one of these, such as '{f.path}: {f.exact[-1][0][:60]}', or a line"
        out.append(f"\nTo see a part, ask for {example}, such as '{f.path}:200'.")
        if not f.code or not f.exact:
            out.append(f"\nIt begins:\n{f.text}")
        return "\n".join(out)

    def around(self, f, n):
        """The part of a file around one line, as much as fits, with most of it after the line."""
        n = max(1, min(n, len(f.lines)))
        first = last = n
        room = CAP - 400 - len(f.lines[n - 1])
        while room > 0 and (first > 1 or last < len(f.lines)):
            if first > 1 and ((n - first) * 3 <= last - n or last == len(f.lines)):
                first -= 1
                room -= len(f.lines[first - 1]) + 1
            else:
                last += 1
                room -= len(f.lines[last - 1]) + 1
        return f"{f.path}, lines {first} to {last} of {len(f.lines)}:\n" + "\n".join(f.lines[first - 1:last])

    # ------------------------------------------------------------ what the model is given

    @cached_property
    def overview(self):
        files = self.files()
        readme = min((f for f in files if re.fullmatch(r"readme(\.\w+)?", f.path.rsplit("/", 1)[-1], re.I)),
                     key=lambda f: (f.path.count("/"), f.kind, f.path), default=None)
        top = plain(readme.text) if readme else ""
        if len(top) > 2000:
            top = top[:2000].rsplit("\n", 1)[0] + "\n..."
            later = [n for n in readme.names if n not in top] if readme.markdown else []
            top += f"\nIts other sections: {short('; '.join(later), 500)}" if later else ""
        out = [f"From {readme.path}:\n{top}" if top else "There is no README.", *[self.note] * bool(self.note), ""]
        if not files:
            return "\n".join(out + ["There are no files in this repo that I can read."])

        entry = lambda f: bool(re.fullmatch(r"(main|app|index|cli|server|core|lib|mod|__main__)\.\w+", f.path.rsplit("/", 1)[-1], re.I))
        line = lambda f: f"- {f.path}" + (f": {f.about}" if f.about else "")
        main = [f for f in files if f.kind < 2 and f.text.strip() and f is not readme]
        many = sum(len(line(f)) + 1 for f in main) > 2300
        if many:        # the top of the tree first, then the biggest: usually where the work is done
            main.sort(key=lambda f: (f.path.count("/") - entry(f), -f.size))
        # docs get a quarter of the room, and folders a line each for whatever is not listed
        listed, room = [], {0: 1700, 1: 600} if many else {0: 9999, 1: 9999}
        per_folder = Counter()
        for f in main:
            if (cost := len(line(f)) + 1) <= room[f.kind] and (not many or per_folder[os.path.dirname(f.path)] < 12):
                room[f.kind] -= cost
                per_folder[os.path.dirname(f.path)] += 1
                listed.append(f)
        rest = [f for f in files if f not in listed and f is not readme and f.text.strip()]
        for depth in (2, 1):
            folders = defaultdict(list)
            for f in rest:
                folders["".join(p + "/" for p in f.path.split("/")[:-1][:depth])].append(f)
            if len(folders) <= 25:
                break
        out.append(f"{'The main files' if many else 'The files'}, of {len(files):,} that can be read:")
        out += [line(f) for f in sorted(listed, key=lambda f: (f.kind, f.path.count("/"), f.path))]
        out += ["", "Also:"] if folders else []
        for folder, fs in sorted(folders.items(), key=lambda x: (x[0] != "", -len(x[1]))):
            names = ", ".join(f.path.rsplit("/", 1)[-1] for f in fs[:8])
            out.append(f"- {folder + ': ' if folder else ''}" + (names if len(fs) <= 8 else f"{len(fs)} files, such as " + ", ".join(names.split(", ")[:3])))
        return "\n".join(out)

    def brief(self):
        """What the model always knows: how the README opens, and where to look for the rest."""
        try:
            return cut(self.overview, BRIEF, "")
        except Exception as e:
            return f"The repo's overview could not be made ({type(e).__name__}). Use search."

    def jargon(self, most=50):
        """The repo's name and the words in it that no dictionary has, most used first, for the transcriber to expect."""
        try:
            english = {w.strip().lower() for w in open("/usr/share/dict/words")}    # comes with macOS
        except OSError:
            return [self.name]
        count = Counter()
        for f in self.files():
            if f.kind < 3:
                text = plain(f.text) if f.kind == 1 else " ".join(f.names[:500])
                count.update(dict.fromkeys(re.findall(r"(?<![\w'’])[A-Za-z][A-Za-z0-9_]{2,30}(?![\w'’])", text), 1 + 3 * f.path.lower().startswith("readme")))
        out = {self.name.lower(): self.name}
        for word, _ in count.most_common():
            w = word.lower()
            forms = {w, re.sub(r"(ies|ier|iest|ied)$", "y", w), re.sub(r"(.)\1(ed|er|est|ing)$", r"\1", w), *(w.removesuffix(e) + more for e in ("s", "es", "d", "ed", "r", "er", "est", "ing", "n") for more in ("", "e"))}
            if len(out) < most and not forms & english and not w.startswith("test_"):
                out.setdefault(w, word)
        return list(out.values())

    def look_up(self, name, args):
        """Run one Lookup. Always returns text of at most CAP characters, and never raises."""
        if not isinstance(name, str) or name not in self.run:
            return f"There is no such lookup. Choose one of: {', '.join(self.run)}."
        run, arg = self.run[name]
        value = args.get(arg) if isinstance(args, dict) else None
        if not isinstance(value, str) or not value.strip():
            return f'{name} needs "{arg}", as text that is not empty.'
        try:
            return cut(mask(run(value.strip()[:200].encode(errors="replace").decode())), CAP)
        except Exception as e:
            return f"The lookup failed ({type(e).__name__}), so nothing was checked."


def cut(text, cap, note="[Cut here to keep it short: {} more lines not shown.]"):
    text = text.encode(errors="replace").decode()       # a stray half-character would break the request to the model
    if len(text) <= cap:
        return text
    kept = text[:cap - 80]
    if kept.rfind("\n") > cap / 2:      # end on a whole line, unless that would throw away one very long one
        kept = kept[:kept.rfind("\n")]
    return f"{kept}\n{note.format(text.count(chr(10)) - kept.count(chr(10)))}".rstrip()
