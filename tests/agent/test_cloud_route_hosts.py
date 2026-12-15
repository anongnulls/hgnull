"""Regression checks for agent routing."""

import pytest


@pytest.mark.parametrize("path", [
    "https://example.test/azure.com",
    "https://notazure.com/",
    "https://azure.com.example.test/",
    "https://azure.com@example.test/",
])
def test_azure_options_require_an_azure_host(path):
    from agent.anthropic_endpoints import _base_url_needs_context_1m_beta, _requires_bearer_auth

    for check in (_base_url_needs_context_1m_beta, _requires_bearer_auth):
        assert not check(path)
        assert check("https://service.azure.com/anthropic")


def test_google_routing_uses_parsed_host_and_path():
    from agent.anthropic_endpoints import _is_vertex_ai_endpoint
    from agent.gemini_urls import (
        is_gemini_openai_compat_base_url,
        is_native_gemini_base_url,
        is_vertex_express_base_url,
    )

    for host in ("generativelanguage.googleapis.com", "aiplatform.googleapis.com"):
        for bad in (f"https://example.test/{host}", f"https://{host}.example.test"):
            assert not is_native_gemini_base_url(bad)
            assert not is_gemini_openai_compat_base_url(bad + "/openai")
            assert not is_vertex_express_base_url(bad)
    assert is_gemini_openai_compat_base_url("https://generativelanguage.googleapis.com/openai?x=1")
    assert is_vertex_express_base_url("https://us-central1-aiplatform.googleapis.com/v1")
    assert not _is_vertex_ai_endpoint("https://sub.foo-aiplatform.googleapis.com")
    assert _is_vertex_ai_endpoint("https://us-central1-aiplatform.googleapis.com")
