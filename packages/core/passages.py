"""Stable paragraph boundaries. Never normalize again after recording offsets."""

import re
from hashlib import sha256
from uuid import uuid4


def split_version(version):
    text = version["normalized_content"]
    # Cap row count for pathological documents containing thousands of blank lines.
    boundaries = (
        [0] + [m.end() for m in re.finditer(r"\n(?:[ \t]*\n)+", text)] + [len(text)]
    )
    ordinal = 0
    for start, end in zip(boundaries, boundaries[1:], strict=False):
        if ordinal == 511:
            end = len(text)
        raw = text[start:end]
        passage = raw.strip()
        if not passage:
            continue
        offset = start + len(raw) - len(raw.lstrip())
        yield {
            "id": str(uuid4()),
            "project_id": version["project_id"],
            "source_id": version["source_id"],
            "version_id": version["id"],
            "ordinal": ordinal,
            "start_offset": offset,
            "end_offset": offset + len(passage),
            "text": passage,
            "fingerprint": sha256(passage.encode()).hexdigest(),
        }
        ordinal += 1
        if ordinal == 512:
            break
