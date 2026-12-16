"""Profile-scoped dashboard probes. All DNS answers and transports are fixtures."""

import asyncio
import json

import httpx
import pytest
from fastapi import FastAPI

from hermes_cli import web_outbound as outbound
from hermes_cli.web_routers import config_env
from utils.url_safety import SSRFConnectionBlocked


@pytest.mark.parametrize(("saved", "submitted"), [
    ("http://LOCALHOST:11434/v1/", "http://localhost:11434/v1"),
    ("https://nas.invalid:443/Team/A", "https://NAS.INVALID/Team/A/"),
    ("http://NAS.INVALID:80/v1", "http://nas.invalid/v1"),
])
def test_saved_endpoint_normalizes_both_authorities_but_preserves_full_path(monkeypatch, saved, submitted):
    monkeypatch.setattr("hermes_cli.config.read_raw_config", lambda: {
        "model": {"base_url": "http://[invalid"},
        "providers": {"local": {"base_url": saved}},
    })
    assert outbound._saved_endpoint(submitted)
    assert not outbound._saved_endpoint(submitted.rstrip("/") + "/other")
    assert not outbound._saved_endpoint(submitted.replace("/v1", "/V1").replace("/Team", "/team"))
    assert not outbound._saved_endpoint(submitted + "?q=1")


def test_saved_dns_probe_requires_full_match_and_checks_all_answers(monkeypatch):
    answers = ["192.168.1.5", "fd00::1"]
    monkeypatch.setattr(outbound.socket, "getaddrinfo", lambda *a, **k: [(None, (ip, 8000)) for ip in answers])
    base = "http://nas.invalid:8000/v1"
    saved = {"custom_providers": [{"base_url": base}]}
    monkeypatch.setattr("hermes_cli.config.read_raw_config", lambda: saved)
    backend = outbound._DashboardBackend(base)
    assert backend._connect_ips("nas.invalid", 8000) == answers
    for other in (base + "/extra", base.replace("http:", "https:")):
        with pytest.raises(outbound.UnsavedLocalEndpoint):
            outbound._DashboardBackend(other)._connect_ips("nas.invalid", 8000)
    with pytest.raises(SSRFConnectionBlocked):
        outbound._DashboardBackend(None)._connect_ips("nas.invalid", 8000)
    for blocked in ("169.254.1.2", "100.100.100.200", "fd00:ec2::254", "fe80::1",
                    "::ffff:169.254.169.254", "224.1.2.3", "::"):
        answers[:] = ["192.168.1.5"] * 9 + [blocked]
        with pytest.raises(SSRFConnectionBlocked) as exc:
            backend._connect_ips("nas.invalid", 8000)
        assert not isinstance(exc.value, outbound.UnsavedLocalEndpoint)


@pytest.mark.asyncio
async def test_validation_scopes_discovery_and_transport_to_selected_profile(tmp_path, monkeypatch):
    from hermes_constants import get_hermes_home

    home, work = tmp_path / "home", tmp_path / "home/profiles/work"
    work.mkdir(parents=True)
    base = "http://nas.invalid:8000/v1"
    (home / "config.yaml").write_text("{}", encoding="utf-8")
    (work / "config.yaml").write_text(json.dumps({"providers": {"fixture": {"base_url": base}}}), encoding="utf-8")
    monkeypatch.setenv("HGNULL_HOME", str(home))
    monkeypatch.setenv("HGNULL_ALLOWED_EGRESS_HOSTS", "nas.invalid")
    monkeypatch.setattr("hermes_cli.profiles._get_profiles_root", lambda: work.parent)
    monkeypatch.setattr("hermes_cli.env_loader.hydrate_profile_secret_sources", lambda *_: None)
    monkeypatch.setattr("tui_gateway.launch_profile_policy.activate_multi_profile_hosting", lambda: None)
    monkeypatch.setattr(config_env, "_require_token", lambda request: None)
    monkeypatch.setattr(outbound.socket, "getaddrinfo", lambda *a, **k: [(None, ("192.168.1.5", 8000))])
    seen = []

    def transport(saved):
        backend = outbound._DashboardBackend(saved)

        async def answer(request):
            await asyncio.to_thread(backend._connect_ips, request.url.host, request.url.port)
            seen.append((get_hermes_home(), request.method))
            return httpx.Response(200, json={"data": [{"id": "test-model"}]})

        return httpx.MockTransport(answer)

    monkeypatch.setattr(config_env, "dashboard_transport", transport)
    app = FastAPI()
    app.include_router(config_env.router)
    custom = "/api/providers/custom-endpoints/validate"
    body = {"name": "fixture", "model": "test-model", "base_url": base}
    env = {"key": "OPENAI_BASE_URL", "value": base}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
        for route, payload, query in ((custom, body, "?profile=work"),
                                      ("/api/providers/validate", env, "?profile=work"),
                                      ("/api/providers/validate", dict(env, profile="work"), "?profile=current")):
            response = await client.post(route + query, json=payload)
            assert response.status_code == 200 and response.json()["ok"]
            assert get_hermes_home() == home
            response = await client.post(route, json=env if payload is not body else body)
            assert "save" in response.json()["message"]
        assert (await client.post(custom + "?profile=unknown", json=body)).status_code == 404
    assert seen == [(work, "GET"), (work, "POST"), (work, "GET"), (work, "GET")]


@pytest.mark.asyncio
@pytest.mark.parametrize(("address", "message"), [
    ("192.168.1.5", "save"), ("169.254.1.2", "not permitted"), ("100.100.100.200", "not permitted"),
])
async def test_transport_rechecks_private_permission_when_dns_changes(monkeypatch, address, message):
    from hermes_cli.web_models import CustomEndpointUpdate

    monkeypatch.setenv("HGNULL_ALLOWED_EGRESS_HOSTS", "nas.invalid")
    monkeypatch.setattr("hermes_cli.config.read_raw_config", dict)
    addresses = iter(("8.8.8.8", address))
    monkeypatch.setattr(outbound.socket, "getaddrinfo", lambda *a, **k: [(None, (next(addresses), 8000))])
    dispatched = []

    def transport(saved):
        backend = outbound._DashboardBackend(saved)

        def answer(request):
            backend._connect_ips(request.url.host, request.url.port)
            dispatched.append(request.method)
            return httpx.Response(200, json={"data": [{"id": "test-model"}]})

        return httpx.MockTransport(answer)

    monkeypatch.setattr(config_env, "dashboard_transport", transport)
    body = CustomEndpointUpdate(name="fixture", model="test-model", base_url="http://nas.invalid:8000/v1")
    result = await config_env.validate_custom_endpoint(body)
    assert dispatched == ["GET"]
    assert not result["ok"] and message in result["message"]
