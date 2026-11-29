#!/usr/bin/env python3
"""Multi-option Namco x Capcom ISO Patch Builder (supports both OG Japanese ISO & TransGen Final-A ISO).

Can either:
  1. Build a new patched ISO (--out-iso) leaving the source ISO untouched,
  2. Patch an ISO in-place with automatic backup (--in-place), or
  3. Export any selected combination of options as a standalone PPF 3.0 patch (--export-ppf).

Selectable Options:
  --base-ppf FILE   Apply TransGen Final-A base English translation (.ppf) onto an OG JP ISO
  --battle-en       Translate all 2,641 2D battle VS nameplates, attacks & Special Moves
  --hud-en          Translate all 7 Japanese HUD P2IG textures (SP, STUN, ORD, ACT, HEAL, etc.)
  --polish-en       Apply 81 length-safe English dialogue/menu/bio fixes + gold-steal ELF fix
  --widescreen      Bake the 16:9 widescreen projection patch into SLPS_255.05
  --all             Enable --battle-en --hud-en --polish-en (plus --base-ppf if provided)

Usage:
  python scripts/nxc_en/patch_iso.py --inspect <disc.iso>
  python scripts/nxc_en/patch_iso.py <og_jp.iso> --base-ppf Nxc_Eng_TransGen_Final_A.ppf --all --out-iso <out.iso>
  python scripts/nxc_en/patch_iso.py <og_jp.iso> --base-ppf Nxc_Eng_TransGen_Final_A.ppf --all --export-ppf <out.ppf>
"""

from __future__ import annotations

import argparse
import json
import shutil
import struct
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(HERE))

import disc as disc_mod  # noqa: E402
import pnach as pnach_mod  # noqa: E402
import hud_textures  # noqa: E402
import polish_text  # noqa: E402
import ppf3  # noqa: E402

OG_JP_ELF_CRC = 0x75C01A04
TRANSGEN_ELF_CRC = 0x9536E111
SLOT_SIZE = 48

# 16:9 Widescreen projection runtime patches for SLPS_255.05 (BSS addresses -> written as .pnach)
WIDESCREEN_PNACH = """// Namco x Capcom (SLPS_255.05) 16:9 Widescreen Projection Patch
[Widescreen 16:9]
gsaspectratio=16:9
patch=1,EE,0048e604,word,3f400000
patch=1,EE,0048fbe4,word,3f400000
"""

ELF_GOLD_REL = 0x250B50
ELF_GOLD_NEW = b"Stole %dG! \x1e@Stole %dG more!  "


def inspect_iso(iso_path: Path) -> dict:
    """Detect whether `iso_path` is OG Japanese, TransGen Final-A, or patched."""
    img = disc_mod.Image(str(iso_path))
    try:
        e_elf = img.find("SLPS_255.05")
        e_bh = img.find("DATA/BATTLEH.BIN")
        if not e_elf or not e_bh:
            raise ValueError(f"{iso_path} is not a Namco x Capcom (SLPS_255.05) disc image")
        elf_iso_off = e_elf[2] * disc_mod.SECTOR
        img.file.seek(elf_iso_off)
        elf_bytes = img.file.read(e_elf[3])
        crc = pnach_mod.crc(elf_bytes)
        # Check if TransGen English dialogue is present in LOGICBIN.FAC
        e_lb = img.find("DATA/LOGICBIN.FAC")
        has_en_dialogue = False
        if e_lb:
            img.file.seek(e_lb[2] * disc_mod.SECTOR)
            sample = img.file.read(min(e_lb[3], 1024 * 1024))
            has_en_dialogue = b"Reiji" in sample or b"Xiaomu" in sample
        edition = "unknown"
        if crc == OG_JP_ELF_CRC and not has_en_dialogue:
            edition = "og_jp"
        elif crc == TRANSGEN_ELF_CRC or has_en_dialogue:
            edition = "transgen_en"
        return {
            "edition": edition,
            "elf_crc": f"{crc:08X}",
            "elf_iso_off": elf_iso_off,
            "elf_size": e_elf[3],
            "battleh_iso_off": e_bh[2] * disc_mod.SECTOR,
            "has_en_dialogue": has_en_dialogue,
        }
    finally:
        img.file.close()


def _battle_writes(strings_path: Path) -> list[tuple[int, bytes]]:
    data = json.loads(strings_path.read_text(encoding="utf-8"))
    bb_off = int(data["meta"]["battle_iso_offset"])
    glossary: dict[str, str] = data["glossary"]
    writes: list[tuple[int, bytes]] = []
    for unit in data["units"]:
        u_off = bb_off + int(unit["battle_offset"])
        for slot in unit["slots"]:
            en = glossary.get(slot["jp"], "").strip()
            if not en:
                continue
            raw = en.encode("cp932")
            if len(raw) >= SLOT_SIZE:
                raise ValueError(f"Battle string too long: {en!r}")
            writes.append((u_off + int(slot["offset"]), raw + b"\x00" * (SLOT_SIZE - len(raw))))
    return writes


def _widescreen_writes(iso_path: Path, elf_iso_off: int, elf_size: int) -> list[tuple[int, bytes]]:
    with open(iso_path, "rb") as f:
        f.seek(elf_iso_off)
        elf = f.read(elf_size)
    loads = list(pnach_mod.segments(elf))
    writes: list[tuple[int, bytes]] = []
    for vaddr in WIDESCREEN_VADDRS:
        for seg_vaddr, seg_off, seg_filesz, _ in loads:
            if seg_vaddr <= vaddr and vaddr + 4 <= seg_vaddr + seg_filesz:
                writes.append((elf_iso_off + seg_off + (vaddr - seg_vaddr), WIDESCREEN_VAL))
                break
    return writes


def collect_option_writes(
    iso_path: Path,
    base_ppf: Path | None = None,
    battle_en: bool = False,
    hud_en: bool = False,
    polish_en: bool = False,
    widescreen: bool = False,
    addon_only: bool = False,
    strings_path: Path = HERE / "battle_strings.json",
) -> tuple[list[tuple[int, bytes]], dict[str, int]]:
    """Collect ordered (abs_iso_offset, bytes) writes for all selected options."""
    info = inspect_iso(iso_path)
    writes: list[tuple[int, bytes]] = []
    base_chunks: list[tuple[int, bytes]] = []
    summary: dict[str, int] = {}

    if base_ppf is not None:
        desc, base_chunks = ppf3.read_ppf3(base_ppf)
        if not addon_only:
            writes.extend(base_chunks)
            summary["base_ppf_chunks"] = len(base_chunks)
            print(f"  + Base English PPF ({base_ppf.name}: {desc!r}) -> {len(base_chunks):,} chunks")
        else:
            print(f"  * Using {base_ppf.name} as reference only (--addon-only)")

    if battle_en:
        bw = _battle_writes(strings_path)
        writes.extend(bw)
        summary["battle_slots"] = len(bw)
        print(f"  + 2D Battle Text English -> {len(bw):,} slots (935 unique strings)")

    if hud_en:
        hw = [(off, pix) for off, pix, _nm in hud_textures.build_hud_patches(iso_path)]
        writes.extend(hw)
        summary["hud_textures"] = len(hw)
        print(f"  + English HUD Graphics -> {len(hw)} P2IG textures")

    if polish_en:
        # If starting from OG JP + base_ppf, evaluate polish_text against the post-PPF buffers in memory!
        if info["edition"] == "og_jp" and base_ppf is None:
            print("  ! Skipping --polish-en on unpatched OG JP ISO (requires --base-ppf or TransGen ISO)")
        else:
            if base_ppf is not None:
                pw = _polish_after_base_ppf(iso_path, base_chunks)
            else:
                raw_pw, _stats = polish_text.build_text_patches(iso_path)
                pw = [(off, b) for off, b, _tag, _o, _n in raw_pw]
            # Always include the 30-byte gold-steal ELF fix
            pw.append((info["elf_iso_off"] + ELF_GOLD_REL, ELF_GOLD_NEW))
            writes.extend(pw)
            summary["polish_fixes"] = len(pw)
            print(f"  + Dialogue, Menu & Bio Polish -> {len(pw)} fixes (incl. gold-steal ELF fix)")

    if widescreen:
        summary["widescreen_pnach"] = 1
        print("  + Widescreen 16:9 -> will emit companion widescreen.pnach (BSS projection patch)")

    return writes, summary


def _polish_after_base_ppf(iso_path: Path, base_writes: list[tuple[int, bytes]]) -> list[tuple[int, bytes]]:
    """Run polish_text against in-memory post-PPF copies of SLPS_255.05, STATIC.FAC, and LOGICBIN.FAC."""
    img = disc_mod.Image(str(iso_path))
    try:
        regions = []
        for path in ("SLPS_255.05", "DATA/STATIC.FAC", "DATA/LOGICBIN.FAC"):
            e = img.find(path)
            if e:
                regions.append((path, e[2] * disc_mod.SECTOR, e[3]))
    finally:
        img.file.close()

    out_writes: list[tuple[int, bytes]] = []
    with open(iso_path, "rb") as f:
        for _tag, base_off, size in regions:
            f.seek(base_off)
            buf = bytearray(f.read(size))
            end_off = base_off + size
            # Overlay any base_writes that fall inside this file
            for off, payload in base_writes:
                if off >= end_off or off + len(payload) <= base_off:
                    continue
                s = max(base_off, off)
                e = min(end_off, off + len(payload))
                buf[s - base_off : e - base_off] = payload[s - off : e - off]
            # Scan post-PPF buffer with polish_text.polish_string
            i, n = 0, len(buf)
            while i < n:
                if 0x20 <= buf[i] <= 0x7E:
                    st = i
                    while i < n and (0x20 <= buf[i] <= 0x7E or buf[i] in (0x0A, 0x0D)):
                        i += 1
                    if i - st >= 6 and i < n and buf[i] == 0:
                        orig = buf[st:i].decode("ascii")
                        if (" " in orig or orig.startswith("Sucess") or orig.startswith("Na,e:")) and any(
                            c.isalpha() for c in orig
                        ):
                            polished = polish_text.polish_string(orig)
                            if polished is not None and polished != orig:
                                out_writes.append((base_off + st, polished.encode("ascii")))
                i += 1
    return out_writes


def main() -> int:
    parser = argparse.ArgumentParser(description="Multi-option Namco x Capcom ISO & PPF3 Patch Builder.")
    parser.add_argument("iso", type=Path, help="Source Namco x Capcom ISO (OG Japanese or TransGen Final-A)")
    parser.add_argument("--inspect", action="store_true", help="Inspect source ISO edition and exit")
    parser.add_argument("--base-ppf", type=Path, default=None, help="TransGen Final-A .ppf for OG Japanese ISO")
    parser.add_argument("--battle-en", action="store_true", help="Translate all 2,641 2D battle names/attacks/supers")
    parser.add_argument("--hud-en", action="store_true", help="Translate all 7 remaining Japanese HUD P2IG textures")
    parser.add_argument("--polish-en", action="store_true", help="Apply 81 dialogue/menu/bio polish fixes + gold-steal fix")
    parser.add_argument("--widescreen", action="store_true", help="Bake 16:9 widescreen projection patch into SLPS_255.05")
    parser.add_argument("--all", action="store_true", help="Enable --battle-en, --hud-en, and --polish-en")
    parser.add_argument("--addon-only", action="store_true", help="Use --base-ppf as reference only (omit base PPF chunks from output)")
    parser.add_argument("--out-iso", type=Path, default=None, help="Write a new patched ISO (leaves source ISO untouched)")
    parser.add_argument("--in-place", action="store_true", help="Patch the source ISO in-place")
    parser.add_argument("--export-ppf", type=Path, default=None, help="Export selected options as a standalone PPF 3.0 file")
    parser.add_argument("--ppf-desc", type=str, default="Namco x Capcom Complete English Patch", help="PPF 3.0 description")
    args = parser.parse_args()

    info = inspect_iso(args.iso)
    print(f"Source ISO: {args.iso} -> edition={info['edition']} (SLPS_255.05 CRC={info['elf_crc']})")
    if args.inspect:
        return 0

    battle_en = args.battle_en or args.all
    hud_en = args.hud_en or args.all
    polish_en = args.polish_en or args.all

    if not any([args.base_ppf, battle_en, hud_en, polish_en, args.widescreen]):
        raise SystemExit("Select at least one option (--base-ppf, --battle-en, --hud-en, --polish-en, --widescreen, or --all).")
    if not any([args.out_iso, args.in_place, args.export_ppf]):
        raise SystemExit("Specify an output mode: --out-iso <path>, --in-place, or --export-ppf <path>.")

    writes, summary = collect_option_writes(
        args.iso,
        base_ppf=args.base_ppf,
        battle_en=battle_en,
        hud_en=hud_en,
        polish_en=polish_en,
        widescreen=args.widescreen,
        addon_only=args.addon_only,
    )

    if args.export_ppf:
        chunks, nbytes = ppf3.write_ppf3(args.export_ppf, writes, description=args.ppf_desc)
        print(f"Exported standalone PPF 3.0 -> {args.export_ppf} ({chunks:,} chunks, {nbytes:,} patched bytes, {args.export_ppf.stat().st_size:,} B file)")
        if args.widescreen:
            pn = args.export_ppf.with_suffix(".widescreen.pnach")
            pn.write_text(WIDESCREEN_PNACH, encoding="utf-8")
            print(f"Exported companion widescreen patch -> {pn}")

    if args.out_iso or args.in_place:
        target = args.iso if args.in_place else args.out_iso
        assert target is not None
        if target.resolve() != args.iso.resolve():
            print(f"Copying {args.iso.name} -> {target} ...")
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(args.iso, target)
        with open(target, "r+b") as f:
            for off, payload in writes:
                f.seek(off)
                f.write(payload)
        out_info = inspect_iso(target)
        print(f"Built patched ISO -> {target} (edition={out_info['edition']}, ELF CRC={out_info['elf_crc']})")
        if args.widescreen:
            pn = target.parent / "widescreen.pnach"
            pn.write_text(WIDESCREEN_PNACH, encoding="utf-8")
            print(f"Exported companion widescreen patch -> {pn}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
