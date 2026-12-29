# M3 change detection seed evaluation

The [measured run](reports/m3.json) compares 31 revision pairs on CPU. It records every prediction, execution environment, algorithm commit, lockfile hash, dataset hash and exact model revisions. This is a small development set with no independent human adjudication. It cannot establish held-out accuracy or performance on delivered answers.

| Method | Exact labels | Unknown outputs | Missed changes | False alarms |
| --- | ---: | ---: | ---: | ---: |
| M2 line multiset | 23/31 | 0 | 0 | 5 |
| Alignment and rules | 23/31 | 10 | 3 | 1 |
| Alignment, rules, MiniLM and DeBERTa | 29/31 | 4 | 1 | 1 |

The hybrid method flagged the rewrite from “Shipping is free” to “There is no charge for shipping” because of the negation cue. It abstained on the rewritten project overview. Three other abstentions correctly identified ambiguous comparison cases. The line baseline missed no changes but flagged five equivalent rewrites. The hybrid run used nine bidirectional NLI pairs. No LLM was used in the measured run.

## Data and scoring

[changes.json](changes.json) contains 27 original fictional pairs. [revisions.json](revisions.json) contains four actual repository edits between e14f373 and d65c959, taken from the README overview, installation instructions, milestone description and CONTRIBUTING migration instructions. Both files follow the repository's licensing status. Each row contains an ID, old text, new text and expected label. The older seed.json remains a separate line-level regression set.

Use change for materially different information, changed instructions, new restrictions or added and removed content. Use same when meaning is preserved, including reordering without a scope change. Use unknown for intentionally ambiguous alignments. A structural review flag, material cue, contradiction or one-way entailment predicts change. Otherwise any unresolved passage predicts unknown. Only entirely equivalent comparisons predict same. The line baseline predicts same for unchanged or whitespace and movement labels. Exact matches include matching unknown labels. A missed change includes abstention on a gold change. A false alarm is a change prediction on a gold same pair.

## Reproduce

From the checkout with uv and Python 3.12, use the following commands. The last two require network access for model files and packages on first use.

```sh
uv run --frozen python -m packages.evaluation.changes
python -m packages.core.models
uv run --frozen --extra models python -m packages.evaluation.changes --models .models --output .pytest_cache/m3-run.json
```

Latency covers one pass of comparison per pair, including segmentation for M3. Model loading, downloads, HTTP and database work are excluded. The small sample and hardware variation limit timing comparisons. Keep new regression cases in tests and version the evaluation set separately.
