#!/usr/bin/env python3
"""A language model judges the answers recorded by fim.py that differ from the original.

  judge.py MODEL.gguf                      start llama-server with this model
  judge.py NAME --url URL --key-file FILE  use a model that is already served

Two judges rate every answer, a third one settles their disputes with --think --disputed.
Every answer is judged once, whichever models gave it. Known verdicts are kept.
"""
import argparse, json, random, re, time, urllib.error, urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import fim

QUESTION = """You review code completion. In the {language} below, the author had typed one line \
up to the mark <CURSOR>.

```
{code}
```

What was typed of the line:
```
{typed}
```
The whole line as the author finished it, line A:
```
{typed}{original}
```
The whole line as a program completed it, line B:
```
{typed}{suggestion}
```

Judge line B by what the surrounding text shows. First read it letter by letter where the \
typed part ends: a word that is misspelt or doubled there makes it WRONG. A name that \
nothing in the surrounding text supports makes it WRONG too. Ignore differences in spacing, \
final punctuation and label names. Answer with one word:
SAME if B has the same meaning as A,
GOOD if B differs in meaning but is just as correct and sensible here,
PARTIAL if B is a correct start that only leaves something out,
WRONG if B is incorrect, does not fit, or contradicts the surrounding text."""
VERDICTS = ("SAME", "GOOD", "PARTIAL", "WRONG")
NAMES = dict(fortran="Fortran", c="C", python="Python", equations="LaTeX")

# Planted defects tell how many mistakes the judge lets through.
DEFECTS = ((r"(?<=[\w)\]]) \+ (?=[\w(])", " - "), (r"(?<=[\w)\]]) - (?=[\w(])", " + "),
           (r"(?<=[\w)\]]) \* (?=[\w(])", " / "), (r" < ", " > "), (r" > ", " < "),
           (r" == ", " != "), (r" /= ", " == "), (r"\bi\b", "j"), (r"\b1\b", "2"),
           (r"\.true\.", ".false."), (r"\bTrue\b", "False"), (r"\btrue\b", "false"),
           (r"\bmin\b", "max"), (r"\\alpha", r"\\beta"), (r"(?<!\+)\+(?!\+)", "-"), (r"_1\b", "_2"))


def defect(text, rng):
    choices = [(m, new) for old, new in DEFECTS for m in re.finditer(old, text)]
    if not choices:
        return None
    m, new = rng.choice(choices)
    return text[:m.start()] + new.replace("\\\\", "\\") + text[m.end():]


def cases(out, places):
    """(place, suggestion) pairs, each once, and the controls.

    Answers settled by check.py or check_tests.py are judged only in a sample of one in ten,
    which shows how far the judge can be trusted.
    """
    load = lambda name: json.loads((out.parent / name).read_text()) \
        if (out.parent / name).exists() else []
    compiled = load("compiled.json") or dict(answers=[])
    settled = {(i, t) for i, t, v in compiled["answers"] if v in ("equivalent", "fails")}
    settled |= {(i, t) for i, t, v in load("tested.json") if v == "fails"}
    todo = set()
    for file in out.glob("*.json"):
        for i, (kind, _, rest, text, _) in enumerate(json.loads(file.read_text())["answers"]):
            assert places[i]["rest"] == rest, f"{file} belongs to other sources"
            if kind in NAMES and text.strip() and text != rest \
                    and not fim.in_name(places[i]):
                if (i, text) not in settled or random.Random(f"{i}/{text}").random() < 0.1:
                    todo.add((i, text))
    controls = set()
    for i, p in enumerate(places):
        if p["kind"] in NAMES and not fim.in_name(p):
            wrong = defect(p["rest"], random.Random(i))
            if wrong and wrong != p["rest"]:
                controls.add((i, wrong))
    return todo, set(random.Random(1).sample(sorted(controls), min(200, len(controls))))


def disputed(out, name):
    """Answers of which some other judges approve and some do not, or on which one gave no
    verdict. Where two agree, a third changes nothing."""
    given = {}
    for file in out.parent.glob("verdicts-*.json"):
        if file.name == f"verdicts-{name}.json":
            continue
        for r in json.loads(file.read_text()):
            if r["group"] == "answer":
                vote = None if r["verdict"].startswith("NONE") else r["verdict"] in ("SAME", "GOOD")
                given.setdefault((r["place"], r["text"]), set()).add(vote)
    return {k for k, v in given.items() if len(v) == 2}


def ask(url, name, key, think, p, suggestion):
    before = "\n".join(p["before"].split("\n")[-60:])
    code = before + "<CURSOR>" + ("\n" + "\n".join(p["following"]))
    question = QUESTION.format(language=NAMES[p["kind"]], code=code, original=p["rest"],
                               typed=p["before"].split("\n")[-1],
                               suggestion=suggestion)
    body = dict(model=name, messages=[dict(role="user", content=question)], temperature=0,
                max_tokens=4000, cache_prompt=True,
                chat_template_kwargs=dict(enable_thinking=think))
    request = urllib.request.Request(url + "/v1/chat/completions", json.dumps(body).encode(),
                                     {"Content-Type": "application/json",
                                      **({"Authorization": "Bearer " + key} if key else {})})
    try:
        answer = json.load(urllib.request.urlopen(request, timeout=600))
    except urllib.error.HTTPError as error:
        return "NONE: " + error.read().decode(errors="replace")[:200]
    text = answer["choices"][0]["message"].get("content") or ""
    found = re.findall("|".join(VERDICTS), text.upper())
    return found[-1] if found else "NONE: " + text[:40]


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("model")
    parser.add_argument("--url", help="server without /v1, instead of starting one")
    parser.add_argument("--key-file", type=Path)
    parser.add_argument("--think", action="store_true", help="let the judge think first")
    parser.add_argument("--disputed", action="store_true",
                        help="judge only answers on which the other judges disagree")
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--server", default="llama-server")
    parser.add_argument("--port", type=int, default=8094)
    parser.add_argument("--count", type=int, default=300, help="places per kind, as in fim.py")
    parser.add_argument("--controls", action="store_true", help="judge planted defects only")
    parser.add_argument("--limit", type=int, help="judge only so many, for a trial")
    parser.add_argument("--out", type=Path, default=fim.CACHE / "results")
    options = parser.parse_args()
    places = fim.places(options.count)
    texts = {}
    for p in places:
        lines = texts.setdefault(p["file"], Path(p["file"]).read_text(errors="replace")
                                 .replace("\r\n", "\n").split("\n"))
        p["following"] = lines[p["line"] + 1:p["line"] + 17]
    todo, controls = cases(options.out, places)
    if options.disputed:
        todo &= disputed(options.out, Path(options.model).name.removesuffix(".gguf"))
    work = sorted((i, text, name) for name, group in (("answer", () if options.controls else todo), ("defect", controls))
                  for i, text in group)
    name = Path(options.model).name.removesuffix(".gguf")
    target = options.out.parent / f"verdicts-{name}.json"
    record = json.loads(target.read_text()) if target.exists() else []
    known = {(r["place"], r["text"], r["group"]) for r in record
             if not r["verdict"].startswith("NONE")}
    record = [r for r in record if not r["verdict"].startswith("NONE")]
    work = [w for w in work if w not in known]
    # One place after the other for the cache, but places in random order.
    order = random.Random(2).sample(range(len(places)), len(places))
    work.sort(key=lambda w: order[w[0]])
    if options.limit:
        work = random.Random(1).sample(work, min(options.limit, len(work)))
    key = options.key_file.read_text().strip() if options.key_file else None
    model = None if options.url else fim.Model(Path(options.model), options.server, options.port,
                                                 [] if options.think else ["--reasoning-budget", "0"])
    url = options.url or model.url
    try:
        if model:
            model.wait()
        start = time.time()
        with ThreadPoolExecutor(options.jobs) as pool:
            verdicts = pool.map(lambda w: ask(url, name, key, options.think, places[w[0]], w[1]), work)
            for (i, text, group), v in zip(work, verdicts):
                record.append(dict(place=i, text=text, group=group, verdict=v))
                if len(record) % 50 == 0:
                    target.write_text(json.dumps(record))
    finally:
        if model:
            model.stop()
        target.write_text(json.dumps(record))
    print(f"{len(work)} judged in {time.time() - start:.0f} s, written to {target}")
    for group in ("answer", "defect"):
        given = [r["verdict"] for r in record if r["group"] == group]
        print(group, {v: given.count(v) for v in sorted(set(given))})


if __name__ == "__main__":
    main()
