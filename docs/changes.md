# Comparing source revisions

Open **Sources**, choose a document with at least two revisions, and use **Passage changes** to switch revision pairs. The comparison is saved, so it remains available after refreshing or revisiting a source. Each passage shows the original excerpts, section paths, Unicode offsets, classification and rationale. Use **Include unchanged passages** to see exact matches. The counts cover the whole comparison. Navigation below the results is per 100 rows.

## API

After POST /v1/sources/{id}/versions, poll GET /v1/jobs/{job_id}. The M2 line summary remains available under result.kind, added and removed. Use result.comparison for the new algorithm, thresholds, model identifiers, counts and limitations. A completed job can still contain uncertain classifications.

```sh
curl -H "Authorization: Bearer $VERIREBASE_API_KEY" \
  "http://127.0.0.1:8000/v1/sources/$SOURCE_ID/changes?revision=2"
```

The response contains items in descending target-revision order. Each event has the same UUID as its job. The revision filter selects the new revision of an adjacent pair. Omit it to browse the history, using limit (default 5, maximum 20) and next_cursor as cursor. Each item has old_version_id, new_version_id, status, summary, passages and next_offset. When next_offset is present, request that revision with offset set to the returned value.

Passage rows include old and new excerpts, old_chunk_id and new_chunk_id, kind, classification, rationale, alignment_score and signals. Offsets are zero-based Unicode code points, end-exclusive in the normalized source. A missing side is null. A change to scope, content type, effective time or change intent adds a metadata_only row with the changed fields, even if there are also text edits.

## Reading the results

| Observation | Interpretation |
| --- | --- |
| equivalent | Matching whitespace-normalized fingerprints or high entailment in both directions. |
| moved | Same text at another position. Changes to the heading path require scope review. |
| added or removed | No confident counterpart. Both categories retain the available excerpt. |
| modified | Aligned text with different wording. Material cues, contradiction, one-way entailment, a model suggestion or uncertainty explain the label. |
| unknown | A split, merge, competing matches or inadequate evidence needs review. |
| metadata_only | Review the prior and current values before applying a policy to historical answers. |

The first NLI premise is the new passage and the hypothesis is the old passage. Reverse inference swaps them. One-way entailment does not prove a particular historical policy applies. M3 makes no claim about which delivered answers need correction.

## Algorithm and bounds

The worker reads both immutable source snapshots, checks each M2 chunk against its exact substring and subdivides it at Markdown hash headings, list items and paragraph boundaries. The heading stack is carried between chunks. Long sections split at whitespace where possible, with a hard cap of 900 code points per piece. Each piece keeps the parent chunk ID. Fingerprints collapse whitespace without changing the stored evidence. Exact matches use section path first and preserve duplicate occurrences. A longest increasing subsequence separates ordinary index shifts from movement. Exact splits and merges of two to four adjacent parts and near ties are marked ambiguous.

For remaining blocks, compare word overlap and character trigrams, numeric templates and optional MiniLM cosine similarity. Different heading paths incur a penalty. Above 16,384 potential pairs the worker checks nearby positions and candidates selected with rare shared words. Embeddings are limited to 96 unmatched blocks combined. Each event permits 32 bidirectional NLI pairs and three optional LLM suggestions. Limits and unavailable models appear in summary.limitations. Over 4,096 pieces on either side, the worker fails explicitly with PASSAGE_LIMIT. A failed comparison never deletes a revision.

Numbers, dates, duration and currency units, negation and conditions take precedence over semantic similarity. The rules are English heuristics with incomplete unit and language coverage. The parser is not a full Markdown renderer. Tables, nested lists, code fences and nonlocal edits can confuse the matcher. Review the excerpts before acting.

## Configuration and upgrade

Run the normal Compose startup or the [local CPU setup](answers.md). Alembic migration 003 adds change_events and passage_changes. Old source jobs are queued for deterministic local backfill without model calls. Existing revision, chunk and evidence IDs remain intact. New comparisons have priority. The worker reserves a five-minute lease, releases the transaction for inference, then atomically publishes the result if the attempt still owns the lease. A downgrade to 002 drops M3 comparison history. Back up the database before downgrading.

| Worker environment variable | Default | Purpose |
| --- | --- | --- |
| VR_CHANGE_ALIGNMENT | 0.30 | Minimum candidate score |
| VR_CHANGE_AMBIGUITY | 0.045 | Maximum gap treated as a tie |
| VR_CHANGE_ENTAILMENT | 0.91 | Entailment threshold |
| VR_CHANGE_CONTRADICTION | 0.85 | Contradiction threshold |
| VR_CHANGE_LLM | 0 | Set to 1 only to authorize sending unresolved before and after text to the configured VR_LLM_URL |

Thresholds must be greater than zero and at most one. They are uncalibrated. The optional advisor uses VR_LLM_MODEL and VR_LLM_KEY. It can return a constrained suggestion when rules and inference are inconclusive. An LLM suggestion alone cannot establish equivalence, choose evidence, change effective dates or trigger actions. Scores and labels are advisory. See [seed results](../benchmarks/README.md) for known failures.
