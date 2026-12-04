import hashlib

import pytest

from phistory import grok_unified, packages
from phistory.models import VersionInfo
from phistory.registry import get_agent


def test_unified_install_verifies_before_replacing(tmp_path):
    artifact = tmp_path / "published"
    artifact.write_bytes(b"official binary")
    info = VersionInfo("2.0.9", tarball_url=artifact.as_uri(), sha256=hashlib.sha256(artifact.read_bytes()).hexdigest())
    dest = tmp_path / "install"
    binary = grok_unified.install(info, dest) / "grok"
    assert binary.read_bytes() == artifact.read_bytes()
    binary.write_bytes(b"stale cache")
    artifact.write_bytes(b"corrupt download")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        grok_unified.install(info, dest)
    assert binary.read_bytes() == b"stale cache"


def test_grok_release_channels(monkeypatch):
    agent = get_agent("grok")
    monkeypatch.setattr(grok_unified, "latest", lambda: VersionInfo("2.0.9"))
    monkeypatch.setattr(grok_unified, "release", VersionInfo)
    monkeypatch.setattr(
        packages, "_npm_versions", lambda *_args, **_kwargs: [VersionInfo("0.1.1"), VersionInfo("1.0.1")]
    )
    assert packages.latest_version(agent).version == "2.0.9"
    assert [v.version for v in packages.versions_between(agent, "0.1.1", "1.0.1")] == ["0.1.1", "1.0.1"]
    assert packages.versions_between(agent, "2.0.5", "2.0.5") == [VersionInfo("2.0.5")]
