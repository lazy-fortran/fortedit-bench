# fortedit-bench

Which model completes a line best in [fortedit](https://github.com/lazy-fortran/fortedit)? The benchmark asks fill-in-the-middle (FIM) models for the rest of a line in Fortran, C, Python, LaTeX equations and LaTeX text, with the text around the cursor that the editor sends.

The 1500 places, 300 of each kind, are in 220 public files listed in `sources.txt` with repository and commit. The files were added between October 15 and December 29, 2026. An answer is judged in this order:

1. The same text as the original is right.
2. The compiler decides next. The same machine code, syntax tree or typeset formula is right, an error is wrong.
3. The tests of the Fortran projects run on answers that compile but behave differently. A failing test is wrong.
4. Two language models judge the rest, and a third one, which thinks first, decides where they disagree. The median counts. Planted errors measure how much each judge misses.

Every model is asked in the prompt form that suits it. `fim.py forms` compares the forms on 500 other places. Codestral 22B has no token before the answer, so its prompt ends before the word being typed and a grammar repeats that word. Seed-Coder gets the text after the cursor first. The others use llama.cpp's `/infill`.

## Results of 30 December 2026

Usable suggestions in %: identical to the original or equally good. "Code" is the mean of Fortran, C and Python, with its 95 % interval. The delay is the median while typing, on two RTX 5060 Ti with 16 GB each. The local models are 4-bit files.

| Model | Fortran | C | Python | Equations | Code | Delay, ms |
| --- | --- | --- | --- | --- | --- | --- |
| Codestral 25.08 (hosted) | 75 | 74 | 75 | 61 | 75 (72 to 77) | 305 |
| Qwen2.5-Coder 14B | 75 | 72 | 74 | 54 | 74 (71 to 76) | 242 |
| Codestral 22B | 75 | 72 | 72 | 55 | 73 (70 to 76) | 352 |
| Qwen3-Coder 30B (chat) | 70 | 67 | 75 | 51 | 70 (67 to 74) | 84 |
| Seed-Coder 8B | 72 | 68 | 70 | 43 | 70 (66 to 73) | 99 |
| Qwen3-Coder 30B | 70 | 66 | 72 | 54 | 69 (66 to 73) | 98 |
| Qwen2.5-Coder 7B | 65 | 70 | 71 | 48 | 69 (65 to 72) | 112 |
| DeepSeek-Coder V2 Lite | 70 | 66 | 68 | 52 | 68 (65 to 71) | 92 |
| Mellum 2 12B | 68 | 64 | 68 | 52 | 67 (63 to 70) | 88 |
| Granite 4.0 Small | 64 | 63 | 66 | 49 | 64 (60 to 67) | 544 |
| Qwen2.5-Coder 1.5B | 56 | 59 | 62 | 30 | 59 (55 to 62) | 81 |
| Qwen4 35B (line) | 55 | 56 | 58 | 48 | 56 (53 to 60) | 331 |

The first three do not differ measurably. "Chat" and "line" are prompt forms. The judges were Nemochonk 95B and Muse Glimmer 30B, with Qwen3.8 125B for their disagreements.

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
