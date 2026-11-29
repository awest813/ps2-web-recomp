#!/usr/bin/env python3
"""Generate crisp, palette-matched English replacements for Namco x Capcom's 7 remaining Japanese HUD P2IG textures.

Targets:
  STATIC.FAC (Tactical Map & Status HUD):
    - W_MOJI  (0x380AA670, 64x64 4bpp): 必殺->SP, 順番->ORD, 気絶->STN, 行動->ACT (preserving HP, MP, Lv, BR)
    - MOJI_00 (0x38088D70, 64x64 4bpp): 行動順->ORDER (preserving NEXT, Lv)
  BATTLE.BIN sub[2] (2D Battle HUD):
    - B_25    (0x22981C40, 64x32 4bpp): 必殺->SP (green glow)
    - B_26    (0x22982140, 64x32 4bpp): 気絶->STUN (red glow)
    - BF_20   (0x229C6740, 128x32 4bpp): MP回復->MP RECOVER (blue glow)
    - BF_21   (0x229C7040, 128x32 4bpp): HP回復->HP RECOVER (green glow)
    - BF_22   (0x229C7940, 256x32 4bpp): 必殺ゲージFULL->SP GAUGE FULL (orange glow)
"""

from __future__ import annotations

import struct
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

HUD_TARGETS = [
    ("W_MOJI", 0x380AA670),
    ("MOJI_00", 0x38088D70),
    ("B_25", 0x22981C40),
    ("B_26", 0x22982140),
    ("BF_20", 0x229C6740),
    ("BF_21", 0x229C7040),
    ("BF_22", 0x229C7940),
]


def _load_font(size: int, condensed: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        [
            r"C:\Windows\Fonts\impact.ttf",
            r"C:\Windows\Fonts\arialbd.ttf",
            r"C:\Windows\Fonts\segoeuib.ttf",
        ]
        if condensed
        else [
            r"C:\Windows\Fonts\arialbd.ttf",
            r"C:\Windows\Fonts\segoeuib.ttf",
            r"C:\Windows\Fonts\impact.ttf",
        ]
    )
    for path in candidates:
        if Path(path).is_file():
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return ImageFont.load_default()


def read_p2ig(iso_file, iso_off: int) -> dict:
    iso_file.seek(iso_off)
    hdr = iso_file.read(0x100)
    if hdr[:4] != b"P2IG":
        raise RuntimeError(f"Expected P2IG at 0x{iso_off:X}, got {hdr[:4]!r}")
    lw, lh, psm_full = struct.unpack_from("<HHH", hdr, 0x20)
    w, h = 1 << lw, 1 << lh
    clut_off, clut_sz, pix_off, pix_sz = struct.unpack_from("<4I", hdr, 0x40)
    iso_file.seek(iso_off)
    raw = bytearray(iso_file.read(pix_off + pix_sz))

    clut: list[tuple[int, int, int, int]] = []
    if (psm_full & 0xFF) == 0x14 and clut_sz == 32:
        for i in range(16):
            c = struct.unpack_from("<H", raw, clut_off + i * 2)[0]
            r = (c & 31) * 255 // 31
            g = ((c >> 5) & 31) * 255 // 31
            b = ((c >> 10) & 31) * 255 // 31
            a = 255 if (c >> 15) else (0 if c == 0 else 255)
            clut.append((r, g, b, a))
    else:
        for i in range(clut_sz // 4):
            r, g, b, a = raw[clut_off + i * 4 : clut_off + i * 4 + 4]
            clut.append((r, g, b, min(255, a * 2)))

    indices = [[0] * w for _ in range(h)]
    for y in range(h):
        for x in range(0, w, 2):
            byte = raw[pix_off + (y * w + x) // 2]
            indices[y][x] = byte & 0xF
            indices[y][x + 1] = byte >> 4

    return {
        "iso_off": iso_off,
        "w": w,
        "h": h,
        "pix_off": pix_off,
        "pix_sz": pix_sz,
        "clut": clut,
        "indices": indices,
        "raw": raw,
    }


def encode_indices(tex: dict) -> bytes:
    w, h = tex["w"], tex["h"]
    idx = tex["indices"]
    out = bytearray(tex["pix_sz"])
    for y in range(h):
        for x in range(0, w, 2):
            out[(y * w + x) // 2] = (idx[y][x] & 0xF) | ((idx[y][x + 1] & 0xF) << 4)
    return bytes(out)


def render_preview(tex: dict) -> Image.Image:
    im = Image.new("RGBA", (tex["w"], tex["h"]))
    px = im.load()
    clut = tex["clut"]
    idx = tex["indices"]
    for y in range(tex["h"]):
        for x in range(tex["w"]):
            px[x, y] = clut[idx[y][x]]
    return im


def _pick_transparent_index(clut: list[tuple[int, int, int, int]]) -> int:
    for i, (_r, _g, _b, a) in enumerate(clut):
        if a == 0:
            return i
    return 0


def _pick_outline_and_fill(clut: list[tuple[int, int, int, int]]) -> tuple[int, list[int]]:
    opaque = [(i, (r * 299 + g * 587 + b * 114) // 1000) for i, (r, g, b, a) in enumerate(clut) if a >= 200]
    opaque.sort(key=lambda pair: pair[1])
    outline = opaque[0][0]
    fills = [i for i, _ in opaque[1:]] or [outline]
    return outline, fills


def draw_outlined_label(
    tex: dict,
    box: tuple[int, int, int, int],
    text: str,
    font_size: int,
    condensed: bool = True,
    stroke: int = 1,
    gradient: bool = True,
) -> None:
    """Clear `box` (x0, y0, x1, y1) and draw crisp outlined text quantized to the texture's own CLUT."""
    x0, y0, x1, y1 = box
    bw, bh = x1 - x0, y1 - y0
    clut = tex["clut"]
    bg_idx = _pick_transparent_index(clut)
    outline_idx, fill_ramp = _pick_outline_and_fill(clut)

    # Clear target region
    for y in range(y0, y1):
        for x in range(x0, x1):
            tex["indices"][y][x] = bg_idx

    # Render supersampled 2x grayscale fill & stroke masks for crisp downsampling
    scale = 2
    # Auto-shrink font if text wider than box
    cur_size = font_size
    while cur_size >= 8:
        font = _load_font(cur_size * scale, condensed=condensed)
        tmp = Image.new("L", (bw * scale, bh * scale), 0)
        d = ImageDraw.Draw(tmp)
        bb = d.textbbox((0, 0), text, font=font, stroke_width=stroke * scale)
        tw, th = bb[2] - bb[0], bb[3] - bb[1]
        if tw <= (bw - 2) * scale and th <= (bh - 1) * scale:
            break
        cur_size -= 1

    # Draw fill mask and stroke mask separately
    ox = ((bw * scale) - tw) // 2 - bb[0]
    oy = ((bh * scale) - th) // 2 - bb[1]

    mask_stroke = Image.new("L", (bw * scale, bh * scale), 0)
    ImageDraw.Draw(mask_stroke).text((ox, oy), text, font=font, fill=255, stroke_width=stroke * scale, stroke_fill=255)
    mask_stroke = mask_stroke.resize((bw, bh), Image.BILINEAR)

    mask_fill = Image.new("L", (bw * scale, bh * scale), 0)
    ImageDraw.Draw(mask_fill).text((ox, oy), text, font=font, fill=255)
    mask_fill = mask_fill.resize((bw, bh), Image.BILINEAR)

    sp = mask_stroke.load()
    fp = mask_fill.load()
    n_ramp = len(fill_ramp)
    for dy in range(bh):
        for dx in range(bw):
            fv = fp[dx, dy]
            sv = sp[dx, dy]
            if fv >= 110:
                if gradient and n_ramp >= 3:
                    # Slight vertical bevel + anti-alias mapping into the texture's CLUT ramp
                    t = (fv - 110) / 145.0
                    vert = 1.0 - abs((dy / max(1, bh - 1)) - 0.35) * 0.45
                    pos = int(round(max(0.0, min(1.0, t * vert)) * (n_ramp - 1)))
                    tex["indices"][y0 + dy][x0 + dx] = fill_ramp[pos]
                else:
                    tex["indices"][y0 + dy][x0 + dx] = fill_ramp[-1]
            elif sv >= 90:
                tex["indices"][y0 + dy][x0 + dx] = outline_idx


def build_hud_patches(iso_path: Path, preview_dir: Path | None = None) -> list[tuple[int, bytes, str]]:
    """Return list of (abs_iso_pixel_offset, new_pixel_bytes, name) for all 7 HUD textures."""
    results: list[tuple[int, bytes, str]] = []
    if preview_dir:
        preview_dir.mkdir(parents=True, exist_ok=True)

    with open(iso_path, "rb") as f:
        for name, iso_off in HUD_TARGETS:
            tex = read_p2ig(f, iso_off)
            if name == "W_MOJI":
                # 64x64 grid: preserve HP(y=0..15,x=0..25), MP(y=0..15,x=26..63), Lv(y=32..47,x=36..63), BR(y=48..63,x=36..63)
                draw_outlined_label(tex, (0, 16, 35, 32), "SP", font_size=13, condensed=False, stroke=1)
                draw_outlined_label(tex, (35, 16, 64, 32), "ORD", font_size=12, condensed=True, stroke=1)
                draw_outlined_label(tex, (0, 32, 35, 48), "STN", font_size=12, condensed=True, stroke=1)
                draw_outlined_label(tex, (0, 48, 35, 64), "ACT", font_size=12, condensed=True, stroke=1)
            elif name == "MOJI_00":
                # 64x64: preserve NEXT (y=0..19) and Lv (y=20..37); replace 行動順 (y=38..63)
                draw_outlined_label(tex, (0, 38, 64, 63), "ORDER", font_size=16, condensed=True, stroke=1)
            elif name == "B_25":
                # 64x32 green battle label: 必殺 -> SP
                bg = _pick_transparent_index(tex["clut"])
                tex["indices"] = [[bg] * tex["w"] for _ in range(tex["h"])]
                draw_outlined_label(tex, (1, 1, 42, 28), "SP", font_size=21, condensed=False, stroke=2)
            elif name == "B_26":
                # 64x32 red battle label: 気絶 -> STUN
                bg = _pick_transparent_index(tex["clut"])
                tex["indices"] = [[bg] * tex["w"] for _ in range(tex["h"])]
                draw_outlined_label(tex, (0, 2, 44, 28), "STUN", font_size=17, condensed=True, stroke=2)
            elif name == "BF_20":
                # 128x32 blue battle popup: MP回復 -> MP HEAL
                bg = _pick_transparent_index(tex["clut"])
                tex["indices"] = [[bg] * tex["w"] for _ in range(tex["h"])]
                draw_outlined_label(tex, (1, 4, 96, 30), "MP HEAL", font_size=19, condensed=True, stroke=2)
            elif name == "BF_21":
                # 128x32 green battle popup: HP回復 -> HP HEAL
                bg = _pick_transparent_index(tex["clut"])
                tex["indices"] = [[bg] * tex["w"] for _ in range(tex["h"])]
                draw_outlined_label(tex, (1, 4, 96, 30), "HP HEAL", font_size=19, condensed=True, stroke=2)
            elif name == "BF_22":
                # 256x32 orange battle popup: 必殺ゲージFULL -> SP GAUGE FULL
                bg = _pick_transparent_index(tex["clut"])
                tex["indices"] = [[bg] * tex["w"] for _ in range(tex["h"])]
                draw_outlined_label(tex, (2, 3, 184, 29), "SP GAUGE FULL", font_size=20, condensed=True, stroke=2)

            pix_bytes = encode_indices(tex)
            results.append((iso_off + tex["pix_off"], pix_bytes, name))
            if preview_dir:
                render_preview(tex).save(preview_dir / f"en_{name}.png")
    return results


if __name__ == "__main__":
    root = Path(__file__).resolve().parent.parent.parent
    iso = root / "games" / "nxc" / "disc.iso"
    prev = Path(r"C:\Users\allen\.gemini\antigravity\brain\21661e6c-63e7-4e16-a3be-4496e866c262\scratch\p2ig_audit")
    patches = build_hud_patches(iso, preview_dir=prev)
    for off, data, name in patches:
        print(f"Prepared {name:8s} -> ISO 0x{off:08X} ({len(data)} bytes)")
