import re
from collections import Counter
from typing import Protocol


class ChangeDetector(Protocol):
    def __call__(self, old: str, new: str) -> dict: ...


def compare(old: str, new: str) -> dict:
    def blocks(text):
        return Counter(
            " ".join(line.split()) for line in text.splitlines() if line.strip()
        )

    a, b = blocks(old), blocks(new)
    removed = list((a - b).elements())
    added = list((b - a).elements())

    def numbers(lines):
        return Counter(re.findall(r"\d+(?:\.\d+)?", " ".join(lines)))

    if old == new:
        kind = "metadata"
    elif a == b:
        kind = "format_or_move"
    elif not added:
        kind = "removed"
    elif not removed:
        kind = "added"
    elif numbers(added) != numbers(removed):
        kind = "numeric"
    else:
        kind = "edited"
    return {
        "kind": kind,
        "removed": removed,
        "added": added,
        "method": "line-multiset-v1",
    }
