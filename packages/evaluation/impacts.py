"""Conditional evaluation from recorded, prealigned evidence to impact decisions."""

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

from apps.worker.impacts import reason
from packages.core.impact import VERDICTS, VERSION, Policy, compare_claim, decide, utc
from packages.core.inference import load_models

POSITIVE = {"outdated", "correction_required"}


def cases():
    return json.loads(Path("benchmarks/impacts.json").read_text(encoding="utf8"))


def choose(case):
    if not case.get("linked", True):
        return None
    link = {"chunk_id": "c", "version_id": "v"}
    verified = case.get("verified", True)
    return reason(
        [link] if verified else [],
        [{"chunk_id": None}] if case.get("document") else [link],
        {"c"} if case["claim"] != case["new"] else set(),
        "v",
        case["new"] is None,
        False,
        verified,
    )


def evaluate(case, model, ignore_time=False):
    policy = Policy(
        utc("2025-01-01"),
        case.get("question", "What is the policy?"),
        case.get("scope", {}),
        case.get("verified", True),
        utc(case.get("effective", "2024-01-01"))
        if case.get("effective", True)
        else None,
        case.get("intent", "retroactive_correction"),
        {"region": case["region"]} if case.get("region") else {},
        {"region": case["region"]} if case.get("region") else {},
        utc("2026-01-01"),
    )
    new = case["new"]
    relation, detail = (
        compare_claim(case["claim"], new, model)
        if new
        else ("removed", {"method": "withdrawn"})
    )
    observations = [
        {"changed": True, "rank": case.get("rank", 1), "relation": relation}
    ]
    if case.get("other"):
        observations.append(
            {"changed": False, "rank": case["other"], "relation": "supports"}
        )
    if ignore_time and relation == "contradicts":
        return "correction_required", detail
    return decide(policy, observations, [])[0], detail


def ratio(n, d):
    return round(n / d, 4) if d else None


def score(rows):
    total = len(rows)
    gold = sum(r["gold"] in POSITIVE for r in rows)
    pred = sum(r["prediction"] in POSITIVE for r in rows)
    tp = sum(r["gold"] in POSITIVE and r["prediction"] in POSITIVE for r in rows)
    confusion = Counter((r["gold"], r["prediction"]) for r in rows)
    resolved = [r for r in rows if r["prediction"] != "needs_review"]
    per = {}
    for label in VERDICTS:
        support = sum(r["gold"] == label for r in rows)
        predicted = sum(r["prediction"] == label for r in rows)
        per[label] = ratio(2 * confusion[label, label], support + predicted)
    return {
        "cases": total,
        "candidate_reduction": ratio(sum(not r["selected"] for r in rows), total),
        "coverage": ratio(len(resolved), total),
        "resolved_accuracy": ratio(
            sum(r["prediction"] == r["gold"] for r in resolved), len(resolved)
        ),
        "candidates": sum(r["selected"] for r in rows),
        "gold_positive": gold,
        "candidate_recall": ratio(
            sum(r["selected"] and r["gold"] in POSITIVE for r in rows), gold
        ),
        "tp": tp,
        "fp": pred - tp,
        "fn": gold - tp,
        "precision": ratio(tp, pred),
        "recall": ratio(tp, gold),
        "f1": ratio(2 * tp, pred + gold),
        "false_positive_rate": ratio(pred - tp, total - gold),
        "verdict_matches": sum(r["prediction"] == r["gold"] for r in rows),
        "abstentions": sum(r["prediction"] == "needs_review" for r in rows),
        "per_verdict_f1": per,
        "macro_f1": round(sum(v or 0 for v in per.values()) / len(per), 4),
        "confusion": {
            label: {predicted: confusion[label, predicted] for predicted in VERDICTS}
            for label in VERDICTS
        },
    }


def run(data, mode: str, model=None):
    rows = []
    times = []
    for case in data:
        start = time.perf_counter()
        selected = choose(case) is not None
        linked = case.get("linked", True)
        old, new = case["claim"], case["new"]
        detail = {}
        if mode == "all":
            selected = True
        elif mode == "document":
            selected = linked
        elif mode == "exact":
            selected = linked and old != new
        elif mode == "cosine":
            selected = linked and (
                new is None or float(model.vector(old) @ model.vector(new)) < 0.85
            )
        if not selected:
            prediction = "valid"
        elif mode in {"document", "exact", "cosine"}:
            prediction = "correction_required"
        elif mode == "nli_only":
            scores = model.scores(new, old) if new else None
            prediction = (
                (
                    "correction_required"
                    if scores["contradiction"] >= 0.9
                    else "valid"
                    if scores["entailment"] >= 0.92
                    else "needs_review"
                )
                if scores
                else "unsupported"
            )
            detail = {"method": "nli" if scores else "withdrawn"}
        else:
            prediction, detail = evaluate(
                case, None if mode == "rules" else model, mode == "no_time"
            )
        times.append((time.perf_counter() - start) * 1000)
        rows.append(
            {
                "name": case["name"],
                "gold": case["gold"],
                "selected": selected,
                "prediction": prediction,
                "method": detail.get("method"),
            }
        )
    return {
        "mode": mode,
        **score(rows),
        "nli_calls": sum(r["method"] == "nli" for r in rows),
        "median_ms": round(median(times), 3),
        "p95_ms": round(sorted(times)[(len(times) * 95 - 1) // 100], 3),
        "rows": rows,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--models")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    model = load_models(args.models) if args.models else None
    data = cases()
    modes = ["all", "document", "exact", "rules", "no_time"]
    if model:
        modes.extend(["cosine", "nli_only", "hybrid"])
    reports = [run(data, m, model) for m in modes]
    summary = {
        "timestamp": datetime.now(UTC).isoformat(),
        "algorithm": VERSION,
        "git": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "dataset_sha256": hashlib.sha256(
            json.dumps(data, sort_keys=True).encode()
        ).hexdigest(),
        "platform": platform.platform(),
        "lock_sha256": hashlib.sha256(
            Path("uv.lock").read_bytes().replace(b"\r\n", b"\n")
        ).hexdigest(),
        "cpu": platform.processor(),
        "python": platform.python_version(),
        "embedding": model.embedding if model else None,
        "nli": model.verifier if model else None,
        "runs": reports,
    }
    if args.output:
        args.output.parent.mkdir(exist_ok=True, parents=True)
        args.output.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf8")
    for report in reports:
        print(
            {
                k: report[k]
                for k in (
                    "mode",
                    "candidates",
                    "candidate_recall",
                    "f1",
                    "verdict_matches",
                    "abstentions",
                    "nli_calls",
                )
            }
        )


if __name__ == "__main__":
    main()
