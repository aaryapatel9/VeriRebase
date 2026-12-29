import json
from pathlib import Path

import pytest

from packages.core.diff import compare

cases = json.loads(Path("benchmarks/seed.json").read_text(encoding="utf8"))


@pytest.mark.parametrize("old,new,expected", cases)
def test_diff(old, new, expected):
    assert compare(old, new)["kind"] == expected
