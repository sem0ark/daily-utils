# Formula speaker evaluation

Measures how well an LLM turns formula-like fragments from PDFs into spoken English
for the TTS reader, against hand-written expected forms, and against the existing
rule-based speaker (`backend/ingest/formulas.py` + the deterministic normalizer).

```
PYTHONPATH=. uv --project backend run python -m backend.eval \
    [--cases FILE...] [--limit N] [--model NAME] [--concurrency 1..4] [--output runs/x.json]
PYTHONPATH=. uv --project backend run python -m backend.eval.compare   # all luna versions, 2 runs each
```

Needs `AI_API_URL` / `AI_API_KEY` (see `.env.example`). The key is never printed or stored.
Reports (`.json` + `.md`) go to `runs/` (git-ignored).

## Call shape (`backend/llm/formula_speaker.py`)

System prompt with the rules, two worked examples as user/assistant turns (they show the
exact input layout and JSON output shape and cannot be mistaken for instructions),
then one user turn: `Context:` (nearest preceding raw paragraphs, 100-200 words with
letterless words dropped, or `none` at the document start) and `Fragments (N):` a numbered
list of at most 20 formulas. The response is a strict JSON array of N strings.
The harness batches consecutive cases of one source, 20 per call, using the context that
precedes the first case of the batch.

## Cases

`cases/*.json` (committed: demo paper and synthetic) and `cases/local/*.json`
(git-ignored excerpts of third-party papers). Fields: `id`, `source`, `category`, `tags`,
`input`, `expected`, `previous_paragraphs` (raw, nearest last).
Categories: equation, inequality, sum_product, set_notation, subscript_superscript, greek,
statistics, scientific_notation, unit, chemical, pseudocode, code, latex_edge, mixed_prose,
edge, long (150+ characters or multi-line).

## Style rules for expected forms

- Numbers as words, as the normalizer does: `forty-five`, `zero point zero five`,
  `four point four three times ten to the minus five`, `ninety-five percent`.
- `x_{ki}` is `x sub k i`; array `a[k][i]` is `a sub k i`; `x^2` `x squared`, `x^3` `x cubed`,
  other powers `x to the power n`.
- `=` equals; `<` is less than; `<=` is less than or equal to; `>=` is greater than or equal to;
  approx is approximately; `+-` plus or minus; `\times`/`\cdot` times; `\in` in; `\notin` is not in;
  `\forall` for all; `\exists` there exists; arrow assignment is set to; `|K|` the size of K.
- Sums: `the sum over k in K of`, `the sum from i equals one to n of`; fractions `a over b`;
  `(3)` after a display equation is `equation three`; citations like `[15]` are an empty string.
- Chemistry uses consistent common names from `backend/ingest/chemistry.py`: `P2O5` is
  phosphorus pentoxide, `B2O3` boron trioxide, `BaO` barium oxide, `SiO2` silicon dioxide,
  and `NaCl` sodium chloride. Glass compositions read percentage then name, with a unit only
  when stated: `40P2O5-25B2O3` is `forty phosphorus pentoxide, twenty-five boron trioxide`.
  Composition dashes are pauses; subtraction keeps `minus`. Unknown formulas use element names
  and number words. Ions use element or polyatomic names plus charge words (`V4+` is `vanadium
  four plus`, `PO4 3-` is `phosphate`); arrows are `yields`. Sample codes and term symbols stay
  letter by letter (`BPV0` is `B P V zero`), as do structural units `BO3` and `BO4`. A stated
  `mol%` is `mole percent`; never invent a unit. The committed-case test rejects formula remnants,
  mixed-case element tokens, digits, composition `dash`, and accidental capital-letter runs.
- Set-builder function arguments remain explicit: `L(k)` is `L of k`, and `J(i)` is `J of i`.
  Use `dot dot dot` for ellipses. Juxtaposed symbols have no invented `times`; say `times` only
  for an explicit multiplication operator. Algorithm line numbers are omitted.
- Units are spelled (`S/cm` siemens per centimeter, `cm-1` inverse centimeters).
- Code: underscores are spaces, `--flag` is `dash dash flag`, `/` slash, `~` tilde, `.` dot.
- Empty or decorative input produces an empty string.

Expected forms are one reasonable reading; where two are defensible the exact-match metric
under-counts. Treat the per-case report as the real signal.

## Metrics

Valid call rate (schema and length), latency min/median/p95/max, approximate prompt tokens
(characters / 4; the client does not return usage), exact match, normalized match
(lowercase, punctuation and hyphens ignored), key-token recall, residual markup
(`\ ^ _ { } $`), unspoken digits, commentary, output/expected length ratio, and the combined
rule score (recall x fraction of clean checks). Every metric is also computed for the
rule-based speaker.
