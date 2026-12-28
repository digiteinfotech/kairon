import os
from unittest.mock import patch

import mongomock
import pytest

os.environ["system_file"] = "./tests/testing_data/system.yaml"

from kairon.shared.utils import Utility  # noqa: E402

Utility.load_environment()

with patch("pymongo.collection.Collection.create_index"):
    from kairon.events.server import app  # noqa: E402

from starlette.testclient import TestClient  # noqa: E402

from kairon.events.job_owner import job_owned_by, record_job_owner  # noqa: E402
from kairon.exceptions import AppException  # noqa: E402
from kairon.shared.actions.utils import ActionUtility  # noqa: E402
from kairon.shared.pyscript.script_auth import (  # noqa: E402
    EVENT_AUTH_HEADER,
    event_auth_headers,
    event_auth_token,
    event_auth_token_ok,
    script_helper_token,
    script_helper_token_ok,
)
from kairon.shared.pyscript.shared_pyscript_utils import PyscriptSharedUtility  # noqa: E402


def test_event_auth_token_vector():
    token = event_auth_token("test-secret")
    assert token == "1eb55d2e608cb6159b9b95236c1e8dcd588e32464008297696e382f613c83d7f"
    assert token != script_helper_token("test-secret")
    assert event_auth_token("") == ""
    public = "b9d01861392757c66daaf1f214268e2739a5baac935071d06e2ea71a66dc5bcd"
    assert event_auth_token(public) == ""
    assert script_helper_token(public) == ""
    assert event_auth_token("  " + public + "\n") == ""
    assert not event_auth_token_ok(public, token)
    assert not script_helper_token_ok(public, script_helper_token("test-secret"))
    assert event_auth_headers() == {}


def test_event_routes_reject_missing_and_script_helper_tokens(monkeypatch):
    client = TestClient(app)
    secret = "test-secret"
    monkeypatch.setitem(Utility.environment["security"], "secret_key", secret)
    denied = client.delete("/api/events/abc123")
    assert denied.json()["success"] is False
    assert "Event authentication failed" in denied.json()["message"]

    helper = client.delete(
        "/api/events/abc123",
        headers={EVENT_AUTH_HEADER: script_helper_token(secret)},
    )
    assert helper.json()["success"] is False

    open_health = client.get("/healthcheck")
    assert open_health.json()["message"] == "health check ok"

    with patch("kairon.events.server.KScheduler") as scheduler:
        scheduler.return_value.delete_job.return_value = None
        signed = client.delete(
            "/api/events/abc123",
            headers={EVENT_AUTH_HEADER: event_auth_token(secret)},
        )
    assert signed.json()["success"] is True
    scheduler.return_value.delete_job.assert_called_once_with("abc123")


def test_delete_schedule_job_requires_owner(monkeypatch):
    database = mongomock.MongoClient()["events"]
    record_job_owner(database, "job-a", "bot-a")
    assert job_owned_by(database, "job-a", "bot-a")
    assert not job_owned_by(database, "job-a", "bot-b")

    monkeypatch.setattr(
        "kairon.shared.pyscript.shared_pyscript_utils.MongoClient",
        lambda url: type("C", (), {"get_database": lambda self, name: database})(),
    )
    called = {}

    def _request(url, method, headers=None):
        called["url"] = url
        called["headers"] = headers
        return {"success": True}

    monkeypatch.setattr(ActionUtility, "execute_http_request", _request)
    monkeypatch.setattr(
        Utility,
        "environment",
        {
            "database": {"url": "mongodb://dummy"},
            "events": {"server_url": "http://events", "queue": {"name": "events"}},
            "security": {"secret_key": "test-secret"},
        },
    )

    with pytest.raises(AppException, match="Scheduled event not found"):
        PyscriptSharedUtility.delete_schedule_job("job-a", "bot-b")
    assert called == {}

    with pytest.raises(AppException, match="Event id is not allowed"):
        PyscriptSharedUtility.delete_schedule_job("../mail/stop/bot-a", "bot-a")
    assert called == {}

    PyscriptSharedUtility.delete_schedule_job("job-a", "bot-a")
    assert called["url"] == "http://events/api/events/job-a"
    assert called["headers"][EVENT_AUTH_HEADER] == event_auth_token("test-secret")
