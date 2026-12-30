"""Simulate the pinned Horizon supervisor's private configuration API."""

import json
from unittest.mock import Mock, call

import pytest

from omk.labs.recovery.recovery_console import ConsoleConfig, ConsoleError
from omk.owner import horizon_console as hc

_ENDPOINT = ConsoleConfig(8131, adapter=hc.ADAPTER)
_TOKEN = "e" * 32
_FIELDS = ["backups.every", "backups.keep"]
_APPLIED = {"running": True, "saved": _FIELDS, "applied": _FIELDS, "restart": []}
_LEGACY = {"config": {"backups": {"every": "24h", "keep": 6}}}


@pytest.mark.parametrize(
    ("every", "keep", "minutes", "changes"),
    [
        ("24h", 6, 360, {"backups.every": "6h", "backups.keep": 13}),
        ("6h", 13, 30, {"backups.every": "30m"}),
        ("30m", 13, 360, {"backups.every": "6h"}),
        ("30m", 6, 30, {"backups.keep": 13}),
        ("6h", 13, 360, {}),
    ],
)
def test_verified_native_schedule(monkeypatch, every, keep, minutes, changes):
    config = {"backups": {"every": every, "keep": keep}, "server": {"port": 25575}}
    replies = [{"config": config}]
    methods = ["GET"]
    if changes:
        methods.extend(["PATCH", "GET"])
        replies.extend(
            [
                {
                    **_APPLIED,
                    "saved": list(changes),
                    "applied": list(reversed(changes)),
                },
                {
                    "config": {
                        "backups": {
                            "every": "30m" if minutes == 30 else "6h",
                            "keep": 13,
                        }
                    }
                },
            ]
        )
    connection = Mock()
    connection.return_value.getresponse.side_effect = [
        Mock(status=200, read=Mock(return_value=json.dumps(reply).encode()))
        for reply in replies
    ]
    monkeypatch.setattr(hc, "HTTPConnection", connection)
    assert hc.set_backup_interval(_ENDPOINT, _TOKEN, minutes) is bool(changes)
    assert connection.call_args_list == [call("127.0.0.1", 8131, timeout=4)] * len(
        methods
    )
    requests = connection.return_value.request.call_args_list
    assert [r.args for r in requests] == [
        (method, "/api/v1/config") for method in methods
    ]
    assert connection.return_value.close.call_count == len(methods)
    for request in requests:
        assert request.kwargs["headers"]["Authorization"] == f"Bearer {_TOKEN}"
        body = request.kwargs["body"]
        if request.args[0] == "PATCH":
            assert json.loads(body) == {"changes": changes}
        else:
            assert body is None


@pytest.mark.parametrize("minutes", [0, 60, 1440, True, 30.0, "30m"])
def test_invalid_interval_never_contacts_supervisor(monkeypatch, minutes):
    request = Mock()
    monkeypatch.setattr(hc, "_request", request)
    with pytest.raises(ConsoleError):
        hc.set_backup_interval(_ENDPOINT, _TOKEN, minutes)
    request.assert_not_called()


@pytest.mark.parametrize(
    "values",
    [
        None,
        [],
        {},
        {"every": "0", "keep": 13},
        {"every": "24h", "keep": 6.0},
        {"every": "30m", "keep": 42},
        {"every": "6h", "keep": 6, "foreign": True},
    ],
)
def test_unmanaged_policy_left_intact(monkeypatch, values):
    request = Mock(return_value={"config": {"backups": values}})
    monkeypatch.setattr(hc, "_request", request)
    with pytest.raises(ConsoleError):
        hc.set_backup_interval(_ENDPOINT, _TOKEN, 30)
    request.assert_called_once_with(_ENDPOINT, _TOKEN, "config")


@pytest.mark.parametrize(
    "response",
    [
        {},
        {"running": False},
        {"running": 1},
        {"restart": _FIELDS},
        {"applied": []},
        {"saved": ["backups.keep", "backups.keep"]},
        {"saved": [*_FIELDS, "server.port"]},
        {"applied": "backups.every"},
    ],
)
def test_no_retry_after_missing_confirmation(monkeypatch, response):
    reply = {**_APPLIED, **response} if response else {}
    request = Mock(side_effect=[_LEGACY, reply])
    monkeypatch.setattr(hc, "_request", request)
    with pytest.raises(ConsoleError):
        hc.set_backup_interval(_ENDPOINT, _TOKEN, 30)
    assert request.call_count == 2


def test_readback_mismatch_is_not_retried(monkeypatch):
    request = Mock(side_effect=[_LEGACY, _APPLIED, _LEGACY])
    monkeypatch.setattr(hc, "_request", request)
    with pytest.raises(ConsoleError):
        hc.set_backup_interval(_ENDPOINT, _TOKEN, 30)
    assert request.call_count == 3
    assert request.call_args == call(_ENDPOINT, _TOKEN, "config")


def test_transport_failure_is_redacted_and_not_retried(monkeypatch):
    connection = Mock()
    connection.return_value.getresponse.side_effect = [
        Mock(status=200, read=Mock(return_value=json.dumps(_LEGACY).encode())),
        TimeoutError(_TOKEN),
    ]
    monkeypatch.setattr(hc, "HTTPConnection", connection)
    with pytest.raises(ConsoleError) as error:
        hc.set_backup_interval(_ENDPOINT, _TOKEN, 30)
    assert _TOKEN not in str(error.value)
    assert connection.call_count == 2


@pytest.mark.parametrize(
    "body",
    [
        {"changes": {"server.port": 25577}},
        {"changes": {"backups.every": "0"}},
        {"changes": {"backups.keep": 1}},
        {"changes": {"backups.keep": 13.0}},
        {"changes": {"backups.keep": 13}, "unknown": True},
        {"changes": {}},
    ],
)
def test_config_writes_restricted_to_backup_policy(monkeypatch, body):
    connection = Mock()
    monkeypatch.setattr(hc, "HTTPConnection", connection)
    with pytest.raises(ConsoleError):
        hc._request(_ENDPOINT, _TOKEN, "config", body)
    connection.return_value.request.assert_not_called()
