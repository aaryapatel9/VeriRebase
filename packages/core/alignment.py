"""Version-local views over immutable M2 chunks. Coordinates address normalized text."""

import re
from bisect import bisect_left
from collections import defaultdict, deque
from dataclasses import asdict, dataclass
from hashlib import sha256

HEADING = re.compile(r"^(#{1,6})[ \t]+(.+)")
LIST = re.compile(r"^(?:[-+*]|\d+[.)])\s+")
MAX_WIDTH = 900
MAX_BLOCKS = 4096


def canonical(text):
    return " ".join(text.split())


@dataclass(frozen=True)
class Block:
    chunk_id: str
    start_offset: int
    end_offset: int
    text: str
    path: tuple[str, ...]
    fingerprint: str

    def evidence(self):
        return asdict(self)


def segment(chunks) -> list[Block]:
    hierarchy: list[tuple[int, str]] = []
    result: list[Block] = []
    for chunk in chunks:
        text = chunk["text"]
        base = chunk["start_offset"]

        def emit(start, end):
            while start < end:
                while start < end and text[start].isspace():
                    start += 1
                cut = min(end, start + MAX_WIDTH)
                if cut < end:
                    space = text.rfind(" ", start + MAX_WIDTH // 2, cut)
                    if space > start:
                        cut = space
                raw = text[start:cut].rstrip()
                if raw:
                    digest = sha256(canonical(raw).encode()).hexdigest()
                    result.append(
                        Block(
                            chunk["id"],
                            base + start,
                            base + start + len(raw),
                            raw,
                            tuple(x[1] for x in hierarchy),
                            digest,
                        )
                    )
                start = cut

        cursor = offset = 0
        for line in text.splitlines(keepends=True):
            title = HEADING.match(line.strip())
            if title or LIST.match(line.strip()) or not line.strip():
                emit(cursor, offset)
                cursor = offset
            if title:
                depth = len(title[1])
                hierarchy = [x for x in hierarchy if x[0] < depth]
                hierarchy.append((depth, canonical(title[2])[:120]))
            offset += len(line)
            if title:
                emit(cursor, offset)
                cursor = offset
            if len(result) > MAX_BLOCKS:
                raise OverflowError("PASSAGE_LIMIT")
        emit(cursor, len(text))
        if len(result) > MAX_BLOCKS:
            raise OverflowError("PASSAGE_LIMIT")
    return result


def ordered(matches: dict[int, int]) -> set[int]:
    """Old indices in a longest increasing subsequence of new positions."""
    ends: list[int] = []
    indices: list[int] = []
    prev = {}
    for i, j in sorted(matches.items()):
        pos = bisect_left(ends, j)
        prev[i] = indices[pos - 1] if pos else None
        if pos == len(ends):
            ends.append(j)
            indices.append(i)
        else:
            ends[pos], indices[pos] = j, i
    stable = set()
    if indices:
        current: int | None = indices[-1]
        while current is not None:
            stable.add(current)
            current = prev[current]
    return stable


def identical(left: list[Block], right: list[Block]) -> dict[int, int]:
    matches: dict[int, int] = {}
    used: set[int] = set()
    for scoped in (True, False):

        def key(b):
            return (b.path if scoped else (), b.fingerprint)

        slots: dict[tuple, deque] = defaultdict(deque)
        for j, b in enumerate(right):
            if j not in used:
                slots[key(b)].append(j)
        for i, b in enumerate(left):
            if i not in matches and slots[key(b)]:
                j = slots[key(b)].popleft()
                matches[i] = j
                used.add(j)
    return matches


def splits(single, many, src, dst) -> tuple[set[int], set[int]]:
    """Flag exact reflow across paragraph boundaries without inventing pairings."""
    lookup: dict[str, list[int]] = defaultdict(list)
    for i in src:
        lookup[canonical(single[i].text)].append(i)
    singles = set()
    parts: set[int] = set()
    for j in dst:
        text = canonical(many[j].text)
        for end in range(j + 1, j + 4):
            if end not in dst:
                break
            text += " " + canonical(many[end].text)
            if text in lookup:
                singles.update(lookup[text])
                parts.update(range(j, end + 1))
    return singles, parts


def features(text):
    lower = canonical(text).casefold()
    return set(re.findall(r"\w+", lower)), {
        lower[i : i + 3] for i in range(len(lower) - 2)
    }


def numeric_template(text):
    return re.sub(r"[+−-]?\d+(?:[.,:]\d+)*", "<n>", canonical(text).casefold())


def dice(a, b):
    return 2 * len(a & b) / max(1, len(a) + len(b))


def candidates(left, right, src, dst, model, limits: set[str]):
    # Small documents use exhaustive comparison. Bound work for large revisions.
    index: dict[str, list[int]] = defaultdict(list)
    target = {}
    for j in sorted(dst):
        target[j] = features(right[j].text)
        for word in target[j][0]:
            index[word].append(j)
    semantic = model is not None and len(src) + len(dst) <= 96
    if model and not semantic:
        limits.add("EMBEDDING_BUDGET")
    vectors = {j: model.vector(right[j].text) for j in sorted(dst)} if semantic else {}
    for i in sorted(src):
        a = left[i]
        words, grams = features(a.text)
        template = numeric_template(a.text)
        if len(src) * len(dst) > 16384:
            limits.add("BOUNDED_ALIGNMENT")
            pool = dst.intersection(range(i - 4, i + 5))
            for word in sorted(words, key=lambda w: (len(index[w]), w))[:6]:
                if len(index[word]) <= 12:
                    pool.update(index[word])
        else:
            pool = dst
        vec = model.vector(a.text) if semantic else None
        for j in sorted(pool):
            b = right[j]
            tokens, trigrams = target[j]
            lexical = 0.55 * dice(words, tokens) + 0.45 * dice(grams, trigrams)
            cosine = None
            score = lexical
            if "<n>" in template and template == numeric_template(b.text):
                score = max(score, 0.84)
            if semantic:
                if vec is None or vectors[j] is None:
                    limits.add("EMBEDDING_LENGTH")
                else:
                    cosine = float(vec @ vectors[j])
                    score = max(score, 0.65 * cosine + 0.35 * lexical)
            if a.path != b.path:
                score *= 0.82
            yield i, j, score, {"lexical": round(lexical, 5), "cosine": cosine}


def align(left, right, model, limits: set[str], threshold: float, margin: float):
    exact = identical(left, right)
    stable = ordered(exact)
    for i, j in sorted(exact.items()):
        moved = i not in stable or left[i].path != right[j].path
        yield i, j, "moved" if moved else "equivalent", 1.0, {}
    src = set(range(len(left))) - exact.keys()
    dst = set(range(len(right))) - set(exact.values())
    a, b = splits(left, right, src, dst)
    c, d = splits(right, left, dst, src)
    uncertain_left, uncertain_right = a | d, b | c
    edges = []
    ranks: dict[tuple, list[float]] = defaultdict(list)
    if src - uncertain_left and dst - uncertain_right:
        for i, j, score, signals in candidates(
            left, right, src - uncertain_left, dst - uncertain_right, model, limits
        ):
            if score >= threshold:
                edges.append((i, j, score, signals))
                ranks["old", i].append(score)
                ranks["new", j].append(score)
    for values in ranks.values():
        values.sort(reverse=True)
    for i, j, score, signals in sorted(edges, key=lambda edge: -edge[2]):
        if i not in src or j not in dst:
            continue
        best = ranks["old", i], ranks["new", j]
        if any(len(v) > 1 and v[0] - v[1] <= margin for v in best):
            uncertain_left.add(i)
            uncertain_right.add(j)
            continue
        if any(v[0] > score for v in best):
            continue
        src.remove(i)
        dst.remove(j)
        yield i, j, "modified", round(score, 5), signals
    for i in sorted(src):
        yield i, None, "unknown" if i in uncertain_left else "removed", None, {}
    for j in sorted(dst):
        yield None, j, "unknown" if j in uncertain_right else "added", None, {}
