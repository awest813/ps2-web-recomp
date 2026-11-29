#!/usr/bin/env python3
"""Pure-Python PlayStation Patch Format 3.0 (PPF3) reader, applier, and writer.

Supports standard PPF 3.0 files (magic 'PPF30', encoding 2), including optional
1024-byte blockcheck, undo data, and FILE_ID.DIZ trailers.
"""

from __future__ import annotations

import struct
from pathlib import Path


def read_ppf3(ppf_path: Path) -> tuple[str, list[tuple[int, bytes]]]:
    """Parse a PPF 3.0 file and return (description, [(offset, bytes), ...])."""
    data = ppf_path.read_bytes()
    if len(data) < 60 or data[:5] != b"PPF30" or data[5] != 2:
        raise ValueError(f"{ppf_path} is not a valid PPF 3.0 patch file")
    desc = data[6:56].decode("ascii", errors="replace").strip()
    blockcheck = data[57]
    undo = data[58]

    # Strip optional FILE_ID.DIZ trailer ('@BEGIN_FILE_ID.DIZ' ... '@END_FILE_ID.DIZ' + uint16 len)
    end = len(data)
    if end >= 18 and data[end - 18 : end - 2] == b"@END_FILE_ID.DIZ":
        diz_len = struct.unpack_from("<H", data, end - 2)[0]
        diz_start = end - 18 - diz_len - 18
        if diz_start >= 60 and data[diz_start : diz_start + 18] == b"@BEGIN_FILE_ID.DIZ":
            end = diz_start

    pos = 60 + (1024 if blockcheck else 0)
    chunks: list[tuple[int, bytes]] = []
    while pos + 9 <= end:
        offset = struct.unpack_from("<Q", data, pos)[0]
        count = data[pos + 8]
        pos += 9
        if pos + count > end:
            raise ValueError(f"Truncated PPF3 chunk at 0x{pos:X} in {ppf_path}")
        payload = data[pos : pos + count]
        pos += count
        if undo:
            pos += count
        chunks.append((offset, payload))
    return desc, chunks


def apply_ppf3(iso_path: Path, ppf_path: Path) -> tuple[str, int, int]:
    """Apply a PPF 3.0 patch in-place to `iso_path`; returns (description, chunk_count, byte_count)."""
    desc, chunks = read_ppf3(ppf_path)
    total_bytes = 0
    with open(iso_path, "r+b") as f:
        for offset, payload in chunks:
            f.seek(offset)
            f.write(payload)
            total_bytes += len(payload)
    return desc, len(chunks), total_bytes


def write_ppf3(out_path: Path, writes: list[tuple[int, bytes]], description: str = "Namco x Capcom English Patch") -> tuple[int, int]:
    """Write a list of (offset, bytes) writes as a standard PPF 3.0 patch file.

    Automatically sorts and merges contiguous/overlapping writes (later writes win)
    and splits runs into <= 255-byte PPF3 chunks. Returns (chunk_count, byte_count).
    """
    # Build merged byte intervals (later writes override earlier ones cleanly)
    if not writes:
        raise ValueError("No writes provided for PPF3 export")

    # Union the written ranges, then paint every write in its original order so
    # later writes always win over earlier ones (base PPF -> battle -> hud -> polish).
    import bisect

    spans = sorted((off, off + len(buf)) for off, buf in writes if buf)
    union: list[list[int]] = []
    for lo, hi in spans:
        if union and lo <= union[-1][1]:
            union[-1][1] = max(union[-1][1], hi)
        else:
            union.append([lo, hi])
    starts = [u[0] for u in union]
    bufs = [bytearray(u[1] - u[0]) for u in union]
    for off, buf in writes:
        if not buf:
            continue
        i = bisect.bisect_right(starts, off) - 1
        rel = off - starts[i]
        bufs[i][rel : rel + len(buf)] = buf
    merged = [(starts[i], bufs[i]) for i in range(len(union))]

    desc_bytes = description.encode("ascii", errors="replace")[:50].ljust(50, b" ")
    out = bytearray()
    out.extend(b"PPF30\x02")
    out.extend(desc_bytes)
    out.extend(b"\x00\x00\x00\x00")  # imagetype=0 (BIN/ISO), blockcheck=0, undo=0, dummy=0

    chunk_count = 0
    total_bytes = 0
    for start, buf in merged:
        n = len(buf)
        p = 0
        while p < n:
            take = min(255, n - p)
            out.extend(struct.pack("<QB", start + p, take))
            out.extend(buf[p : p + take])
            p += take
            chunk_count += 1
            total_bytes += take

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(out)
    return chunk_count, total_bytes
