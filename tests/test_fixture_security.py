"""Contract checks for disposable test inputs and network assertions."""
import os
import stat

import pytest

from tests.fixture_security import https_host, mentions_host, write_fixture


@pytest.mark.parametrize("name", ["example.org.other", "example.org@other", "other.example.org", "not-example.org"])
def test_origin_and_message_checks_reject_partial_hosts(name):
    assert not https_host(f"https://{name}/", "example.org")
    assert not mentions_host(f"Fetch https://{name}/", "example.org")


def test_host_match_checks_authority_and_transport():
    assert https_host("https://example.org:443/v1", "example.org")
    assert not https_host("https://other.invalid/example.org", "example.org")
    assert not https_host("https://example.org:9443/", "example.org")
    assert not https_host("http://example.org/", "example.org")
    assert mentions_host("See (https://example.org/docs).", "example.org")


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_fixture_write_replaces_link_with_private_file(tmp_path):
    other = tmp_path / "other"
    other.write_text("unchanged")
    output = tmp_path / "config"
    output.symlink_to(other)
    write_fixture(output, "marker")
    assert output.read_text() == "marker"
    assert stat.S_IMODE(output.stat().st_mode) == 0o600
    assert other.read_text() == "unchanged"
