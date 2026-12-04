"""Official Grok unified stable feed and verified native binaries."""

import hashlib
import os
import platform
import re
import shutil
import tempfile
import urllib.request
from email.utils import parsedate_to_datetime
from pathlib import Path

from phistory.models import VersionInfo

FEED = "https://storage.googleapis.com/grok-build-public-artifacts/cli/unified"


def is_legacy(version: str) -> bool:
    return version.startswith(("0.", "1."))


def latest() -> VersionInfo:
    with urllib.request.urlopen(f"{FEED}/latest", timeout=30) as response:
        version = response.read(128).decode().strip()
    return release(version)


def release(version: str) -> VersionInfo:
    if not re.fullmatch(r"(?:[2-9]|[1-9]\d+)\.\d+\.\d+", version):
        raise ValueError(f"invalid unified Grok stable version: {version!r}")
    system = {"Linux": "linux", "Darwin": "macos"}[platform.system()]
    arch = {"x86_64": "x86_64", "aarch64": "aarch64", "arm64": "aarch64"}[platform.machine()]
    url = f"{FEED}/agent-host-{version}-{system}-{arch}"
    with urllib.request.urlopen(f"{url}.sha256", timeout=30) as response:
        digest = response.read(512).decode().split()[0]
        modified = response.headers.get("Last-Modified")
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError(f"invalid SHA-256 for {url}")
    published = parsedate_to_datetime(modified).isoformat() if modified else None
    return VersionInfo(version, published, url, digest)


def install(info: VersionInfo, install_dir: Path) -> Path:
    if not info.sha256 or not info.tarball_url:
        raise ValueError("unified release is missing its artifact URL or checksum")
    bin_dir = install_dir / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    binary = bin_dir / "grok"
    if binary.is_file():
        with binary.open("rb") as cached:
            if hashlib.file_digest(cached, "sha256").hexdigest() == info.sha256:
                return bin_dir
    with tempfile.TemporaryDirectory(dir=bin_dir) as staging:
        staged = Path(staging) / "grok"
        with urllib.request.urlopen(info.tarball_url, timeout=300) as response, staged.open("wb") as output:
            shutil.copyfileobj(response, output)
        with staged.open("rb") as downloaded:
            if hashlib.file_digest(downloaded, "sha256").hexdigest() != info.sha256:
                raise ValueError(f"Grok {info.version} binary SHA-256 mismatch")
        staged.chmod(0o755)
        os.replace(staged, binary)
    return bin_dir
