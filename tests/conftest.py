import os
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from apps.api import main
from apps.api.db import issue_key
from migrations.schema_003 import metadata


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    for name in (
        "VR_LLM_URL",
        "VR_LLM_KEY",
        "VR_LLM_MODEL",
        "VR_FIXTURE",
        "VR_MODELS",
        "VR_TOP_K",
        "VR_CHANGE_LLM",
        "VR_CHANGE_ALIGNMENT",
        "VR_CHANGE_AMBIGUITY",
        "VR_CHANGE_ENTAILMENT",
        "VR_CHANGE_CONTRADICTION",
    ):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def api(tmp_path, monkeypatch):
    engine = create_engine(
        os.getenv("TEST_DATABASE_URL", f"sqlite:///{tmp_path}/test.db")
    )
    if engine.dialect.name == "sqlite":
        metadata.create_all(engine)
    monkeypatch.setattr(main, "engine", engine)
    project = str(uuid4())
    key = issue_key(engine, project)
    with TestClient(main.app, headers={"Authorization": "Bearer " + key}) as c:
        yield c, engine, project
    engine.dispose()
