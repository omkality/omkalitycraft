import pytest

from scripts import configure_cte2


@pytest.mark.parametrize("enabled", [b"true", b"false"])
def test_connectivity_replaces_stale_proxy_only(enabled):
    original = (
        b'{\n  "malformedtraffic": {\n'
        b"    // Keep the pack's settings and comments.\n"
        b'    "enabled": ' + enabled + b",\n"
        b'    "proxywhitelist": ["172.19.0.1"]\n  },\n'
        b'  "logintimeout": {"logintimeout": 120}\n}\n'
    )
    updated = configure_cte2.connectivity_settings(original, "172.20.0.1")

    assert updated == original.replace(b"172.19.0.1", b"172.20.0.1")
    assert configure_cte2.connectivity_settings(updated, "172.20.0.1") == updated


def test_proxy_ip_uses_bridge_gateway_before_container_starts(monkeypatch):
    container = {
        "HostConfig": {
            "PortBindings": {
                "25565/tcp": [{"HostIp": "127.0.0.1", "HostPort": "25670"}],
            },
        },
        "NetworkSettings": {
            "Networks": {"new-pack": {"NetworkID": "", "IPAddress": "", "Gateway": ""}},
        },
    }

    def inspect(kind, name):
        assert (kind, name) == ("network", "new-pack")
        return {
            "Driver": "bridge",
            "Id": "network-id",
            "IPAM": {
                "Config": [{"Gateway": "172.20.0.1"}, {"Gateway": "fd00::1"}],
            },
        }

    monkeypatch.setattr(configure_cte2, "_inspect", inspect)

    assert configure_cte2._proxy_ip(container, "25670") == "172.20.0.1"

    container["HostConfig"]["PortBindings"]["25565/tcp"][0]["HostIp"] = "0.0.0.0"
    with pytest.raises(ValueError, match="loopback"):
        configure_cte2._proxy_ip(container, "25670")
