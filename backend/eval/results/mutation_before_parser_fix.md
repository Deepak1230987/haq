# Fault injection results

321 correct claims built from 1,122 clauses of 5 real government PDFs, each then broken in one labelled way. Decided by the backend's own `check_claim()` and `numbers_match()`. Seed 26.

| Check | Injected errors caught | Correct items wrongly rejected |
|---|---|---|
| Citation and figure checks | 1,918 / 1,920 (99.90%) | 2 / 353 (0.57%) |
| Same, on OCR-noised clauses | 636 / 642 (99.07%) | 26 / 642 (4.05%) |
| Translation number guard | 621 / 621 (100.00%) | 0 / 321 (0.00%) |

Meaning reversed with the same figures: code checks flagged 0 / 321 (0.00%). These are left to the LLM entailment step and are not counted above.

| Group | Kind | Expected | n | Flagged | Reasons |
|---|---|---|---|---|---|
| claims | amount_unit_dropped | reject | 9 | 7 | NUMBER_NOT_IN_QUOTE 7 |
| claims | claim_figure_changed | reject | 321 | 321 | NUMBER_NOT_IN_QUOTE 321 |
| claims | clause_from_other_document | reject | 321 | 321 | QUOTE_NOT_IN_SOURCE 321 |
| claims | correct | pass | 321 | 0 |  |
| claims | correct_figure_reformatted | pass | 32 | 2 | NUMBER_NOT_IN_QUOTE 2 |
| claims | invented_figure | reject | 321 | 321 | NUMBER_NOT_IN_QUOTE 321 |
| claims | meaning_reversed_same_figures | entailment | 321 | 0 |  |
| claims | quote_and_claim_figure_changed | reject | 321 | 321 | QUOTE_NOT_IN_SOURCE 321 |
| claims | quote_paraphrased | reject | 306 | 306 | QUOTE_NOT_IN_SOURCE 306 |
| claims | wrong_clause_cited | reject | 321 | 321 | QUOTE_NOT_IN_SOURCE 321 |
| ocr | correct@2% | pass | 321 | 6 | QUOTE_NOT_IN_SOURCE 6, figure_misread 6 |
| ocr | correct@5% | pass | 321 | 20 | QUOTE_NOT_IN_SOURCE 20, figure_misread 13, wording_below_threshold 7 |
| ocr | quote_and_claim_figure_changed@2% | reject | 321 | 318 (fuzzy match alone would accept 320) | QUOTE_NOT_IN_SOURCE 318, figure_found_elsewhere_in_clause 3 |
| ocr | quote_and_claim_figure_changed@5% | reject | 321 | 318 (fuzzy match alone would accept 298) | QUOTE_NOT_IN_SOURCE 318, figure_found_elsewhere_in_clause 3 |
| translation | figure_changed | reject | 321 | 321 |  |
| translation | figure_dropped | reject | 300 | 300 |  |
| translation | figures_kept | pass | 321 | 0 |  |
