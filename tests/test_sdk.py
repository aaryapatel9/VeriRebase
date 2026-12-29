import json

import httpx
import pytest
from verirebase import APIError, RecallClient


@pytest.mark.parametrize("failure", [429, 503, "timeout"])
def test_retry(monkeypatch, failure):
    sent = []

    def handler(request):
        assert request.headers["Authorization"] == "Bearer test"
        sent.append((request.headers["Idempotency-Key"], request.content))
        if len(sent) == 1:
            if failure == "timeout":
                raise httpx.ReadTimeout("timeout")
            return httpx.Response(failure)
        return httpx.Response(
            202, json={"answer_id": "a", "job_id": "j", "status": "queued"}
        )

    monkeypatch.setenv("VERIREBASE_API_KEY", "test")
    with RecallClient(transport=httpx.MockTransport(handler)) as client:
        result = client.track_answer(
            external_answer_id="1", question="?", answer="Yes.", sources=[]
        )
        assert result.job_id == "j"
    assert len(sent) == 2 and sent[0] == sent[1]
    assert json.loads(sent[0][1])["delivered_at"]


@pytest.mark.parametrize("status,count", [(401, 1), (409, 1), (422, 1), (503, 3)])
def test_failure(status, count):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(
            status, json={"error": {"code": "DENIED", "message": "sensitive"}}
        )

    with (
        RecallClient(
            api_key="private", transport=httpx.MockTransport(handler)
        ) as client,
        pytest.raises(APIError) as exc,
    ):
        client.answer("abc")
    assert exc.value.status == status and "sensitive" not in str(exc.value)
    assert len(calls) == count
