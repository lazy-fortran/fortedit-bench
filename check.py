#!/usr/bin/env python3
"""Compile the answers recorded by fim.py in the place of the original line.

  check.py            Fortran, C, Python and LaTeX equations

Fortran and C need the projects of sources.txt under CACHE/trees/NAME, built with fpm or
CMake, or configured with their generated headers.
Every place is first compiled as it was. Places that fail then are not counted.
An answer with the same machine code, syntax tree or typeset page as the original is
equivalent to it.
"""
import argparse, ast, functools, json, os, re, shlex, shutil, subprocess, sys, tempfile, warnings
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import fim

TREES = fim.CACHE / "trees"
C_COMPILER = os.environ.get("CC", "gcc")
C_FLAGS = {
    "FFmpeg": "-DHAVE_AV_CONFIG_H -I. -Ilibavcodec",
    "postgres": "-Isrc/include -Isrc/include/snowball -Isrc/include/snowball/libstemmer",
    "openssl": "-I. -Iinclude -Icrypto/include -Iproviders/common/include "
               "-Iproviders/implementations/include -Iproviders/fips/include",
    "curl": "-DHAVE_CONFIG_H -DBUILDING_LIBCURL -Iinclude -Ilib -Ibb/lib",
    "redis": "-Isrc -Ideps/hiredis -Ideps/lua/src -Ideps/linenoise -Ideps/hdr_histogram "
             "-Ideps/fpconv -Ideps/xxhash",
}


def with_answer(p, text):
    lines = Path(p["file"]).read_text(errors="replace").replace("\r\n", "\n").split("\n")
    lines[p["line"]] = lines[p["line"]].rstrip()[:p["column"]] + text
    return lines


def python(p, text):
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            return ast.dump(ast.parse("\n".join(with_answer(p, text))))
    except (SyntaxError, ValueError):
        return False


def fortran_commands():
    """The build's compile command of every source, by its path."""
    commands = {}
    for file in TREES.glob("**/build/compile_commands.json"):
        root = file.parent.parent
        for entry in json.loads(file.read_text()):
            folder = Path(entry.get("directory", root))
            if not folder.is_absolute():
                folder = root
            source = (folder / entry["file"]).resolve()
            commands[str(source)] = (folder, entry.get("arguments")
                                     or shlex.split(entry["command"]))
    return commands


def module_folders(source):
    """The folders with compiled modules of the nearest build above a source."""
    # The generators of all projects use the modules of fortsym.
    generators = TREES / "fortfem" / "tools" / "codegen"
    for root in source.parents:
        if (root / "build").is_dir():
            return root, list(dict.fromkeys(str(m.parent) for r in (root, generators)
                                            for m in sorted((r / "build").glob("**/*.mod"))))
    return source.parent, []


def fortran(p, text, commands):
    origin = Path(p["file"]).relative_to(fim.CACHE / "src")
    source = (TREES / origin.parts[1] / Path(*origin.parts[3:])).resolve()
    if not source.exists():
        return None
    if str(source) in commands:
        folder, words = commands[str(source)]
    else:                   # not part of the default build, but its modules may be there
        folder, modules = module_folders(source)
        words = ["gfortran", "-cpp", "-fopenmp", "-ffree-line-length-none", "-c", str(source)]
        words += [w for m in modules for w in ("-I", m)]
    with tempfile.TemporaryDirectory() as scratch:
        changed = Path(scratch) / source.name
        changed.write_text("\n".join(with_answer(p, text)))
        # Modules are still read from the build, but written to the scratch folder.
        output = Path(scratch) / "output.s"
        command = ["gfortran", "-S", "-o", str(output), "-J", scratch]
        rest = iter(words[1:])
        for w in rest:
            if w == "-o":
                next(rest)
            elif w == "-J":
                command += ["-I", next(rest)]
            elif w.startswith("-J"):
                command.append("-I" + w[2:])
            elif w.endswith(source.name):
                command += [str(changed), "-I", str(source.parent)]
            elif w != "-c" and not re.match("-Werror|-g|-flto", w):
                command.append(w)
        done = subprocess.run(command, cwd=folder, capture_output=True)
        return done.returncode == 0 and output.read_text().replace(scratch, "")


def c(p, text):
    origin = Path(p["file"]).relative_to(fim.CACHE / "src")
    name = origin.parts[1]
    root, source = TREES / name, TREES / name / Path(*origin.parts[3:])
    if name not in C_FLAGS or not source.exists():
        return None
    with tempfile.TemporaryDirectory() as scratch:
        changed, output = Path(scratch) / source.name, Path(scratch) / "output.s"
        changed.write_text("\n".join(with_answer(p, text)))
        done = subprocess.run([C_COMPILER, "-S", "-O1", "-w", "-o", str(output),
                               "-I", str(source.parent), *C_FLAGS[name].split(), str(changed)],
                              cwd=root, capture_output=True)
        return done.returncode == 0 and output.read_text().replace(scratch, "")


def plain(line):
    """A line of a formula without spacing commands, label and final punctuation."""
    line = re.sub(r"\\label\{[^}]*\}?|\\(nonumber|notag)\b", "", line)
    line = re.sub(r"\\\\|\\[,;:!> ]|\\q?quad\b|~",
                  lambda m: m[0] if m[0] == r"\\" else " ", line)
    return re.sub(r"[\s.,;]+(\\\\\s*)?$", lambda m: m[1] or "", line)


def preamble(p):
    """The preamble of the paper, which may be in another file than the formula."""
    file = Path(p["file"])
    folder = fim.CACHE / "papers" / file.relative_to(fim.CACHE / "src" / "arxiv").parts[0]
    for candidate in [file, *sorted(folder.glob("**/*.tex"))]:
        text = candidate.read_text(errors="replace").replace("\r\n", "\n")
        if r"\begin{document}" in text and r"\documentclass" in text:
            head = text[:text.index(r"\begin{document}")]
            head = re.sub(r"\\pdfoutput\s*=\s*1", "", head)
            # Colours and links are not part of a formula and need PDF output in some papers.
            return head + r"\pdfoutput=0 \begin{document}"
    return None


def equation(p, text, simplify=False):
    """The preamble of the paper with only the equation around the place."""
    lines = with_answer(p, text)
    i = p["line"]
    if simplify:
        lines[i] = plain(lines[i])
    begin = r"\\begin\{(%s)\*?\}|(?<!\\)\\\[" % fim.MATHS
    end = r"\\end\{(%s)\*?\}|(?<!\\)\\\]" % fim.MATHS
    first = next((n for n in range(i, -1, -1) if re.search(begin, lines[n])), None)
    head = preamble(p)
    if first is None or head is None or fim.in_name(p):
        return None
    original = Path(p["file"]).read_text(errors="replace").replace("\r\n", "\n").split("\n")
    last = next((n for n in range(i + 1, len(lines)) if re.search(end, original[n])), None)
    if last is None:
        return None
    # An outer environment opened just before, such as equation around split.
    while first > 0 and re.search(begin, lines[first - 1]):
        first -= 1
    while last + 1 < len(lines) and re.match(r"\s*" + end, original[last + 1]):
        last += 1
    root = Path(p["file"])
    version = root.relative_to(fim.CACHE / "src" / "arxiv").parts[0]
    paper = fim.CACHE / "papers" / version
    with tempfile.TemporaryDirectory() as folder:
        document = Path(folder) / "equation.tex"
        document.write_text("\n".join([head] + lines[first:last + 1]
                                      + [r"\end{document}"]))
        environment = dict(os.environ, TEXINPUTS=f".:{paper}//:", openin_any="r",
                           openout_any="p", SOURCE_DATE_EPOCH="0", FORCE_SOURCE_DATE="1")
        try:
            done = subprocess.run(["pdflatex", "-no-shell-escape", "-output-format=dvi",
                                   "-interaction=nonstopmode", "-halt-on-error", document.name],
                                  cwd=folder, env=environment, capture_output=True, timeout=60)
        except subprocess.TimeoutExpired:
            return False
        page = document.with_suffix(".dvi")
        return done.returncode == 0 and page.exists() and page.read_bytes()


def fetch_papers():
    """Class and style files of the papers, needed by their preambles."""
    import io, tarfile, time
    for language, origin, version, _, _ in fim.sources():
        folder = fim.CACHE / "papers" / version
        if origin != "arxiv" or folder.exists():
            continue
        folder.mkdir(parents=True)
        try:
            with tarfile.open(fileobj=io.BytesIO(
                    fim.download(f"https://export.arxiv.org/e-print/{version}"))) as tar:
                for m in tar:
                    parts = Path(m.name).parts
                    if m.isfile() and m.size < 2_000_000 and ".." not in parts \
                            and not m.name.startswith("/") \
                            and m.name.endswith((".tex", ".sty", ".cls", ".def", ".clo")):
                        target = folder / m.name
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_bytes(tar.extractfile(m).read())
        except tarfile.ReadError:
            pass
        time.sleep(3)


def unfinished(kind, text):
    """Whether the line goes on in the next one, which fim.py did not ask for."""
    code = re.sub(r"\"[^\"]*\"|'[^']*'", "", text)
    opened = sum(code.count(c) for c in "([{") - sum(code.count(c) for c in ")]}")
    return kind != "equations" and (opened > 0 or code.rstrip().endswith(("&", "\\", ",", "{")))


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--count", type=int, default=300, help="places per kind, as in fim.py")
    parser.add_argument("--jobs", type=int, default=os.cpu_count() // 2)
    parser.add_argument("--out", type=Path, default=fim.CACHE / "results")
    parser.add_argument("--kinds", nargs="+", default=["fortran", "c", "python", "equations"],
                        help="check only these and keep the other recorded checks")
    options = parser.parse_args()
    places = fim.places(options.count)
    fetch_papers()
    commands = fortran_commands()
    checks = {"python": python, "c": c, "equations": equation,
              "fortran": lambda p, text: fortran(p, text, commands)}
    asked = [i for i, p in enumerate(places) if p["kind"] in options.kinds]
    build = lambda i, text: checks[places[i]["kind"]](places[i], text)
    simple = functools.lru_cache(None)(lambda i, text: equation(places[i], text, True))
    with ThreadPoolExecutor(options.jobs) as pool:
        originals = dict(zip(asked, pool.map(lambda i: build(i, places[i]["rest"]), asked)))
        work = set()
        for file in options.out.glob("*.json"):
            for i, (_, _, rest, text, _) in enumerate(json.loads(file.read_text())["answers"]):
                assert places[i]["rest"] == rest, f"{file} belongs to other sources"
                if originals.get(i) and text != rest and i in originals:
                    work.add((i, text))
        work = sorted(work)

        def verdict(w):
            built = build(*w)
            i, text = w
            labels = lambda t: re.findall(r"\\label\{[^}]*", t)
            if not built:
                line = with_answer(places[i], text)[places[i]["line"]]
                return "unfinished" if unfinished(places[i]["kind"], line) else "fails"
            if places[i]["kind"] == "equations" and simple(i, places[i]["rest"]) == simple(i, text):
                return "equivalent"
            if built == originals[i] and labels(text) == labels(places[i]["rest"]):
                return "equivalent"
            return "compiles"

        verdicts = list(pool.map(verdict, work))
    for kind in options.kinds:
        total = [i for i in asked if places[i]["kind"] == kind]
        given = [v for (i, _), v in zip(work, verdicts) if places[i]["kind"] == kind]
        print(f"{kind}: {sum(bool(originals[i]) for i in total)} of {len(total)} places can be "
              f"checked, other answers:", {v: given.count(v) for v in sorted(set(given))})
    target = options.out.parent / "compiled.json"
    kept = json.loads(target.read_text()) if target.exists() else dict(places=[], answers=[])
    asked_now = set(asked)
    target.write_text(json.dumps(dict(
        places=sorted([i for i in kept["places"] if i not in asked_now]
                      + [i for i in asked if originals[i]]),
        answers=[a for a in kept["answers"] if a[0] not in asked_now] + [[i, text, v] for (i, text), v in zip(work, verdicts)])))


if __name__ == "__main__":
    main()
