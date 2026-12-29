"""Rank only caller-authorized passages. Candidate links are never proof."""

import re
import time
from collections import Counter


def tokens(text):
    return set(re.findall(r"\w+", text.casefold()))


def facts(text):
    return Counter(
        re.findall(
            r"[$€£¥]|\d+(?:[.,]\d+)?%?|\b(?:never|no|not|without|except|unless|only|if|days?|hours?|minutes?|months?|years?|weeks?|kg|g|mg|km|cm|mm|ml|lbs?)\b|n['’]t\b",
            text.casefold(),
        )
    )


def analyze(items, passages, meta, model=None, k=10):
    start = time.monotonic()
    limits = set(meta["limitations"])
    meta["embedding_model"] = model.embedding if model else None
    meta["verification_model"] = model.verifier if model else "exact-paragraph-v1"
    meta["top_k"] = k
    candidates = []
    for p in passages:
        if p["quote"] != p["text"] or p["end_offset"] - p["start_offset"] != len(
            p["text"]
        ):
            limits.add("INVALID_QUOTE")
            continue
        if len(p["text"]) > 4096:
            limits.add("PASSAGE_TOO_LONG")
            continue
        vector = model.vector(p["text"]) if model else None
        if model and vector is None:
            limits.add("EMBEDDING_LIMIT")
        candidates.append((p, tokens(p["text"]), vector))
    remaining = 128
    for item in items:
        text = item["text"]
        words = tokens(text)
        vec = model.vector(text) if model and len(text) <= 4096 else None
        if model and vec is None:
            limits.add("EMBEDDING_LIMIT")
        ranked = []
        for passage, other, vector in candidates:
            lexical = len(words & other) / max(1, len(words | other))
            similarity = (
                float(vec @ vector) if vec is not None and vector is not None else None
            )
            score = lexical if similarity is None else (lexical + similarity) / 2
            ranked.append((score, passage, {"lexical": lexical, "cosine": similarity}))
        links = []
        if len(ranked) > k:
            limits.add("TOP_K")
        factual = item["kind"] == "factual" and item["extraction_status"] == "extracted"
        for _, p, scores in sorted(ranked, key=lambda x: -x[0])[:k]:
            quote = p["quote"]
            relation = "unverified"
            if model and remaining and len(text) <= 4096:
                remaining -= 1
                values = model.scores(quote, text)
                if values is None:
                    limits.add("NLI_LIMIT")
                else:
                    scores.update(values)
                    if factual:
                        if values["contradiction"] >= 0.8:
                            relation = "contradicts"
                        elif values["entailment"] >= 0.9 and facts(quote) == facts(
                            text
                        ):
                            relation = "verified_support"
                        elif values["neutral"] >= 0.8:
                            relation = "neutral"
            elif model:
                limits.add("NLI_LIMIT")
            elif factual and text == quote:
                relation = "verified_support"
            if not model and not scores["lexical"]:
                continue
            links.append(
                {
                    "chunk_id": p["id"],
                    "source_id": p["source_id"],
                    "version_id": p["version_id"],
                    "quote": quote,
                    "start_offset": p["start_offset"],
                    "end_offset": p["end_offset"],
                    "relation": relation,
                    "scores": scores,
                    "verifier_version": meta["verification_model"],
                }
            )
        relations = {link["relation"] for link in links}
        item["evidence"] = links
        item["evidence_status"] = (
            "verified_support"
            if "verified_support" in relations and "contradicts" not in relations
            else "unverified"
        )
        if item["evidence_status"] == "unverified":
            limits.add("UNRESOLVED_CLAIM")
    meta.update(
        limitations=sorted(limits),
        attempted=len(items),
        completed=sum(c["evidence_status"] == "verified_support" for c in items),
        verification_ms=round((time.monotonic() - start) * 1000),
    )
