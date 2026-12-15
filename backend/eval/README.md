# Evaluation

## Fault injection: are the code checks as strict as we say?

Haq says no LLM can overrule its code checks. `mutation.py` tests that claim against the shipped code.

1. **Corpus.** `build_corpus.py` turns 5 real government scholarship PDFs into 1,122 clauses, using the backend's own extraction and segmentation. `corpus/sources.json` lists each URL and SHA-256. Scanned pages are skipped, because OCR needs an LLM and the corpus must come out the same every time.
2. **Correct claims.** Every sentence with a figure becomes a claim with a verbatim quote, the shape every verified claim in Haq has. That gives 321 claims.
3. **Injected errors.** Each claim is then broken in one labelled way. The breaks are a changed figure, an invented amount, a unit dropped ("Rs. 2.50 lakh" said as "Rs. 2.50"), a paraphrased quote, a wrong clause, and a clause from another document. The same set is run against OCR-noised clauses and through the translation number guard.
4. **Verdicts.** `check_claim()` and `numbers_match()` decide every case. The script makes no LLM calls, uses a fixed seed, and runs in about 10 seconds.

```
cd backend
uv run python -m eval.mutation        # writes results/mutation.{json,md}
```

`tests/unit/test_eval_mutation.py` runs it in CI and fails if a rate drops.

### Results

| Check | Injected errors caught | Correct items wrongly rejected |
|---|---|---|
| Citation and figure checks | 1,920 / 1,920 (100%) | 0 / 353 (0%) |
| Same, on OCR-noised clauses (2% and 5% letter noise) | 636 / 642 (99.1%) | 26 / 642 (4.0%) |
| Translation number guard | 621 / 621 (100%) | 0 / 321 (0%) |

**Bug found and fixed.** Before the fix in `app/claims/numbers.py`, "Rs.2.50 lakh" was read as Rs. 2.50 when no space followed "Rs.". Two claims whose amount was 100,000 times too small passed, and two correct claims were rejected. The baseline is in `results/mutation_before_parser_fix.md`.

### What this does not show

- **Meaning.** A claim that reverses the meaning but keeps the figures passes every code check (0 of 321 flagged). That is the job of the LLM entailment step, which this script does not run.
- **Figure swaps on OCR text.** Figures are compared as a set there, so a figure that appears elsewhere in the same clause passes. This happened in 6 of 642 cases.
- **Wrongly rejected OCR text.** Most of the 26 cases are noise in a word attached to a figure: "lakh" becoming "lakb", a month name, or "2ndfloor". Number tokens keep letters glued to them.
- **Translations are synthetic.** They keep every figure while rewriting its form: Devanagari digits, lakh amounts and Hindi month names. They are not real model output.
- **Recall.** This says nothing about whether the extractor finds every fact. That needs a hand-labelled set.
