#!/usr/bin/env python3
"""Self-test for ppf3.py: round trip, layer ordering, and chunk splitting.

Run: python scripts/nxc_en/test_ppf3.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ppf3  # noqa: E402


def _apply(base: bytes, writes: list[tuple[int, bytes]]) -> bytes:
    """Reference semantics: apply writes in order onto `base`."""
    buf = bytearray(base)
    for off, payload in writes:
        buf[off : off + len(payload)] = payload
    return bytes(buf)


def _roundtrip(writes: list[tuple[int, bytes]], size: int = 4096) -> tuple[bytes, bytes]:
    base = bytes((i * 7) & 0xFF for i in range(size))
    with tempfile.TemporaryDirectory() as td:
        iso = Path(td) / "disc.iso"
        patch = Path(td) / "p.ppf"
        iso.write_bytes(base)
        ppf3.write_ppf3(patch, writes, description="test")
        ppf3.apply_ppf3(iso, patch)
        return iso.read_bytes(), _apply(base, writes)


def test_plain_roundtrip() -> None:
    got, want = _roundtrip([(10, b"hello"), (100, b"world!"), (2000, b"x" * 600)])
    assert got == want


def test_later_layer_wins_when_it_starts_earlier() -> None:
    # Regression: a later write starting BEFORE an earlier overlapping write must still win
    # (this is the gold-steal ELF string vs. the TransGen base PPF case).
    writes = [(53, b"BASEBASEBASEBASE"), (50, b"LATERLATERLATERLATERLATER")]
    got, want = _roundtrip(writes)
    assert got == want
    assert got[50:75] == b"LATERLATERLATERLATERLATER"


def test_partial_overlap_keeps_both() -> None:
    writes = [(10, b"AAAAAAAAAA"), (15, b"BBBBBBBBBB"), (12, b"CC")]
    got, want = _roundtrip(writes)
    assert got == want


def test_long_run_split_into_chunks() -> None:
    got, want = _roundtrip([(0, bytes(range(256)) * 3)])
    assert got == want


def test_reads_back_description() -> None:
    with tempfile.TemporaryDirectory() as td:
        patch = Path(td) / "p.ppf"
        ppf3.write_ppf3(patch, [(0, b"abc")], description="Namco x Capcom test")
        desc, chunks = ppf3.read_ppf3(patch)
        assert desc == "Namco x Capcom test"
        assert chunks == [(0, b"abc")]


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print(f"PASS {t.__name__}")
    print(f"{len(tests)}/{len(tests)} ppf3 tests passed")
