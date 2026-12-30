#!/usr/bin/env python3
"""Line completion of FIM models under llama.cpp, for Fortran, C, Python and LaTeX.

  fim.py fetch              fetch the sources listed in sources.txt
  fim.py forms MODEL.gguf...  compare the forms of the prompt, at places of their own
  fim.py run MODEL.gguf...  serve each model in turn and record its answers
  fim.py table              compare the recorded answers
"""
import argparse, ast, difflib, gzip, io, json, math, os, random, re, statistics, subprocess
import sys, tarfile, time, urllib.error, urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
CACHE = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "fortedit-bench"

# The window fed sends (src/fortedit_complete.f90).
LINES_BEFORE, BYTES_BEFORE = 128, 8000
LINES_AFTER, BYTES_AFTER = 16, 4000
TOKENS = 64
SHOWN = -1.1        # LEAST_LOG_LIKELIHOOD in fed

# The marks for the text before and behind the cursor and for what is missing.
MARKS = {
    r"qwen|granite": ("<|fim_prefix|>", "<|fim_suffix|>", "<|fim_middle|>"),
    r"seed-coder": ("<[fim-prefix]>", "<[fim-suffix]>", "<[fim-middle]>"),
    r"mellum": ("<fim_prefix>", "<fim_suffix>", "<fim_middle>"),
    r"deepseek": ("<｜fim▁begin｜>", "<｜fim▁hole｜>", "<｜fim▁end｜>"),
    r"codestral": ("[PREFIX]", "[SUFFIX]", ""),
}
# The form of each model, the best of `fim.py forms`. llama-server builds "infill" itself.
FORMS = {r"seed-coder": "suffix first", r"codestral": "words"}

# The form "chat", which Qwen gives for Qwen3-Coder. It
# answers with a block of Markdown, which is opened here.
AS_CHAT = ("<|im_start|>system\nYou are a code completion assistant.<|im_end|>\n<|im_start|>user\n"
           "<|fim_prefix|>{before}<|fim_suffix|>{after}<|fim_middle|><|im_end|>\n"
           "<|im_start|>assistant\n{thoughts}```{language}\n")
# The forms "line" and "asked", for a chat model that starts the line again instead of
# continuing it: its answer already begins with the line. "asked" explains the task.
AS_LINE = AS_CHAT + "{line}"
AS_ASKED = ("<|im_start|>user\nComplete the line at <CURSOR> so that it fits the text before and "
            "after it. Answer with this one line of the file only.\n\n"
            "```{language}\n{before}<CURSOR>{after}\n```<|im_end|>\n"
            "<|im_start|>assistant\n{thoughts}```{language}\n{line}")
NO_THOUGHTS = "<think>\n\n</think>\n\n"      # Qwen4 thinks otherwise

# The forms "words" and "chat": models that simply continue the text before the cursor know
# no token that begins within a word or behind a blank, and in a chat they repeat the word.
# So the prompt ends before it, and a grammar makes the answer begin with it.
TYPED = re.compile(r"[ \t]*\\?\w*\Z")

LANGUAGE = {"equations": "latex", "text": "latex"}
COMMENT = {"fortran": r"!", "c": r"//|/\*|\*/", "python": r"#", "latex": r"(?<!\\)%"}
MATHS = r"equation|align|gather|eqnarray|multline|split|displaymath|dmath"


# --- sources -------------------------------------------------------------

def sources():
    for line in (HERE / "sources.txt").read_text().splitlines():
        if line and not line.startswith("#"):
            language, origin, version, path = line.split(" ", 3)
            yield language, origin, version, path, CACHE / "src" / origin / version / path


def download(url):
    request = urllib.request.Request(url, headers={"User-Agent": "fim-bench/1"})
    for wait in (2, 8, 30, None):
        try:
            return urllib.request.urlopen(request, timeout=60).read()
        except OSError:
            if wait is None:
                raise
            time.sleep(wait)


def fetch():
    def github(entry):
        _, origin, version, path, file = entry
        if not file.exists():
            data = download(f"https://raw.githubusercontent.com/{origin}/{version}/{path}")
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(data)

    entries = list(sources())
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(github, [e for e in entries if e[1] != "arxiv"]))
    for _, origin, version, path, file in entries:
        if origin == "arxiv" and not file.exists():
            text = arxiv(version)[path]
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(text)
            time.sleep(3)       # arXiv allows one request every three seconds


def arxiv(version):
    """The .tex files of a paper. Nothing is unpacked to disk."""
    data = download(f"https://export.arxiv.org/e-print/{version}")
    try:
        with tarfile.open(fileobj=io.BytesIO(data)) as tar:
            files = {m.name: tar.extractfile(m).read() for m in tar
                     if m.isfile() and m.name.endswith(".tex")}
    except tarfile.ReadError:
        files = {"main.tex": gzip.decompress(data)}
    return {name: text.decode("utf-8", "replace") for name, text in files.items()}


# --- places to complete --------------------------------------------------

def hidden_lines(language, text):
    """Lines inside block comments and multi-line strings."""
    hidden = set()
    if language == "c":
        for m in re.finditer(r"/\*.*?\*/", text, re.S):
            first = text.count("\n", 0, m.start())
            hidden.update(range(first, first + m[0].count("\n") + 1))
    if language == "python":
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) \
                    and node.end_lineno > node.lineno:
                hidden.update(range(node.lineno - 1, node.end_lineno))
    return hidden


def maths_lines(lines):
    inside, found = False, set()
    for i, line in enumerate(lines):
        if re.search(r"\\end\{(%s)\*?\}|(?<!\\)\\\]" % MATHS, line):
            inside = False
        if inside:
            found.add(i)
        if re.search(r"\\begin\{(%s)\*?\}(?!.*\\end\{)|(?<!\\)\\\[(?!.*\\\])" % MATHS, line):
            inside = True
    return found


def candidates(language, text):
    """(kind, line number) of every line that may be completed."""
    lines = text.split("\n")
    hidden = hidden_lines(language, text)
    first, last = 0, len(lines)
    maths = set()
    if language == "latex":
        marks = [i for i, l in enumerate(lines) if r"\begin{document}" in l]
        first = marks[0] + 1 if marks else 0
        marks = [i for i, l in enumerate(lines) if r"\begin{thebibliography}" in l]
        last = marks[0] if marks else last
        maths = maths_lines(lines)
    for i in range(first, last):
        code = lines[i].strip()
        if i in hidden or len(code) < 6 or re.match(COMMENT[language], code):
            continue
        if language == "latex":
            yield ("equations" if i in maths else "text"), i
        else:
            yield language, i


def place(rng, language, kind, lines, i, writing):
    line = lines[i].rstrip()
    start = len(line) - len(line.lstrip())
    column = rng.randrange(start, len(line) - 1)
    rest = line[column:]
    if len(re.findall(r"\w", rest)) < 2 or re.search(COMMENT[language], line[:column]):
        return None
    before = "\n".join(lines[max(0, i - LINES_BEFORE):i] + [line[:column]])
    after = "\n" if writing else "\n" + "\n".join(lines[i + 1:i + 1 + LINES_AFTER])
    return dict(kind=kind, writing=writing, line=i, column=column, rest=rest,
                before=before[-BYTES_BEFORE:], after=after[:BYTES_AFTER])


def places(count):
    """The same `count` places per kind on every run, spread evenly over the files."""
    found = {}
    for language, _, _, path, file in sources():
        text = file.read_text(errors="replace").replace("\r\n", "\n")
        lines, by_kind = text.split("\n"), {}
        for kind, i in candidates(language, text):
            by_kind.setdefault(kind, []).append(i)
        for kind, numbers in by_kind.items():
            rng = random.Random(f"{path}/{kind}")
            rng.shuffle(numbers)
            good = [p for n, i in enumerate(numbers[:60])
                    if (p := place(rng, language, kind, lines, i, n % 2 == 1))]
            for p in good:
                p["file"] = str(file)
            found.setdefault(kind, []).append(good)
    chosen = []
    for kind, files in sorted(found.items()):
        rounds = [p for turn in range(60) for good in files for p in good[turn:turn + 1]]
        if len(rounds) < count:
            sys.exit(f"only {len(rounds)} places for {kind}")
        chosen += rounds[:count]
    return chosen


# --- one model -----------------------------------------------------------

class Model:
    def __init__(self, file, server, port, extra, form=None):
        name = self.name = file.name.lower()
        self.url = f"http://127.0.0.1:{port}"
        self.marks = next((m for r, m in MARKS.items() if re.search(r, name)), None)
        self.use(form or next((f for r, f in FORMS.items() if re.search(r, name)), "infill"))
        # DeepSeek-Coder-V2 hangs on the GPU with flash attention (llama.cpp b13805).
        attention = "off" if "deepseek-coder-v2" in name else "on"
        command = [server, "-m", str(file), "-c", "32768", "-np", "4",
                   "-b", "8192", "-ub", "512", "-fa", attention, "--host", "127.0.0.1",
                   "--port", str(port), *extra]
        if "mellum" in name:
            command.append("--spm-infill")
        self.log = open(CACHE / "server.log", "w")
        self.process = subprocess.Popen(command, stdout=self.log, stderr=self.log)

    def forms(self):
        """The forms that make sense for this model."""
        before, behind, middle = self.marks
        chat = ["chat", "line"] if re.search("qwen3-coder|qwen4", self.name) else []
        chat += ["asked"] if "qwen4" in self.name else []
        named = ["named"] if "qwen" in self.name else []
        if not middle:
            return ["suffix first", "words"]
        known = [] if "seed-coder" in self.name else ["infill"]
        return known + ["prefix first", "suffix first"] + named + chat

    def use(self, form):
        before, behind, middle = self.marks or ("", "", "")
        first = f"{before}{{before}}{behind}{{after}}{middle}"
        self.template = {"infill": None, "prefix first": first,
                         "named": "<|file_sep|>{file}\n" + first, "chat": AS_CHAT,
                         "line": AS_LINE, "asked": AS_ASKED}.get(
                             form, f"{behind}{{after}}{before}{{before}}{middle}")
        self.form, self.whole_words = form, form in ("words", "chat", "line", "asked")

    def wait(self):
        for _ in range(600):
            if self.process.poll() is not None:
                break
            try:
                urllib.request.urlopen(self.url + "/health", timeout=2)
                return
            except OSError:
                time.sleep(0.5)
        raise RuntimeError("llama-server did not start, see " + self.log.name)

    def stop(self):
        self.process.terminate()
        self.process.wait()
        self.log.close()

    def complete(self, place, shorter=0):
        """Suggested rest of the line, its log likelihood, and the seconds it took."""
        before = place["before"][:len(place["before"]) - shorter]
        body = dict(n_predict=TOKENS, temperature=0, n_probs=1, stop=["\n"],
                    cache_prompt=True)
        typed = ""
        if self.template:
            path = "/completion"
            if self.whole_words:
                typed = TYPED.search(before)[0]
                before = before[:len(before) - len(typed)]
            if typed:
                body["grammar"] = "root ::= " + json.dumps(typed, ensure_ascii=False) + " .*"
            line = before.rsplit("\n", 1)[-1]
            if self.form in ("line", "asked"):
                before += typed         # the model sees the cursor where it is
            parts = dict(after=place["after"], before=before, line=line,
                         file=Path(place["file"]).name,
                         language=LANGUAGE.get(place["kind"], place["kind"]),
                         thoughts=NO_THOUGHTS if "qwen4" in self.name else "")
            body["prompt"] = re.sub(r"\{(after|before|file|language|line|thoughts)\}",
                                    lambda m: parts[m[1]], self.template)
        else:
            path = "/infill"
            body.update(input_prefix=before, input_suffix=place["after"], prompt="",
                        input_extra=[])
        request = urllib.request.Request(self.url + path, json.dumps(body).encode(),
                                         {"Content-Type": "application/json"})
        start = time.perf_counter()
        answer = json.load(urllib.request.urlopen(request, timeout=120))
        seconds = time.perf_counter() - start
        likelihood, length = 0.0, 0
        for t in answer.get("completion_probabilities", []):
            length += len(t["token"])
            if length > len(typed) and "\n" not in t["token"]:
                likelihood += max(t["logprob"], -99)
        text = answer["content"].split("\n")[0]
        if self.whole_words and not typed and before.endswith("\n"):
            text = text.removeprefix(" ")       # of the first word, as Mistral's decoder does
        return text.removeprefix(typed).rstrip(), likelihood, seconds


class Service:
    """A hosted model behind Mistral's completion interface. It gives no likelihoods."""
    def __init__(self, name, url, key_file):
        self.name, self.url, self.key = name, url, key_file.read_text().strip()
        self.tokens = 0

    def wait(self):
        pass

    stop = wait

    def complete(self, place, shorter=0):
        before = place["before"][:len(place["before"]) - shorter]
        body = dict(model=self.name, prompt=before, suffix=place["after"], temperature=0,
                    max_tokens=TOKENS, stop=["\n"])
        for turn in range(8):
            request = urllib.request.Request(self.url, json.dumps(body).encode(), {
                "Content-Type": "application/json", "Authorization": "Bearer " + self.key})
            start = time.perf_counter()
            try:
                answer = json.load(urllib.request.urlopen(request, timeout=120))
                break
            except urllib.error.HTTPError as error:
                if error.code not in (429, 500, 502, 503) or turn == 7:
                    raise RuntimeError(f"{error.code} {error.read()[:200]}") from None
                time.sleep(2 ** turn)
        seconds = time.perf_counter() - start
        self.tokens += answer["usage"]["prompt_tokens"]
        text = answer["choices"][0]["message"]["content"] or ""
        return text.split("\n")[0].rstrip(), 0.0, seconds


def size(file):
    parts = re.sub(r"-00001-of-(\d+)", r"-*-of-\1", file.name)
    return sum(f.stat().st_size for f in file.parent.glob(parts))


def run(options):
    options.out.mkdir(parents=True, exist_ok=True)
    CACHE.mkdir(parents=True, exist_ok=True)
    todo = places(options.count)
    for file in options.model:
        model = Service(file.name, options.url, options.key_file) if options.url else \
            Model(file, options.server, options.port, options.server_option, options.form)
        try:
            model.wait()
            timed = []
            for p in [p for p in todo if p["kind"] != "text"][::max(1, len(todo) // 50)]:
                # A request while typing finds all but the last characters in the cache.
                moved = model.complete(p, shorter=4)[2]
                timed.append((moved, model.complete(p)[2]))
            with ThreadPoolExecutor(options.jobs) as pool:
                answers = list(pool.map(model.complete, todo))
        except Exception as error:
            print(f"{file.name}: {error}", file=sys.stderr, flush=True)
            continue
        finally:
            model.stop()
        name = file.name.removesuffix(".gguf") + (f"-{options.form}" if options.form else "")
        record = dict(model=name, bytes=size(file), timed=timed,
                      answers=[(p["kind"], p["writing"], p["rest"], text, likelihood)
                               for p, (text, likelihood, _) in zip(todo, answers)])
        (options.out / (name + ".json")).write_text(json.dumps(record))
        print(row(record), flush=True)
        if options.url:
            print(f"{model.tokens} prompt tokens")


def forms(options):
    """Every form of a model at 100 places per kind that the benchmark does not use."""
    place = lambda p: (p["file"], p["line"])
    used = {place(p) for p in places(options.count)}
    others = [p for p in places(options.count + 100) if place(p) not in used]
    target = CACHE / "forms"
    target.mkdir(parents=True, exist_ok=True)
    for file in options.model:
        model = Model(file, options.server, options.port, options.server_option)
        found = {}
        try:
            model.wait()
            for form in model.forms():
                model.use(form)
                with ThreadPoolExecutor(options.jobs) as pool:
                    found[form] = [a[0] for a in pool.map(model.complete, others)]
                share = [100 * sum(a == p["rest"] for a, p in zip(found[form], others)
                                   if p["kind"] == kind) / 100 for kind in KINDS]
                words = sum(word(a) == word(p["rest"]) for a, p in zip(found[form], others)
                            if p["kind"] == "text")
                print(f"| {file.stem[:32]} | {form} | " + " | ".join(f"{x:.0f}" for x in share)
                      + f" | {words} | {sum(share) / len(share):.1f} |", flush=True)
        except Exception as error:
            print(f"{file.name}: {error}", file=sys.stderr, flush=True)
        finally:
            model.stop()
        (target / (file.stem + ".json")).write_text(json.dumps(found))


# --- comparison ----------------------------------------------------------

def word(text):
    m = re.match(r"\s*(\w+|[^\w\s]+)", text)
    return m[0] if m else ""


def best_limit(answers):
    """Likelihood limit that maximises right minus wrong suggestions."""
    best, limit, total = 0, 0.0, 0
    for right, likelihood in sorted(answers, key=lambda a: -a[1]):
        total += 1 if right else -1
        if total > best:
            best, limit = total, likelihood
    return limit


def in_name(p):
    """Whether the cursor is inside a label or reference, where no formula is completed."""
    return re.search(r"\\(label|tag|cite\w*|\w*ref)\{[^}]*$", p["before"].split("\n")[-1])


def position(p):
    """Where the cursor stands. A model that is asked in the wrong form fails at one of them."""
    line, rest = p["before"].split("\n")[-1], p["rest"]
    if not line.strip():
        return "line start"
    if line[-1].isspace():
        return "after a blank"
    return "in a word" if line[-1].isalnum() and rest[:1].isalnum() else "elsewhere"


KINDS = ("fortran", "c", "python", "equations")


def row(record):
    share = lambda hits: 100 * sum(hits) / len(hits)
    answers = [(k, r, t, l) for k, _, r, t, l in record["answers"]]
    cells = [record["model"], f"{record['bytes'] / 1e9:.1f}"]
    for kind in KINDS:
        cells.append(f"{share([r == t for k, r, t, _ in answers if k == kind]):.0f}")
    cells.append(f"{share([word(r) == word(t) for k, r, t, _ in answers if k == 'text']):.0f}")
    alike = [difflib.SequenceMatcher(None, r, t, False).ratio()
             for k, r, t, _ in answers if k in KINDS]
    cells.append(f"{share(alike):.0f}")
    lines = [(r == t, l) for k, r, t, l in answers if k in KINDS and t]
    count = sum(k in KINDS for k, *_ in answers)
    shown = [right for right, l in lines if l >= SHOWN]
    cells += [f"{100 * len(shown) / count:.0f}", f"{share(shown or [0]):.0f}"]
    # The limit is fitted on one half and judged on the other.
    own = []
    for half in (0, 1):
        limit = best_limit(lines[half::2])
        own += [right for right, l in lines[1 - half::2] if l >= limit]
    cells += [f"{best_limit(lines):.1f}", f"{100 * len(own) / count:.0f}",
              f"{share(own or [0]):.0f}"]
    for i in (0, 1):
        cells.append(f"{1000 * statistics.median(t[i] for t in record['timed']):.0f}")
    return "| " + " | ".join(cells) + " |"


def table(options):
    print("| model | GB | Fortran | C | Python | equations | LaTeX word | similarity | shown | right "
          "| own limit | shown | right | moved, ms | typing, ms |")
    print("|" + "---|" * 15)
    records = [json.loads(f.read_text()) for f in options.out.glob("*.json")]
    records.sort(key=lambda r: -sum(k in KINDS and a == t for k, _, a, t, _ in r["answers"]))
    for record in records:
        print(row(record))


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("fetch", "forms", "run", "table"))
    parser.add_argument("model", nargs="*", type=Path)
    parser.add_argument("--server", default="llama-server")
    parser.add_argument("--server-option", action="append", default=[])
    parser.add_argument("--port", type=int, default=8093)
    parser.add_argument("--count", type=int, default=300, help="places per kind")
    parser.add_argument("--form", help="form of the prompt, instead of the best for the model")
    parser.add_argument("--url", help="completion address of a hosted model, instead of a file")
    parser.add_argument("--key-file", type=Path)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--out", type=Path, default=CACHE / "results")
    options = parser.parse_args()
    {"fetch": lambda _: fetch(), "forms": forms, "run": run, "table": table}[options.command](options)


if __name__ == "__main__":
    main()
