import hmac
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
)
from kairon.shared.pyscript.shared_pyscript_utils import PyscriptSharedUtility  # noqa: E402


def test_event_auth_token_vector(monkeypatch):
    token = event_auth_token("test-secret")
    assert token == "1eb55d2e608cb6159b9b95236c1e8dcd588e32464008297696e382f613c83d7f"
    assert event_auth_token("") == ""
    assert event_auth_token("  \n") == ""
    assert event_auth_token_ok("test-secret", token)
    assert not event_auth_token_ok("other-secret", token)
    monkeypatch.setitem(Utility.environment["security"], "secret_key", "")
    assert event_auth_headers() == {}
    monkeypatch.setitem(Utility.environment["security"], "secret_key", "test-secret")
    assert event_auth_headers() == {EVENT_AUTH_HEADER: token}


def test_event_routes_reject_missing_and_wrong_tokens(monkeypatch):
    client = TestClient(app)
    secret = "test-secret"
    monkeypatch.setitem(Utility.environment["security"], "secret_key", secret)
    denied = client.delete("/api/events/abc123")
    assert denied.json()["success"] is False
    assert "Event authentication failed" in denied.json()["message"]

    helper = client.delete(
        "/api/events/abc123",
        headers={EVENT_AUTH_HEADER: event_auth_token("another-secret")},
    )
    assert helper.json()["success"] is False
    assert "Event authentication failed" in helper.json()["message"]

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
        lambda url: type("C", (), {"get_database": lambda self, name: database,
                                   "close": lambda self: None})(),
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
            "events": {"server_url": "http://events", "queue": {"name": "events"},
                       "scheduler": {"collection": "jobs"}},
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


def test_event_auth_token_ok_rejects_non_ascii_without_raising():
    from kairon.shared.pyscript.script_auth import event_auth_token_ok
    assert event_auth_token_ok("secret", "é") is False


def test_event_auth_rejects_the_published_default_key():
    default = "change-me-dummy-secret-key-not-for-production"
    assert event_auth_token(default) == ""
    assert not event_auth_token_ok(default, hmac.new(default.encode(), b"kairon-events-v1", "sha256").hexdigest())
