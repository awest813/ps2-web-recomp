#!/usr/bin/env python3
"""Reversible in-place English patcher for Namco x Capcom (TransGen Final-A) disc.iso.

Applies translated 2D battle VS nameplates & attack/special move names from
battle_strings.json (plus optional stray-string fixes) in-place with zero ISO
resizing, saving an exact byte-level restore backup automatically.

Usage:
  python scripts/nxc_en/apply_patch.py [--iso path/to/disc.iso] [--dry-run]
  python scripts/nxc_en/apply_patch.py --restore [--iso path/to/disc.iso]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
HERE = Path(__file__).resolve().parent
SLOT_SIZE = 48
MAX_UNIT_CHARS = 24
MAX_MOVE_CHARS = 30


def apply_patches(iso_path: Path, strings_path: Path, backup_path: Path, dry_run: bool = False) -> int:
    data = json.loads(strings_path.read_text(encoding="utf-8"))
    bb_off = int(data["meta"]["battle_iso_offset"])
    glossary: dict[str, str] = data["glossary"]
    units: list[dict] = data["units"]

    writes: list[tuple[int, bytes, str, str]] = []
    warnings: list[str] = []

    for unit in units:
        u_off = bb_off + int(unit["battle_offset"])
        for slot in unit["slots"]:
            jp = slot["jp"]
            en = glossary.get(jp, "").strip()
            if not en:
                continue
            limit = MAX_UNIT_CHARS if slot["kind"] == "unit" else MAX_MOVE_CHARS
            if len(en) > limit:
                warnings.append(f"  [width] {slot['kind']} {jp!r} -> {en!r} ({len(en)} > {limit} chars)")
            try:
                raw = en.encode("cp932")
            except UnicodeEncodeError as err:
                raise SystemExit(f"Cannot encode {en!r} to cp932: {err}")
            if len(raw) >= SLOT_SIZE:
                raise SystemExit(f"Translated string too long ({len(raw)} >= {SLOT_SIZE}): {en!r}")
            padded = raw + b"\x00" * (SLOT_SIZE - len(raw))
            writes.append((u_off + int(slot["offset"]), padded, jp, en))

    for w in warnings[:20]:
        print(w)
    if len(warnings) > 20:
        print(f"  ... and {len(warnings) - 20} more width warnings")

    if dry_run:
        print(f"[dry-run] Would patch {len(writes)} slots in {iso_path}")
        return 0

    if not writes:
        print("No translated strings to apply yet.")
        return 0

    # Load existing backup if present so we always preserve original pre-patch bytes
    backup: dict[str, str] = {}
    if backup_path.exists():
        backup = json.loads(backup_path.read_text(encoding="utf-8"))

    with open(iso_path, "r+b") as f:
        for abs_off, padded, _jp, _en in writes:
            key = f"0x{abs_off:X}"
            if key not in backup:
                f.seek(abs_off)
                backup[key] = f.read(SLOT_SIZE).hex()
            f.seek(abs_off)
            f.write(padded)

    backup_path.parent.mkdir(parents=True, exist_ok=True)
    backup_path.write_text(json.dumps(backup, indent=2) + "\n", encoding="utf-8")
    print(f"Patched {len(writes)} battle text slots in {iso_path} (restore backup: {backup_path})")
    return 0


def restore_patches(iso_path: Path, backup_path: Path) -> int:
    if not backup_path.exists():
        print(f"No backup found at {backup_path}")
        return 1
    backup: dict[str, str] = json.loads(backup_path.read_text(encoding="utf-8"))
    with open(iso_path, "r+b") as f:
        for key, hex_bytes in backup.items():
            f.seek(int(key, 16))
            f.write(bytes.fromhex(hex_bytes))
    print(f"Restored {len(backup)} original slots in {iso_path}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Apply or restore Namco x Capcom English battle text patches.")
    parser.add_argument("--iso", type=Path, default=ROOT / "games" / "nxc" / "disc.iso")
    parser.add_argument("--strings", type=Path, default=HERE / "battle_strings.json")
    parser.add_argument("--backup", type=Path, default=ROOT / "games" / "nxc" / "nxc_en_backup.json")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--restore", action="store_true")
    args = parser.parse_args()

    if args.restore:
        return restore_patches(args.iso, args.backup)
    return apply_patches(args.iso, args.strings, args.backup, dry_run=args.dry_run)


if __name__ == "__main__":
    raise SystemExit(main())
