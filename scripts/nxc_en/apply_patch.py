#!/usr/bin/env python3
"""Reversible in-place Full English Patcher for Namco x Capcom (TransGen Final-A).

Applies all three translation layers in-place with zero ISO resizing and an
automatic byte-level restore backup:
  1. Phase 2: All 2,641 2D battle VS nameplates, attack names & Special Moves
     across 303 unit tables in DATA/BATTLE.BIN (from battle_strings.json).
  2. Phase 3: All 7 remaining Japanese HUD P2IG textures in DATA/STATIC.FAC
     (W_MOJI, MOJI_00) and DATA/BATTLE.BIN (B_25, B_26, BF_20, BF_21, BF_22).
  3. Phase 4: The remaining half-translated gold-steal string in SLPS_255.05
     ('%dGStole!  \\x1e@さらに%dGStole!  ' -> 'Stole %dG! \\x1e@Stole %dG more! ').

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
sys.path.insert(0, str(HERE))
import hud_textures  # noqa: E402
import polish_text  # noqa: E402

SLOT_SIZE = 48
MAX_UNIT_CHARS = 24
MAX_MOVE_CHARS = 30

# Phase 4: exact 30-byte ELF .rodata string replacement (SLPS_255.05 +0x250B50, ISO 0x2F0B50)
ELF_PATCH_REL = 0x250B50
ELF_PATCH_ISO = 320 * 2048 + ELF_PATCH_REL
ELF_PATCH_OLD = "%dGStole!  \x1e@さらに%dGStole!  ".encode("cp932")
ELF_PATCH_NEW = b"Stole %dG! \x1e@Stole %dG more!  "
assert len(ELF_PATCH_OLD) == len(ELF_PATCH_NEW) == 30


def verify_nxc_iso(iso_path: Path, battleh_off: int) -> None:
    """Confirm the target ISO has Namco x Capcom's BATTLEH.BIN FARC header before modifying it."""
    with open(iso_path, "rb") as f:
        f.seek(battleh_off)
        magic = f.read(4)
    if magic != b"FARC":
        raise SystemExit(
            f"Safety check failed: {iso_path} does not have Namco x Capcom's BATTLEH.BIN FARC header "
            f"at 0x{battleh_off:X} (found {magic!r}). Refusing to patch."
        )


def apply_patches(
    iso_path: Path,
    strings_path: Path,
    backup_path: Path,
    elf_path: Path | None = None,
    dry_run: bool = False,
    skip_hud: bool = False,
) -> int:
    data = json.loads(strings_path.read_text(encoding="utf-8"))
    verify_nxc_iso(iso_path, int(data["meta"]["battleh_iso_offset"]))
    bb_off = int(data["meta"]["battle_iso_offset"])
    glossary: dict[str, str] = data["glossary"]
    units: list[dict] = data["units"]

    iso_writes: list[tuple[int, bytes, str]] = []
    warnings: list[str] = []

    # Layer 1: Battle text slots (DATA/BATTLE.BIN)
    battle_slots = 0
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
            raw = en.encode("cp932")
            if len(raw) >= SLOT_SIZE:
                raise SystemExit(f"Translated string too long ({len(raw)} >= {SLOT_SIZE}): {en!r}")
            padded = raw + b"\x00" * (SLOT_SIZE - len(raw))
            iso_writes.append((u_off + int(slot["offset"]), padded, f"battle:{jp}->{en}"))
            battle_slots += 1

    # Layer 2: HUD P2IG textures (DATA/STATIC.FAC + DATA/BATTLE.BIN)
    hud_count = 0
    if not skip_hud:
        for abs_off, pix_bytes, name in hud_textures.build_hud_patches(iso_path):
            iso_writes.append((abs_off, pix_bytes, f"hud:{name}"))
            hud_count += 1

    # Layer 3: Stray ELF .rodata string (SLPS_255.05 inside ISO + extracted ELF if present)
    iso_writes.append((ELF_PATCH_ISO, ELF_PATCH_NEW, "elf:gold_steal"))

    # Layer 4: Length-safe English dialogue, menu, skill, item & bio polish
    text_writes, text_stats = polish_text.build_text_patches(iso_path)
    elf_extra_writes: list[tuple[int, bytes]] = []
    elf_iso_base = 320 * 2048
    for abs_off, payload, tag, _old_s, _new_s in text_writes:
        iso_writes.append((abs_off, payload, f"polish:{tag}"))
        if tag == "SLPS_255.05":
            elf_extra_writes.append((abs_off - elf_iso_base, payload))

    for w in warnings[:20]:
        print(w)
    if len(warnings) > 20:
        print(f"  ... and {len(warnings) - 20} more width warnings")

    if dry_run:
        print(
            f"[dry-run] Would patch {battle_slots} battle slots, {hud_count} HUD textures, "
            f"1 ELF string, and {len(text_writes)} English text/menu fixes ({text_stats}) in {iso_path}"
        )
        return 0

    backup: dict[str, str] = {}
    if backup_path.exists():
        backup = json.loads(backup_path.read_text(encoding="utf-8"))

    with open(iso_path, "r+b") as f:
        for abs_off, payload, _label in iso_writes:
            key = f"0x{abs_off:X}"
            if key not in backup:
                f.seek(abs_off)
                backup[key] = f.read(len(payload)).hex()
            f.seek(abs_off)
            f.write(payload)

    # Also patch extracted games/nxc/disc/SLPS_255.05 so native ps2run.exe gets the ELF string fixes
    elf_patched = False
    if elf_path and elf_path.is_file():
        with open(elf_path, "r+b") as ef:
            ef.seek(ELF_PATCH_REL)
            cur = ef.read(len(ELF_PATCH_NEW))
            if cur in (ELF_PATCH_OLD, ELF_PATCH_NEW):
                ef.seek(ELF_PATCH_REL)
                ef.write(ELF_PATCH_NEW)
                elf_patched = True
            for rel_off, payload in elf_extra_writes:
                ef.seek(rel_off)
                ef.write(payload)

    backup_path.parent.mkdir(parents=True, exist_ok=True)
    backup_path.write_text(json.dumps(backup, indent=2) + "\n", encoding="utf-8")
    print(
        f"Applied full English patch to {iso_path}:\n"
        f"  Battle text slots : {battle_slots}\n"
        f"  HUD P2IG textures : {hud_count}\n"
        f"  English text/menu : {len(text_writes)} ({text_stats})\n"
        f"  ELF string fixes  : ISO + {'extracted ELF' if elf_patched else 'ISO only'}\n"
        f"  Restore backup    : {backup_path}"
    )
    return 0


def restore_patches(iso_path: Path, backup_path: Path, elf_path: Path | None = None) -> int:
    if not backup_path.exists():
        print(f"No backup found at {backup_path}")
        return 1
    backup: dict[str, str] = json.loads(backup_path.read_text(encoding="utf-8"))
    with open(iso_path, "r+b") as f:
        for key, hex_bytes in backup.items():
            f.seek(int(key, 16))
            f.write(bytes.fromhex(hex_bytes))
    if elf_path and elf_path.is_file():
        elf_iso_base = 320 * 2048
        elf_size = elf_path.stat().st_size
        with open(elf_path, "r+b") as ef:
            for key, hex_bytes in backup.items():
                abs_off = int(key, 16)
                if elf_iso_base <= abs_off < elf_iso_base + elf_size:
                    ef.seek(abs_off - elf_iso_base)
                    ef.write(bytes.fromhex(hex_bytes))
    print(f"Restored {len(backup)} original patch regions in {iso_path}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Apply or restore Namco x Capcom Full English patches.")
    parser.add_argument("--iso", type=Path, default=ROOT / "games" / "nxc" / "disc.iso")
    parser.add_argument("--elf", type=Path, default=ROOT / "games" / "nxc" / "disc" / "SLPS_255.05")
    parser.add_argument("--strings", type=Path, default=HERE / "battle_strings.json")
    parser.add_argument("--backup", type=Path, default=ROOT / "games" / "nxc" / "nxc_en_backup.json")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--skip-hud", action="store_true")
    parser.add_argument("--restore", action="store_true")
    args = parser.parse_args()

    if args.restore:
        return restore_patches(args.iso, args.backup, elf_path=args.elf)
    return apply_patches(
        args.iso, args.strings, args.backup, elf_path=args.elf, dry_run=args.dry_run, skip_hud=args.skip_hud
    )


if __name__ == "__main__":
    raise SystemExit(main())
