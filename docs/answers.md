# Tracking delivered answers

Use Python 3.11 or later. The SDK is local and unpublished. From the repository root install it into a virtual environment with `python -m pip install ./packages/python-sdk python-dotenv` or `uv sync --frozen && uv pip install --no-deps ./packages/python-sdk`. Run the example with that environment's Python interpreter. The example reads LOCAL_KEY from the root .env file. The SDK itself accepts an explicit api_key or VERIREBASE_API_KEY.

## Exercise the whole workflow

Choose one of the following modes after running `python setup_local.py` once.

### Offline fixture

Add `VR_FIXTURE=1` to .env for this demo, then run the commands below. The fixture recognizes one fictional refund sentence. All other inputs fall back to unverified sentence candidates. Remove that setting and recreate the worker to disable the fixture.

```sh
docker compose up --build --wait -d
python examples/basic-rag/demo.py
```

The example retrieves one of three fictional policy documents using word overlap, prints the answer, and records its version and exact passage. It then writes a new policy revision before polling the analysis job. Each new demo delivery gets its own answer ID. Repeated runs intentionally replay the original retrieval snapshot. Open **Answers** in the dashboard, search for "refund" and compare the recorded v1 quote with v2 in **Sources**.

### Local CPU models

The following explicit download fetches approximately 1.15 GB of model files from Hugging Face into the ignored .models directory. The Compose overlay also downloads a CPU inference image. No model weights are bundled.

```sh
python -m packages.core.models --llm
docker compose -f docker-compose.yml -f compose.models.yml -f compose.local.yml up -d --build --wait
```

For generation as well as extraction use these environment variables in the shell that runs the demo. PowerShell example

```powershell
$env:DEMO_LLM_URL = "http://127.0.0.1:18091/v1"
$env:DEMO_LLM_MODEL = "qwen2.5-0.5b-instruct-q4_k_m"
$env:EXPECT_VERIFIED = "1"
python examples/basic-rag/demo.py
```

In a POSIX shell use `DEMO_LLM_URL=http://127.0.0.1:18091/v1 DEMO_LLM_MODEL=qwen2.5-0.5b-instruct-q4_k_m EXPECT_VERIFIED=1 python examples/basic-rag/demo.py`. EXPECT_VERIFIED is an optional smoke assertion. The example otherwise uses the retrieved sentence verbatim. Stop this stack with `docker compose -f docker-compose.yml -f compose.models.yml -f compose.local.yml down`.

The local extractor serves a small instruction model on loopback port 18091 without authentication. The worker uses its internal Compose address. The 4096-token context and small model can cause partial results. Keep it private. The full local overlay overrides any remote extractor configuration.

### Other providers

An optional OpenAI-compatible chat endpoint must support strict JSON schema responses. Set VR_LLM_URL (including /v1), VR_LLM_MODEL and optionally VR_LLM_KEY in .env and recreate the worker. For a host service use an address reachable from inside the worker. Only use an authorized endpoint. **The worker sends the delivered answer text to the configured extractor.** The separate example generator sends the question and retrieved passage to DEMO_LLM_URL if set and supports DEMO_LLM_KEY. Neither provider can select tools or write evidence coordinates. No hosted service is enabled by default.

For local semantic scoring with an external extractor, download only ONNX assets using `python -m packages.core.models` and start Compose with the first two files only. Without semantic models the verifier requires exact full paragraph equality and an extracted factual claim. Without an extractor every claim is candidate_only, even if an identical passage was retrieved.

## Python integration

```python
from datetime import datetime, timezone
from verirebase import RecallClient

with RecallClient() as client:
    source = client.register_source(
        external_id="returns",
        title="Returns",
        content="Returns close after 7 days.",
        idempotency_key="returns-initial",
    )
    passage = client.chunks(source.source_id, source.version_id)[0]
    # Use this passage during generation. Record only after successful delivery.
    print(passage.text, flush=True)
    record = client.track_answer(
        external_answer_id="support-delivery-001",
        question="When do returns close?",
        answer=passage.text,
        delivered_at=datetime.now(timezone.utc),
        user_ref="user-42",
        sources=[
            {
                "version_id": source.version_id,
                "chunk_id": passage.id,
                "kind": "retrieved",
            }
        ],
    )
    print(client.wait(record.job_id))
    print(client.claims(record.answer_id))
```

Use a unique external_answer_id per delivery. The SDK preserves the body, timestamp and key across at most three attempts on transient transport errors, 408, 429 or selected 5xx responses. On application-level replay supply the original timestamp and identical payload. Catch APIError for explicit failures and TimeoutError for a pending job. There is no local spool. Omit the question only with an opaque context_ref. Avoid direct recipient identifiers.

## Contract and interpretation

- POST /v1/answers accepts the SDK fields, model_ref, prompt_ref and knowledge_scope. The server requires an offset-aware delivered_at. The SDK defaults to its current UTC time. A 202 response includes answer_id, job_id and initial status.
- GET /v1/answers accepts q, status, user_ref, source_id, delivered_from (inclusive), delivered_to (exclusive), limit and cursor. GET /v1/answers/{id} returns the original answer, reference kinds, revisions and analysis metadata. GET /v1/answers/{id}/claims returns ordered claims with occurrence spans, quote offsets, scores and method IDs.
- GET /v1/sources/{source_id}/versions/{version_id}/chunks returns paragraph IDs and offsets for retrieval. Offsets are zero-based Unicode code points with exclusive ends. Answer spans address the exact original answer. Evidence spans address the NFC, LF-normalized source version. Migration 002 backfills existing versions and keeps M1 IDs intact.
- References are retrieved or cited. Neither label establishes support. Invalid or inaccessible IDs fail with 404. A missing source list is untracked_evidence. Document-only references, context-only records, uncertain claims, invalid provider outputs and limits produce partial coverage. Inspect job.result.limitations and completed/attempted counts. Only extracted factual claims are eligible for support. Scores measure agreement with recorded text, not the correctness of an answer today.
- The database reserves each answer for five minutes. Workers run inference outside transactions and publish results atomically using an attempt counter. Unexpected worker failures retry up to three attempts with backoff. Invalid or unavailable model responses retain candidate spans for inspection. There is no automatic correction or revalidation against a newer source in M2.

## Reproducibility and limits

The extractive-v2 prompt requires ordered, contiguous spans covering the answer. Exact duplicates share an occurrence list. This conservative approach rejects paraphrases and can leave compound claims unresolved. Limits are 16,000 answer characters, 16 references, 48 distinct claims, 128 passages, and 128 NLI pairs. Paragraphs beyond the 512th are merged into the last chunk. Passages over 4,096 characters are skipped. The worker ranks by word-set Jaccard similarity and cosine similarity of normalized, mean-pooled embeddings. VR_TOP_K defaults to 10 (range 1–10). Overlength inputs are flagged, never silently truncated. NLI uses passage first, claim second and model-config label IDs. Support requires entailment of at least 0.90 and matching numeric, unit and negation cues. Contradiction at 0.80 blocks an aggregate support verdict. Heuristics and thresholds are uncalibrated.

Model sources are [MiniLM](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/tree/1110a243fdf4706b3f48f1d95db1a4f5529b4d41), [DeBERTa NLI](https://huggingface.co/cross-encoder/nli-deberta-v3-small/tree/fa2804872c3b4bd748f38c0185cc85775361e735) and [Qwen2.5 GGUF](https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/tree/9217f5db79a29953eb74d5343926648285ec7e67). Review upstream licenses before use. The ONNX runtime uses CPU execution and no remote inference. Tests are functional smoke checks, with no measured general accuracy claim.
