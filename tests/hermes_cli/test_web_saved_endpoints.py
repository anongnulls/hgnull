"""Profile-scoped dashboard probes. All DNS answers and transports are fixtures."""

import asyncio
import ipaddress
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
    with pytest.raises(outbound.UnsavedLocalEndpoint):
        backend._connect_ips("nas.invalid", 8000)
    saved["dashboard"] = {"private_model_endpoints": ["http://NAS.INVALID:8000/v1/"]}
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
    cfg = {"providers": {"fixture": {"base_url": base}}}
    (home / "config.yaml").write_text(json.dumps(cfg), encoding="utf-8")
    cfg["dashboard"] = {"private_model_endpoints": [base]}
    (work / "config.yaml").write_text(json.dumps(cfg), encoding="utf-8")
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
    base = "https://nas.invalid:8000/v1"
    monkeypatch.setattr("hermes_cli.config.read_raw_config", lambda: {"model": {"base_url": base}})
    addresses = iter(("8.8.8.8", address))
    monkeypatch.setattr(outbound.socket, "getaddrinfo", lambda *a, **k: [(None, (next(addresses), 8000))])
    dispatched = []

    def transport(saved):
        backend = outbound._DashboardBackend(saved)

        def answer(request):
            backend._connect_ips(request.url.host, request.url.port)
            dispatched.append((request.method, "authorization" in request.headers))
            return httpx.Response(200, json={"data": [{"id": "test-model"}]})

        return httpx.MockTransport(answer)

    monkeypatch.setattr(config_env, "dashboard_transport", transport)
    body = CustomEndpointUpdate(name="fixture", model="test-model", base_url=base, api_key="fixture")
    result = await config_env.validate_custom_endpoint(body)
    assert dispatched == [("GET", True)]
    assert not result["ok"] and message in result["message"]


@pytest.mark.parametrize("host", ["models.invalid", "nas.local", "internal", "10.1.test.invalid"])
def test_name_requires_exact_private_opt_in_and_save_even_for_one_private_answer(monkeypatch, host):
    base = f"https://{host}/models/v1"
    cfg = {"providers": {"fixture": {"base_url": base}}}
    monkeypatch.setattr("hermes_cli.config.read_raw_config", lambda: cfg)
    answers = ["8.8.8.8"]
    monkeypatch.setattr(outbound.socket, "getaddrinfo", lambda *a, **k: [(None, (ip, 443)) for ip in answers])
    backend = outbound._DashboardBackend(base)
    assert backend._connect_ips(host, 443) == answers
    answers.append("127.0.0.1")
    for invalid in (None, True, base, ["*"], [base.upper()], [base + "/extra"], [base + "?extra"],
                    [base.replace("https:", "http:")], [base.replace(host, host + ":8080")]):
        cfg["dashboard"] = {"private_model_endpoints": invalid}
        with pytest.raises(outbound.UnsavedLocalEndpoint):
            backend._connect_ips(host, 443)
    cfg["dashboard"]["private_model_endpoints"] = [base]
    assert backend._connect_ips(host, 443) == answers
    cfg.pop("providers")
    with pytest.raises(outbound.UnsavedLocalEndpoint):
        backend._connect_ips(host, 443)


@pytest.mark.asyncio
async def test_saved_public_name_cannot_send_discovery_to_private_address(monkeypatch):
    from hermes_cli.web_models import CustomEndpointUpdate

    base = "https://models.invalid:8000/v1"
    monkeypatch.setenv("HGNULL_ALLOWED_EGRESS_HOSTS", "models.invalid")
    monkeypatch.setattr("hermes_cli.config.read_raw_config", lambda: {"model": {"base_url": base}})
    monkeypatch.setattr(outbound.socket, "getaddrinfo", lambda *a, **k: [(None, ("fd00::1", 8000))])

    def transport(saved):
        backend = outbound._DashboardBackend(saved)

        def answer(request):
            backend._connect_ips(request.url.host, request.url.port)
            pytest.fail("private destination reached")

        return httpx.MockTransport(answer)

    monkeypatch.setattr(config_env, "dashboard_transport", transport)
    body = CustomEndpointUpdate(name="fixture", model="test-model", base_url=base, api_key="fixture")
    result = await config_env.validate_custom_endpoint(body)
    assert not result["ok"] and not result["reachable"]
    assert "dashboard.private_model_endpoints" in result["message"]


def test_saved_localhost_only_implies_loopback(monkeypatch):
    base = "http://localhost:8000/v1"
    monkeypatch.setattr("hermes_cli.config.read_raw_config", lambda: {"model": {"base_url": base}})
    answers = ["127.0.0.1", "::1"]
    monkeypatch.setattr(outbound.socket, "getaddrinfo", lambda *a, **k: [(None, (ip, 8000)) for ip in answers])
    backend = outbound._DashboardBackend(base)
    assert backend._connect_ips("localhost", 8000) == answers
    answers.append("192.168.1.5")
    with pytest.raises(outbound.UnsavedLocalEndpoint):
        backend._connect_ips("localhost", 8000)


@pytest.mark.parametrize(("literal", "answer"), [
    ("::1", "::1"),
    ("0:0:0:0:0:0:0:1", "::1"),
    ("FD00:0:0:0:0:0:0:1", "fd00::1"),
    ("::ffff:127.0.0.1", "::ffff:7f00:1"),
])
def test_saved_ipv6_literal_uses_address_identity_for_private_access(monkeypatch, literal, answer):
    base = f"http://[{literal}]:8000/v1"
    cfg = {"model": {"base_url": base}}
    monkeypatch.setattr("hermes_cli.config.read_raw_config", lambda: cfg)
    answers = [answer]
    monkeypatch.setattr(outbound.socket, "getaddrinfo", lambda *a, **k: [(None, (ip, 8000)) for ip in answers])
    backend = outbound._DashboardBackend(base)
    host = outbound.dashboard_url(base).raw_host.decode("ascii")
    assert backend._connect_ips(host, 8000) == [str(ipaddress.ip_address(answer))]
    answers.append("fd00::2")
    with pytest.raises(outbound.UnsavedLocalEndpoint):
        backend._connect_ips(host, 8000)
    answers.pop()
    cfg.clear()
    with pytest.raises(outbound.UnsavedLocalEndpoint):
        backend._connect_ips(host, 8000)


@pytest.mark.asyncio
@pytest.mark.parametrize(("path", "alternate"), [("/team/v1", "/team"), ("/team", "/team/v1")])
@pytest.mark.parametrize("policy", ["base", "saved", "grant", "both", "public", "rebound", "revoked"])
async def test_probes_check_the_actual_base_for_each_credentialed_request(monkeypatch, path, alternate, policy):
    from hermes_cli.web_models import CustomEndpointUpdate

    origin = "https://models.invalid:8000"
    base = origin + path
    other = origin + alternate
    grants = [base]
    rows = [{"base_url": base}]
    if policy in ("saved", "both", "revoked"):
        rows.append({"base_url": other})
    if policy in ("grant", "both", "revoked"):
        grants.append(other)
    cfg = {"custom_providers": rows, "dashboard": {"private_model_endpoints": grants}}
    if policy == "public":
        cfg.clear()
    monkeypatch.setenv("HGNULL_ALLOWED_EGRESS_HOSTS", "models.invalid")
    monkeypatch.setattr("hermes_cli.config.read_raw_config", lambda: cfg)
    dispatched = []

    def resolve(*args, **kwargs):
        public = policy == "public" or (policy == "rebound" and len(dispatched) < 2)
        return [(None, ("8.8.8.8" if public else "192.168.1.5", 8000))]

    def transport(saved):
        backend = outbound._DashboardBackend(saved)

        def answer(request):
            backend._connect_ips(request.url.host, request.url.port)
            dispatched.append((request.method, request.url.path, "authorization" in request.headers))
            if request.url.path == path + "/models":
                return httpx.Response(404)
            if policy == "revoked" and request.method == "GET":
                grants.remove(other)
            return httpx.Response(200, json={"data": [{"id": "test-model"}]})

        return httpx.MockTransport(answer)

    monkeypatch.setattr(outbound.socket, "getaddrinfo", resolve)
    monkeypatch.setattr(config_env, "dashboard_transport", transport)
    body = CustomEndpointUpdate(name="fixture", model="test-model", base_url=base, api_key="fixture")
    result = await config_env.validate_custom_endpoint(body)
    expected = [("GET", path + "/models", True)]
    if policy in ("public", "both", "rebound", "revoked"):
        expected.append(("GET", alternate + "/models", True))
    if policy in ("public", "both"):
        expected.append(("POST", alternate + "/chat/completions", True))
        assert result["ok"] and result["resolved_base_url"] == other
    else:
        assert not result["ok"]
    assert dispatched == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [401, 403, 404])
async def test_env_probe_preserves_authority_and_key_rejection_on_unapproved_fallback(monkeypatch, status):
    from hermes_cli.web_models import EnvVarUpdate

    # A host named "v1" is not a version suffix in the base path.
    base = "https://v1"
    approved = [base]
    cfg = {"providers": {"fixture": {"base_url": base}}, "dashboard": {"private_model_endpoints": approved}}
    monkeypatch.setenv("HGNULL_ALLOWED_EGRESS_HOSTS", "v1")
    monkeypatch.setattr("hermes_cli.config.read_raw_config", lambda: cfg)
    monkeypatch.setattr(config_env, "_require_token", lambda request: None)
    monkeypatch.setattr(outbound.socket, "getaddrinfo", lambda *a, **k: [(None, ("192.168.1.5", 443))])
    dispatched = []

    def transport(saved):
        backend = outbound._DashboardBackend(saved)

        def answer(request):
            backend._connect_ips(request.url.host, 443)
            dispatched.append(str(request.url))
            if request.url.path == "/models":
                return httpx.Response(status)
            return httpx.Response(200, json={"data": [{"id": "test-model"}]})

        return httpx.MockTransport(answer)

    monkeypatch.setattr(config_env, "dashboard_transport", transport)
    body = EnvVarUpdate(key="OPENAI_BASE_URL", value=base, api_key="fixture")
    result = await config_env.validate_provider_credential(body, request=None)
    assert dispatched == [base + "/models"] and not result["ok"]
    if status != 404:
        assert result["reachable"] and str(status) in result["message"]
        return
    assert "fallback" in result["message"]
    cfg["providers"]["alternate"] = {"base_url": base + "/v1"}
    approved.append(base + "/v1")
    result = await config_env.validate_provider_credential(body, request=None)
    assert result["ok"] and result["resolved_base_url"] == base + "/v1"
    assert dispatched[-2:] == [base + "/models", base + "/v1/models"]
