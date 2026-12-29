"""Measure source-change triage only. No downstream answer verdicts."""

import argparse
import hashlib
import json
import platform
import subprocess
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from statistics import median

from packages.core.changes import VERSION, compare_passages
from packages.core.diff import compare
from packages.core.inference import load_models
from packages.core.passages import split_version


def cases():
    examples = json.loads(Path("benchmarks/changes.json").read_text(encoding="utf8"))
    # Vendored excerpt pairs from our own repository keep shallow checkouts reproducible.
    real = json.loads(Path("benchmarks/revisions.json").read_text(encoding="utf8"))
    return examples + real


def chunks(text):
    return list(
        split_version(
            {
                "project_id": "bench",
                "source_id": "bench",
                "id": "v",
                "normalized_content": text,
            }
        )
    )


def verdict(rows):
    labels = {r["classification"] for r in rows}
    if labels - {"unknown", "equivalent"}:
        return "change"
    return "unknown" if "unknown" in labels else "same"


def run(data, mode: str, model=None) -> dict:
    outputs = []
    times = []
    counts: Counter[str] = Counter()
    for name, old, new, gold in data:
        start = time.perf_counter()
        if mode == "lines":
            result = compare(old, new)
            prediction = (
                "same" if result["kind"] in {"metadata", "format_or_move"} else "change"
            )
            labels = [result["kind"]]
        else:
            result = compare_passages(chunks(old), chunks(new), model=model)
            prediction = verdict(result["passages"])
            labels = [r["classification"] for r in result["passages"]]
            counts["nli_pairs"] += result["nli_pairs"]
        times.append((time.perf_counter() - start) * 1000)
        counts["correct"] += int(gold == prediction)
        counts["abstentions"] += int(prediction == "unknown")
        counts["missed_changes"] += int(gold == "change" and prediction != "change")
        counts["false_alarms"] += int(gold == "same" and prediction == "change")
        outputs.append(
            {"case": name, "gold": gold, "prediction": prediction, "signals": labels}
        )
    return {
        "mode": mode,
        "total": len(data),
        **counts,
        "median_ms": round(median(times), 3),
        "p95_ms": round(sorted(times)[(len(times) * 95 - 1) // 100], 3),
        "results": outputs,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--models")
    parser.add_argument("--output", type=Path)
    opt = parser.parse_args()
    data = cases()
    reports = [run(data, "lines"), run(data, "rules")]
    model = None
    if opt.models:
        model = load_models(opt.models)
        reports.append(run(data, "hybrid", model))
    report = {
        "timestamp": datetime.now(UTC).isoformat(),
        "platform": platform.platform(),
        "processor": platform.processor(),
        "python": platform.python_version(),
        "algorithm": VERSION,
        "lock_sha256": hashlib.sha256(Path("uv.lock").read_bytes()).hexdigest(),
        "algorithm_commit": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], text=True
        ).strip(),
        "dataset_sha256": hashlib.sha256(
            json.dumps(data, ensure_ascii=False).encode()
        ).hexdigest(),
        "embedding": model.embedding if model else None,
        "verifier": model.verifier if model else None,
        "runs": reports,
    }
    if opt.output:
        opt.output.parent.mkdir(exist_ok=True, parents=True)
        opt.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf8")
    for batch in reports:
        print({k: v for k, v in batch.items() if k != "results"})


if __name__ == "__main__":
    main()
