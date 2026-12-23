"""Tests for fetching the prebuilt index. No network: a fake downloader serves local bytes."""
from __future__ import annotations

import hashlib

import pytest

from rag_kb.release import ASSET, fetch_db


def _fake_download(payload: bytes, *, corrupt_sum: bool = False):
    """Return a download(url, dest) that writes `payload` for the asset and its real (or wrong) sha256
    for the checksum file."""
    digest = hashlib.sha256(payload).hexdigest()
    if corrupt_sum:
        digest = "0" * 64

    def download(url: str, dest):
        if url.endswith(".sha256"):
            dest.write_text(f"{digest}  {ASSET}\n")
        else:
            dest.write_bytes(payload)

    return download


def test_fetch_installs_and_verifies(tmp_path):
    dest = tmp_path / "kb.sqlite"
    msgs: list[str] = []
    fetch_db(dest, base_url="https://example/x", log=msgs.append, download=_fake_download(b"INDEX-BYTES"))
    assert dest.read_bytes() == b"INDEX-BYTES"
    assert any("Installed" in m and "verified" in m for m in msgs)


def test_fetch_refuses_to_clobber_without_force(tmp_path):
    dest = tmp_path / "kb.sqlite"
    dest.write_bytes(b"ORIGINAL")
    fetch_db(dest, base_url="https://example/x", log=lambda _: None, download=_fake_download(b"NEW"))
    assert dest.read_bytes() == b"ORIGINAL"  # untouched
    # With force, it replaces it.
    fetch_db(dest, force=True, base_url="https://example/x", log=lambda _: None, download=_fake_download(b"NEW"))
    assert dest.read_bytes() == b"NEW"


def test_fetch_rejects_a_bad_checksum(tmp_path):
    dest = tmp_path / "kb.sqlite"
    with pytest.raises(RuntimeError, match="checksum mismatch"):
        fetch_db(dest, base_url="https://example/x", log=lambda _: None,
                 download=_fake_download(b"INDEX-BYTES", corrupt_sum=True))
    assert not dest.exists()  # nothing installed on failure
