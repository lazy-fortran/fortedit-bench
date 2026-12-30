#!/usr/bin/env python3
"""Run the projects' own tests on Fortran answers that compile but behave differently.

  check_tests.py      after check.py, with the projects built with CMake under
                      CACHE/trees/NAME/build-cmake or CACHE/trees/NAME/build

A place counts only if the tests reach it: with an `error stop` before the statement at
least one of them has to fail.
"""
import argparse, json, re, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import fim
from check import TREES, with_answer


class Project:
    def __init__(self, name, jobs):
        self.root = TREES / name
        self.jobs = str(jobs)
        self.build = next(b for b in (self.root / "build-cmake", self.root / "build")
                          if (b / "CTestTestfile.cmake").exists())
        listed = json.loads(self.ctest("--show-only=json-v1").stdout)
        self.commands = {t["name"]: t.get("command", []) for t in listed["tests"]}
        if not self.compiles():
            sys.exit(f"{name} does not build")
        self.broken = self.failing(self.commands)     # without any change

    def ctest(self, *options, limit=600):
        return subprocess.run(["ctest", "--test-dir", str(self.build), "-j", self.jobs,
                               "--timeout", "120", *options],
                              capture_output=True, text=True, timeout=limit)

    def compiles(self):
        return subprocess.run(["cmake", "--build", str(self.build), "-j", self.jobs],
                              capture_output=True).returncode == 0

    def failing(self, names, stop=False):
        if not names:
            return set()
        pattern = "^(" + "|".join(map(re.escape, names)) + ")$"
        options = ["-R", pattern] + (["--stop-on-failure"] if stop else [])
        try:
            done = self.ctest(*options)
        except subprocess.TimeoutExpired:
            return {"timeout"}
        block = done.stdout.split("The following tests FAILED:")
        return set(re.findall(r"^\s*\d+ - (\S+)", block[1], re.M)) if len(block) > 1 else set()

    def outcome(self, source, lines, tests=None):
        """None if it does not build, otherwise the tests that fail now.

        Without `tests` all that a change of this source can reach.
        """
        original = source.read_text()
        started = time.time()
        try:
            source.write_text("\n".join(lines))
            if not self.compiles():
                return None
            if tests is not None:
                return self.failing(tests, stop=True)
            new = lambda f: f.is_file() and f.stat().st_mtime > started
            shared = any(new(f) for pattern in ("*.dylib", "*.so")
                         for f in self.build.glob("**/" + pattern))
            changed = [n for n, command in self.commands.items() if n not in self.broken
                       and (shared or any(new(Path(w)) for w in command if "/" in w))]
            return self.failing(changed)
        finally:
            source.write_text(original)


def statement(lines, i):
    """First line of the statement that line i belongs to."""
    while i > 0 and lines[i - 1].rstrip().endswith("&"):
        i -= 1
    return i


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--count", type=int, default=300, help="places per kind, as in fim.py")
    parser.add_argument("--jobs", type=int, default=6, help="per project")
    options = parser.parse_args()
    places = fim.places(options.count)
    target = fim.CACHE / "tested.json"
    known = {(i, t): v for i, t, v in json.loads(target.read_text())} if target.exists() else {}
    work = {}
    for i, text, verdict in json.loads((fim.CACHE / "compiled.json").read_text())["answers"]:
        p = places[i]
        if p["kind"] == "fortran" and verdict == "compiles":
            origin = Path(p["file"]).relative_to(fim.CACHE / "src")
            source = TREES / origin.parts[1] / Path(*origin.parts[3:])
            work.setdefault(origin.parts[1], {}).setdefault((i, source), []).append(text)

    def project_verdicts(name):
        project, found = None, []
        for (i, source), texts in sorted(work[name].items()):
            texts = [t for t in texts if (i, t) not in known]
            if not texts:
                continue
            project = project or Project(name, options.jobs)
            p = places[i]
            lines = with_answer(p, p["rest"])
            first = statement(lines, p["line"])
            reached = project.outcome(source, lines[:first] + ['error stop "reached"']
                                      + lines[first:])
            for text in texts:
                if not reached:
                    verdict = "not reached"
                else:
                    failed = project.outcome(source, with_answer(p, text), reached)
                    verdict = "fails" if failed is None or failed else "passes"
                found.append((i, text, verdict))
                print(name, i, verdict, "|", p["rest"][:50], "|", text[:50], flush=True)
        return found

    with ThreadPoolExecutor(len(work) or 1) as pool:
        for found in pool.map(project_verdicts, work):
            known.update({(i, t): v for i, t, v in found})
    target.write_text(json.dumps([[i, t, v] for (i, t), v in sorted(known.items())]))
    print({v: list(known.values()).count(v) for v in sorted(set(known.values()))})


if __name__ == "__main__":
    main()
