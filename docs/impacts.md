# Which answers need attention?

[Set up the SDK](answers.md) and choose the offline refund fixture or the local model stack. Run `python examples/basic-rag/impact_demo.py` with that interpreter. It records four fictional Northwind deliveries with stable idempotency keys. Repeating it retrieves the same jobs. In **Sources**, open a Northwind comparison and select **Inspect impact**. Follow the claim back to its original quote, examine revised evidence and check the reason and dates.

| Demo | Expected outcome |
| --- | --- |
| Correction | An authoritative correction effective before delivery contradicts the answer. |
| Historical | The new deadline took effect later. The original answer was supported at delivery. |
| Ambiguous | The changed number alone cannot establish when or why it changed. |
| Unrelated | Only shipping changed. The verified refund passage needs no check. |

## Record enough context

Set `authority_rank` when registering each source. Lower numbers indicate stronger authority. Older unranked sources can produce review results. Include the question, delivery timestamp, exact revision and chunk IDs in each answer. Put matching source scope fields in `knowledge_scope`. Use `{"intent":"current"}` for an answer that should remain current, or `{"as_of":"2025-01-01T00:00:00Z"}` for a historical question. Supply the full metadata snapshot on each revision, including `effective_from` and `change_intent` when known.

The selected change fixes the target revision. Other verified supporting sources use their current revisions at evaluation. Snapshots record these IDs so reruns can explain differences. Matching starts with M3 passage alignment and searches for lexical overlap within those documents. Exact text and narrowly matched scalar changes use rules. Remaining comparisons can use local NLI with the passage as premise. Missing context, conflicts at the strongest authority, ambiguous scores and insufficient coverage go to review.

| Verdict | Interpretation |
| --- | --- |
| valid | The strongest applicable evidence supports the claim. |
| historically_valid | A later prospective update preserves support at the earlier reference time. |
| outdated | The applicable rule supersedes the answer, including answers requested as current. |
| correction_required | An applicable retroactive correction contradicts the original. |
| unsupported | No adequate support remains, including after withdrawal. |
| needs_review | Resolve uncertain context, evidence or coverage manually. |

## Follow a job

Poll `GET /v1/jobs/{change_event_id}` for `result.impact_job_id`. Poll that job and inspect `result` even when the impact list is empty. Use SDK methods `impacts(job_id=...)` and `impact(id)`. A writer can use `reanalyze` or POST `{"change_event_id":"…"}` to `/v1/analysis/jobs` with a fresh idempotency key. Each rerun adds a revision and retains previous verdicts. Use `withdraw_source` for a withdrawal with the expected previous version ID. Historical records remain readable.

Notifications are committed with database updates. Broker retries and periodic sweeps recover missed deliveries. Workers lease analysis for ten minutes, fence publication by lease and attempt, and allow three attempts. Late claims wake the latest analysis. Rows are unique by change, claim and algorithm revision.

Coverage is limited to tracked dependencies. Each pass scans up to 5,000 linked claims in batches of 100, selects up to 250 new candidates and checks up to five passages per source within a 300-pair budget. Inspect truncation, unresolved answer counts and per-claim limitations. A partial job may contain useful verdicts. Repeating an analysis can encounter the same limits. Untracked facts and newly introduced documents are outside this lookup. No verdict changes or sends an answer.

See the [development benchmark](../benchmarks/README.md) for scope and failure cases.
