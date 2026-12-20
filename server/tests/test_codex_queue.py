"""Exercise the local Codex queue contract without a real conversation."""

import json
from uuid import uuid4

import pytest

from starlens import codex_queue as queue

SINCE = "2026-01-01T00:00:00.000000Z"
THREAD = str(uuid4())


class Daemon:
    def __init__(self, socket):
        self.socket = socket
        self.calls = []
        self.status = "idle"
        self.expired = False
        self.rejected = set()
        self.timeout = None
        self.queued = str(uuid4())
        self.mismatch = False

    def connect(self, **options):
        assert options["path"] == str(self.socket)
        return self

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def send(self, message):
        self.calls.append(json.loads(message))
        self.notify = True

    def recv(self, timeout):
        assert 0 < timeout <= 2
        if self.notify:
            self.notify = False
            return '{"method":"thread/queue/changed"}'
        call = self.calls[-1]
        method = call["method"]
        if method == self.timeout:
            raise TimeoutError
        if method in self.rejected:
            return json.dumps({"id": call["id"], "error": {"code": -32600}})
        if method == "initialize":
            result = {}
        else:
            args = call["params"]
            assert args["threadId"] == THREAD
            if method == "thread/read":
                assert args["includeTurns"] is False
                result = {"thread": {"id": THREAD, "status": {"type": self.status}}}
            elif method == "thread/queue/add":
                result = {"queuedSubmission": {
                    "id": self.queued,
                    "clientUserMessageId": "other" if self.mismatch else args["clientUserMessageId"],
                }}
            elif method == "thread/resume":
                assert args["excludeTurns"] is True
                result = {}
            else:
                assert method == "thread/queue/delete"
                assert args["queuedSubmissionId"] == self.queued
                result = {"deleted": self.expired}
        return json.dumps({"id": call["id"], "result": result})

    def count(self, method):
        return sum(c["method"] == method for c in self.calls)


@pytest.fixture
def daemon(monkeypatch, tmp_path):
    d = Daemon(tmp_path / "mock.sock")
    monkeypatch.setattr(queue, "unix_connect", d.connect)
    monkeypatch.setattr(queue.time, "time", lambda: 100)
    monkeypatch.setattr(queue.time, "sleep", lambda delay: setattr(d, "delay", delay))
    return d


@pytest.mark.parametrize("status", ["idle", "active", "notLoaded"])
def test_arrival_once_even_if_desktop_owns_thread(daemon, status):
    daemon.status = status
    daemon.rejected.add("thread/resume")
    assert queue.dispatch(daemon.socket, THREAD, SINCE, 700)
    assert daemon.count("thread/queue/add") == 1
    assert daemon.count("thread/resume") == (status == "notLoaded")
    assert daemon.count("thread/queue/delete") == 1
    assert 14 <= daemon.delay <= 15
    add = next(c for c in daemon.calls if c["method"] == "thread/queue/add")
    text = add["params"]["input"][0]["text"]
    assert SINCE in text and "automatic notice" in text and "unread_only=true" in text


def test_withdraw_pending_at_expiry(daemon):
    daemon.expired = True
    assert not queue.dispatch(daemon.socket, THREAD, SINCE, 103)
    assert daemon.delay == 3
    assert daemon.count("thread/queue/delete") == 1


def test_no_submission_to_invalid_or_unavailable_target(daemon):
    assert not queue.dispatch(daemon.socket, "not a UUID", SINCE, 110)
    assert not queue.dispatch(daemon.socket, THREAD, SINCE + " fake text", 110)
    assert not queue.dispatch(daemon.socket, THREAD, SINCE, 100)
    assert not daemon.calls
    daemon.status = "systemError"
    assert not queue.dispatch(daemon.socket, THREAD, SINCE, 110)
    assert daemon.count("thread/queue/add") == 0


def test_rejected_submission_is_definite_failure(daemon):
    daemon.rejected.add("thread/queue/add")
    assert not queue.dispatch(daemon.socket, THREAD, SINCE, 110)
    assert daemon.count("thread/queue/add") == 1
    assert daemon.count("thread/queue/delete") == 0


@pytest.mark.parametrize("response", ["mismatch", "lost"])
def test_ambiguous_submission_never_retries_or_deletes_another_message(daemon, response):
    daemon.mismatch = response == "mismatch"
    if response == "lost":
        daemon.timeout = "thread/queue/add"
    assert queue.dispatch(daemon.socket, THREAD, SINCE, 110)
    assert daemon.count("thread/queue/add") == 1
    assert daemon.count("thread/queue/delete") == 0
