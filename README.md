# fortedit-bench

Which model completes a line best in [fortedit](https://github.com/lazy-fortran/fortedit)? The benchmark asks fill-in-the-middle (FIM) models for the rest of a line in Fortran, C, Python, LaTeX equations and LaTeX text, with the text around the cursor that the editor sends.

The 1500 places, 300 of each kind, are in 220 public files listed in `sources.txt` with repository and commit. The files were added between October 15 and December 29, 2026. An answer is judged in this order:

1. The same text as the original is right.
2. The compiler decides next. The same machine code, syntax tree or typeset formula is right, an error is wrong.
3. The tests of the Fortran projects run on answers that compile but behave differently. A failing test is wrong.
4. Up to three language models judge the rest, and their median counts. Planted errors measure how much each judge misses.

## Use

It needs Python 3 with matplotlib, [llama.cpp](https://github.com/ggml-org/llama.cpp), GCC, CMake and LaTeX.

```bash
./fim.py fetch                     # the source files
./fim.py run MODEL.gguf            # answers and delays of a model
./fim.py run NAME --url URL --key-file FILE    # of a hosted model
./check.py                         # compile the answers
./check_tests.py                   # run the projects' tests
./judge.py MODEL.gguf              # verdicts of a judge
./report.py FOLDER                 # figures and tables
```

`check.py` and `check_tests.py` need the projects built under `~/.cache/fortedit-bench/trees`, as their first lines describe. Everything fetched and recorded stays in `~/.cache/fortedit-bench`, because it contains the code of other people.

## Licence

MIT for the scripts. The listed files belong to their authors and are not part of this repository.
