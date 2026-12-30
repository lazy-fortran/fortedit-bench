# fortedit-bench

Which model completes a line best in [fortedit](https://github.com/lazy-fortran/fortedit)? The benchmark asks fill-in-the-middle (FIM) models for the rest of a line in Fortran, C, Python, LaTeX equations and LaTeX text, with the text around the cursor that the editor sends.

The 1500 places, 300 of each kind, are in 220 public files listed in `sources.txt` with repository and commit. The files were added between October 15 and December 29, 2026. An answer is judged in this order:

1. The same text as the original is right.
2. The compiler decides next. The same machine code, syntax tree or typeset formula is right, an error is wrong.
3. The tests of the Fortran projects run on answers that compile but behave differently. A failing test is wrong.
4. Two language models judge the rest, and a third one, which thinks first, decides where they disagree. The median counts. Planted errors measure how much each judge misses.

Every model is asked in the prompt form that suits it. `fim.py forms` compares the forms on 500 other places. Codestral 22B has no token before the answer, so its prompt ends before the word being typed and a grammar repeats that word. Seed-Coder gets the text after the cursor first. The others use llama.cpp's `/infill`.

## Use

It needs Python 3 with matplotlib, [llama.cpp](https://github.com/ggml-org/llama.cpp), GCC, CMake and LaTeX.

```bash
./fim.py fetch                     # the source files
./fim.py run MODEL.gguf            # answers and delays of a model
./fim.py forms MODEL.gguf          # compare its prompt forms
./fim.py run MODEL.gguf --form chat    # with a form of your choice
./fim.py run NAME --url URL --key-file FILE    # of a hosted model
./check.py                         # compile the answers
./check_tests.py                   # run the projects' tests
./judge.py MODEL.gguf              # verdicts of a judge
./judge.py MODEL.gguf --think --disputed    # the judge that settles disagreements
./report.py FOLDER                 # figures and tables
```

`check.py` and `check_tests.py` need the projects built under `~/.cache/fortedit-bench/trees`, as their first lines describe. Everything fetched and recorded stays in `~/.cache/fortedit-bench`, because it contains the code of other people.

## Licence

MIT for the scripts. The listed files belong to their authors and are not part of this repository.
