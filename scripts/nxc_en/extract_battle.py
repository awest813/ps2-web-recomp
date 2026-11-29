#!/usr/bin/env python3
"""Extract all 2D battle VS nameplates and attack/special move strings from Namco x Capcom's DATA/BATTLE.BIN.

Usage:
  python scripts/nxc_en/extract_battle.py [path/to/disc.iso] [out.json]
"""

from __future__ import annotations

import json
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import disc as disc_mod  # noqa: E402

SLOT_SIZE = 48
TABLE_SIZE = 7644
INTERNAL_SLOT_OFFSETS = {0x0034}  # e.g. '攻撃側基本セット' (internal developer set label)


def is_japanese(text: str) -> bool:
    return any((0x3040 <= ord(ch) <= 0x30FF) or (0x4E00 <= ord(ch) <= 0x9FFF) for ch in text)


def locate_battle_files(iso_path: Path) -> tuple[int, int, int, int]:
    img = disc_mod.Image(str(iso_path))
    try:
        bh = img.find("DATA/BATTLEH.BIN")
        bb = img.find("DATA/BATTLE.BIN")
        if not bh or not bb:
            raise RuntimeError("Could not find DATA/BATTLEH.BIN and DATA/BATTLE.BIN in ISO")
        return bh[2] * disc_mod.SECTOR, bh[3], bb[2] * disc_mod.SECTOR, bb[3]
    finally:
        img.file.close()


def extract(iso_path: Path, out_path: Path) -> None:
    bh_off, bh_sz, bb_off, _bb_sz = locate_battle_files(iso_path)

    existing_glossary: dict[str, str] = {}
    if out_path.exists():
        try:
            prev = json.loads(out_path.read_text(encoding="utf-8"))
            if isinstance(prev.get("glossary"), dict):
                existing_glossary = {str(k): str(v) for k, v in prev["glossary"].items()}
        except (OSError, ValueError):
            pass

    units = []
    nameplates: dict[str, str] = {}
    moves: dict[str, str] = {}

    with open(iso_path, "rb") as f:
        f.seek(bh_off)
        bh = f.read(bh_sz)
        magic, ver, count, _ = struct.unpack("<4sIII", bh[:16])
        if magic != b"FARC":
            raise RuntimeError(f"Unexpected BATTLEH.BIN magic: {magic!r}")
        entries = [struct.unpack("<II", bh[16 + i * 8 : 24 + i * 8]) for i in range(count)]

        for idx, (off, sz) in enumerate(entries):
            if sz != TABLE_SIZE:
                continue
            f.seek(bb_off + off)
            data = f.read(sz)
            slots = []
            unit_name = ""
            for pos in range(0x04, sz - SLOT_SIZE, SLOT_SIZE):
                if pos in INTERNAL_SLOT_OFFSETS:
                    continue
                raw = data[pos : pos + SLOT_SIZE].split(b"\x00", 1)[0]
                if not raw:
                    continue
                try:
                    text = raw.decode("cp932")
                except UnicodeDecodeError:
                    continue
                if not is_japanese(text):
                    continue
                kind = "unit" if pos == 0x04 else "move"
                if kind == "unit":
                    unit_name = text
                    nameplates.setdefault(text, existing_glossary.get(text, ""))
                else:
                    moves.setdefault(text, existing_glossary.get(text, ""))
                slots.append({"offset": pos, "kind": kind, "jp": text})
            if slots:
                units.append({
                    "sub_index": idx,
                    "battle_offset": off,
                    "unit_jp": unit_name,
                    "slot_count": len(slots),
                    "slots": slots,
                })

    glossary = {}
    for k, v in nameplates.items():
        glossary[k] = v
    for k, v in moves.items():
        glossary.setdefault(k, v)

    payload = {
        "meta": {
            "battleh_iso_offset": bh_off,
            "battle_iso_offset": bb_off,
            "table_count": len(units),
            "unique_unit_names": len(nameplates),
            "unique_move_names": len(moves),
            "unique_total": len(glossary),
            "translated_count": sum(1 for v in glossary.values() if v.strip()),
        },
        "glossary": glossary,
        "units": units,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    m = payload["meta"]
    print(
        f"Extracted {m['table_count']} battle tables -> {out_path}\n"
        f"  Unique unit VS names : {m['unique_unit_names']}\n"
        f"  Unique battle moves  : {m['unique_move_names']}\n"
        f"  Total unique strings : {m['unique_total']} (translated: {m['translated_count']})"
    )


def main() -> int:
    iso_path = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "games" / "nxc" / "disc.iso"
    out_path = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(__file__).resolve().parent / "battle_strings.json"
    extract(iso_path, out_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
