#!/usr/bin/env python3

from __future__ import annotations

import argparse
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

# ── Design Tokens (exact BOLADAO Sangue + lives/design.txt) ──────────────────
RED = (0xFA, 0x02, 0x3E)        # --op-a / --accent
RED_TXT = (0xFF, 0x5C, 0x7A)    # --accent-text
INK = (0x16, 0x16, 0x16)        # --op-b (Op-Art near-black)
BG = (0x0E, 0x0E, 0x10)         # --bg / --on-accent
SURF1 = (0x17, 0x17, 0x1A)      # --surface-1 (solid Leito & chrome)
SURF2 = (0x1F, 0x1F, 0x23)      # --surface-2 (active row plate)
LINE = (0x2A, 0x2A, 0x2F)       # --line (1px hairline border)
LINE_OUT = (0x34, 0x34, 0x3C)   # outer window bezel hairline
TEXT = (0xF2, 0xEE, 0xE6)       # --text (warm paper cream)
TEXT2 = (0xA8, 0xA3, 0x9C)      # --text-2
TEXT3 = (0x8A, 0x85, 0x80)      # --text-3

# Daisy accents (harmonized with BOLADAO --text / --warn / --ok tokens)
DAISY_WHITE = (0xF2, 0xEE, 0xE6)
DAISY_SOFT = (0xD2, 0xCD, 0xC5)
DAISY_GOLD = (0xFF, 0xB5, 0x47)
DAISY_GOLD_HI = (0xFF, 0xE0, 0x78)
DAISY_GOLD_DEEP = (0xE0, 0x86, 0x18)
DAISY_STEM = (0x4A, 0xC9, 0x7A)
DAISY_LEAF = (0x34, 0xA4, 0x62)

# FTXUI 2x4 Braille dot bitmask (from FTXUI/src/ftxui/dom/canvas.cpp)
BRAILLE_BITS = (
    (0x01, 0x08),
    (0x02, 0x10),
    (0x04, 0x20),
    (0x40, 0x80),
)

PROJECTS = (
    ("01", "BOLADAO",           "media downloader · rust · webgl2"),
    ("02", "Syna",              "multitrack clipper · c++ · d3d11"),
    ("03", "cotador-logistico", "freight quoting · c# · ts"),
)

STATUS_CAPTION = "أُحِبُّكِ يا دايزي"

# Custom expanded geometric block-art wordmark "HYAK" (5 rows x 41 cols)
# Echoes Archivo Expanded (wdth 125, wght 860); rendered with pixel-exact TTE BLOCKS!
HYAK_GLYPHS = (
    "███   ███  ███   ███   ███████   ███  ███",
    "███   ███  ▀███ ███▀  ███   ███  ███ ███▀",
    "█████████    █████    █████████  ██████  ",
    "███   ███     ███     ███   ███  ███ ███▄",
    "███   ███     ███     ███   ███  ███  ███",
)

# Pixel-exact block rectangles (from terminaltexteffects/utils/_animation.py)
BLOCKS: dict[str, tuple[float, float, float, float]] = {
    "█": (0.0, 0.0, 1.0, 1.0),
    "▀": (0.0, 0.0, 1.0, 0.5),
    "▄": (0.0, 0.5, 1.0, 1.0),
    "▌": (0.0, 0.0, 0.5, 1.0),
    "▐": (0.5, 0.0, 1.0, 1.0),
}

SHADES: dict[str, float] = {"░": 0.28, "▒": 0.52, "▓": 0.78}

# ASCII-generator calibrated contour density pool (heaviest spine -> outer contour)
CONTOUR_POOL = "@#MWB8%&*"
# TTE Decrypt cipher glyph pool (from terminaltexteffects/effects/effect_decrypt.py)
CIPHER_POOL = "#%&*+=/\\|<>[]{}0123456789ABCDEF@$"


# ── Exact Vectorized Op-Art Field (BOLADAO fBM + Ondas compression) ─────────
def _fract(x: np.ndarray) -> np.ndarray:
    return x - np.floor(x)


def _hash(px: np.ndarray, py: np.ndarray) -> np.ndarray:
    qx = _fract(px * 123.34)
    qy = _fract(py * 456.21)
    d = qx * (qx + 45.32) + qy * (qy + 45.32)
    qx += d
    qy += d
    return _fract(qx * qy)


def _noise(px: np.ndarray, py: np.ndarray) -> np.ndarray:
    ix = np.floor(px)
    iy = np.floor(py)
    fx = px - ix
    fy = py - iy
    ux = fx * fx * (3.0 - 2.0 * fx)
    uy = fy * fy * (3.0 - 2.0 * fy)
    a = _hash(ix, iy)
    b = _hash(ix + 1.0, iy)
    c = _hash(ix, iy + 1.0)
    d = _hash(ix + 1.0, iy + 1.0)
    return (a + (b - a) * ux) * (1.0 - uy) + (c + (d - c) * ux) * uy


def _fbm(px: np.ndarray, py: np.ndarray) -> np.ndarray:
    s = np.zeros_like(px)
    amp = 0.56
    cx, cy = px.copy(), py.copy()
    for _ in range(3):
        s += amp * _noise(cx, cy)
        cx, cy = 1.6 * cx - 1.2 * cy, 1.2 * cx + 1.6 * cy
        amp *= 0.34
    return s


def _smoothstep(e0: float, e1: float, x: np.ndarray) -> np.ndarray:
    t = np.clip((x - e0) / (e1 - e0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def evaluate_opart_grid(
    cols: int,
    rows: int,
    aspect: float,
    loop_u: float,
    ss: int = 4,
    duty: float = 0.57,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Evaluate the 100%-periodic two-color Op-Art topographic liquid marble field.

    Huge, smooth blobby contours on the left compress into sinuous, denser ribbons
    toward the right edge. Advancing `loop_u` from 0.0 -> 1.0 yields an exact
    mathematically seamless loop.
    """
    sx, sy = cols * ss, rows * ss
    px_1d = ((np.arange(sx, dtype=np.float64) + 0.5) / sx - 0.5) * aspect
    py_1d = 0.5 - (np.arange(sy, dtype=np.float64) + 0.5) / sy
    PX, PY = np.meshgrid(px_1d, py_1d)

    ang = 2.0 * math.pi * loop_u
    r_loop = 0.09
    tx = 0.34 + r_loop * math.cos(ang)
    ty = 0.34 + r_loop * math.sin(ang)

    u = PX / aspect + 0.5  # 0 (left) -> 1 (right)
    seed_x, seed_y = 0.15, -0.10
    spx = (PX + seed_x) * 0.62
    spy = (PY + seed_y) * 0.62

    qx = _fbm(spx + tx, spy + ty)
    qy = _fbm(spx + 5.2 - tx, spy + 1.3 - ty)
    rx = _fbm(spx + 1.9 * qx + 1.7 + 0.50 * tx, spy + 1.9 * qy + 9.2 + 0.50 * ty)
    ry = _fbm(spx + 1.9 * qx + 8.3 - 0.35 * tx, spy + 1.9 * qy + 2.8 - 0.35 * ty)
    marble = _fbm(spx * 0.85 + 1.75 * rx, spy * 0.85 + 1.75 * ry)

    # Organic S-curve sway keeps even the compressed right ribbons flowing like liquid silk!
    sway = 0.30 * (rx - 0.5) + 0.12 * np.sin(PY * 4.2 + 2.6 * ry + 0.35 * math.sin(ang)) + 0.14 * (marble - 0.5)
    u_warped = u + sway

    comp = 2.15
    ramp = 5.1 * (np.exp(comp * np.clip(u_warped, -0.35, 1.35)) - 1.0) / (math.exp(comp) - 1.0)
    left_blob = (1.0 - _smoothstep(0.12, 0.92, u)) * 3.85 * marble + 1.35 * marble

    v = ramp + left_blob - loop_u

    c = np.cos(2.0 * math.pi * v)
    th = math.cos(math.pi * duty)
    is_red = (c > th).astype(np.float64)

    cov = is_red.reshape(rows, ss, cols, ss).mean(axis=(1, 3))
    vc = v.reshape(rows, ss, cols, ss)[:, ss // 2, :, ss // 2]
    cc = np.cos(2.0 * math.pi * vc)
    depth = np.clip((cc - th) / (1.0 - th), 0.0, 1.0)
    dv_dy, dv_dx = np.gradient(vc)
    angle = np.arctan2(dv_dy, dv_dx)
    return cov, depth, angle


def opart_cell_symbol(a: float, d: float, ang: float) -> str:
    """Map continuous supersampled Op-Art coverage + contour depth + tangent angle to crisp ASCII."""
    if a <= 0.06:
        return " "
    if a >= 0.84:
        idx = int(min(max((1.0 - d) * (len(CONTOUR_POOL) - 1), 0.0), len(CONTOUR_POOL) - 1))
        return CONTOUR_POOL[idx]
    if a >= 0.34:
        ta = (ang + math.pi / 2.0) % math.pi
        if ta < math.pi / 8.0 or ta > 7.0 * math.pi / 8.0:
            return "=" if a > 0.58 else "-"
        if ta < 3.0 * math.pi / 8.0:
            return "\\"
        if ta < 5.0 * math.pi / 8.0:
            return "|"
        return "/"
    return ":" if a > 0.18 else "."


# ── TTE-Inspired Kinetic Choreography State ──────────────────────────────────
def _lerp_rgb(c0: tuple[int, int, int], c1: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    t = min(max(t, 0.0), 1.0)
    return (
        round(c0[0] + (c1[0] - c0[0]) * t),
        round(c0[1] + (c1[1] - c0[1]) * t),
        round(c0[2] + (c1[2] - c0[2]) * t),
    )


def _ease_in_out_circ(t: float) -> float:
    t = min(max(t, 0.0), 1.0)
    if t < 0.5:
        return (1.0 - math.sqrt(max(0.0, 1.0 - (2.0 * t) ** 2))) / 2.0
    return (math.sqrt(max(0.0, 1.0 - (-2.0 * t + 2.0) ** 2)) + 1.0) / 2.0


def _det_cipher(seed_a: int, seed_b: int, frame: int) -> str:
    h = (seed_a * 73856093) ^ (seed_b * 19349663) ^ ((frame // 2) * 83492791)
    return CIPHER_POOL[h % len(CIPHER_POOL)]


def choreography_state(frame: int, total_frames: int) -> dict:
    """Compute seamless looping TTE focus + sweep/decrypt + HYAK diagonal glint state.

    Frame 0 is guaranteed to be the peak, completely crisp hero state (01 BOLADAO active,
    no mid-decrypt glyphs, cursor ON) so thumbnails & static previews look immaculate!
    """
    seg = total_frames // 3  # e.g. 32 frames per project for 96-frame loop
    # Shift transition points slightly after frame 0 so frame 0 is completely settled!
    # Transitions happen at:
    #   t1 = seg - 4       (01 -> 02)
    #   t2 = 2 * seg - 4   (02 -> 03)
    #   t3 = total - 10    (03 -> 01, finishes 2 frames before wrap so frame 0 is pristine!)
    t1 = seg - 4
    t2 = 2 * seg - 4
    t3 = total_frames - 12
    sweep_dur = max(9, round(total_frames * 0.085))  # snappy ~0.5s TTE sweep+decrypt shimmer

    if frame < t1:
        active_idx = 0
        row_sweep_p = -1.0
    elif frame < t2:
        active_idx = 1
        dt = frame - t1
        row_sweep_p = dt / sweep_dur if dt < sweep_dur else -1.0
    elif frame < t3:
        active_idx = 2
        dt = frame - t2
        row_sweep_p = dt / sweep_dur if dt < sweep_dur else -1.0
    else:
        active_idx = 0
        dt = frame - t3
        row_sweep_p = dt / sweep_dur if dt < sweep_dur else -1.0

    # Diagonal TTE crimson glint across HYAK wordmark (finishes cleanly before loop wrap!)
    glint_dur = max(14, round(total_frames * 0.15))
    glint_start = total_frames - glint_dur - 8
    if glint_start <= frame < glint_start + glint_dur:
        hyak_glint_p = _ease_in_out_circ((frame - glint_start) / (glint_dur - 1))
    else:
        hyak_glint_p = -1.0

    # Crisp terminal block cursor blink (6 exact cycles per loop -> 16 frames/cycle for 96 frames)
    blink_period = max(8, total_frames // 6)
    cursor_on = (frame % blink_period) < int(blink_period * 0.62)

    return {
        "active_idx": active_idx,
        "row_sweep_p": row_sweep_p,
        "hyak_glint_p": hyak_glint_p,
        "cursor_on": cursor_on,
    }


# ── Pillow High-Craft Renderer ───────────────────────────────────────────────
def _find_font(candidates: list[str]) -> str:
    for p in candidates:
        if Path(p).is_file():
            return p
    raise FileNotFoundError(f"None of these fonts exist: {candidates}")


def _make_rounded_alpha_mask(w: int, h: int, radius: int):
    from PIL import Image, ImageDraw
    # 4x supersampled alpha mask for silky-smooth rounded terminal corners!
    s = 4
    m = Image.new("L", (w * s, h * s), 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, w * s - 1, h * s - 1), radius=radius * s, fill=255)
    return m.resize((w, h), Image.Resampling.LANCZOS)


def _build_static_chrome(w: int, h: int, field_h: int, bot_h: int, f_ui, f_ui_sm, f_brand):
    """Pre-compute exact pixel-clean concave notch ears and outer rounded border overlay."""
    from PIL import Image, ImageDraw

    # Outer bezel overlay (RGBA)
    bezel = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(bezel).rounded_rectangle((0, 0, w - 1, h - 1), radius=13, outline=(*LINE_OUT, 255), width=1)
    alpha_mask = _make_rounded_alpha_mask(w, h, 13)

    # Pre-render 4x supersampled top notch with mathematically exact concave shoulder fillets!
    s = 4
    notch_h_total = 46
    notch_layer_hi = Image.new("RGBA", (w * s, notch_h_total * s), (0, 0, 0, 0))
    nd = ImageDraw.Draw(notch_layer_hi)

    # 4px top rim
    rim_h = 4
    nd.rectangle((0, 0, w * s - 1, rim_h * s - 1), fill=(*SURF1, 255))
    nd.rectangle((0, rim_h * s, w * s - 1, (rim_h + 1) * s - 1), fill=(*LINE, 255))

    # Centered notch box
    notch_w, notch_h, r_bot, r_ear = 304, 38, 13, 12
    nx0 = (w - notch_w) // 2
    nx1 = nx0 + notch_w

    # Draw notch body + border
    nd.rounded_rectangle(
        (nx0 * s, -r_bot * s, nx1 * s, notch_h * s),
        radius=r_bot * s,
        fill=(*SURF1, 255),
        outline=(*LINE, 255),
        width=s,
    )
    # Re-fill top rim over notch top so seam is invisible
    nd.rectangle(((nx0 + 1) * s, 0, (nx1 - 1) * s, (rim_h + 1) * s), fill=(*SURF1, 255))

    # Exact concave ears!
    # Left ear square spans x in [nx0 - r_ear, nx0], y in [rim_h, rim_h + r_ear]
    # Circle of radius r_ear centered at (nx0 - r_ear, rim_h + r_ear) cuts out the transparent corner!
    # Right ear square spans x in [nx1, nx1 + r_ear], y in [rim_h, rim_h + r_ear]
    # Circle of radius r_ear centered at (nx1 + r_ear, rim_h + r_ear) cuts out the transparent corner!
    ear_np = np.array(notch_layer_hi)
    for side in (-1, 1):
        ex0 = (nx0 - r_ear) * s if side == -1 else nx1 * s
        ex1 = nx0 * s + s if side == -1 else (nx1 + r_ear) * s
        ey0 = rim_h * s
        ey1 = (rim_h + r_ear) * s + s
        cx = (nx0 - r_ear) * s if side == -1 else (nx1 + r_ear) * s
        cy = (rim_h + r_ear) * s

        ys = np.arange(ey0, ey1)[:, None]
        xs = np.arange(ex0, ex1)[None, :]
        dist = np.hypot(xs - cx, ys - cy)
        R = r_ear * s

        sub = ear_np[ey0:ey1, ex0:ex1]
        fill_m = dist >= R
        line_m = (dist >= R - s) & (dist < R)
        sub[fill_m] = (*SURF1, 255)
        sub[line_m] = (*LINE, 255)
        ear_np[ey0:ey1, ex0:ex1] = sub

    notch_layer = Image.fromarray(ear_np, mode="RGBA").resize((w, notch_h_total), Image.Resampling.LANCZOS)

    # Draw notch tabs onto downsampled layer for razor-crisp pixel text
    ntd = ImageDraw.Draw(notch_layer)
    ty0, ty1 = 7, 31
    ntd.rounded_rectangle((nx0 + 7, ty0, nx0 + 110, ty1), radius=7, fill=(*RED, 255))
    ntd.text((nx0 + 58, (ty0 + ty1) // 2), "~/hyak", font=f_ui, fill=(*BG, 255), anchor="mm")
    ntd.text((nx0 + 160, (ty0 + ty1) // 2), "zsh", font=f_ui, fill=(*TEXT3, 255), anchor="mm")
    ntd.text((nx0 + 244, (ty0 + ty1) // 2), "tty1", font=f_ui, fill=(*TEXT3, 255), anchor="mm")

    # Right window controls pill (static)
    wp_x0, wp_y0, wp_x1, wp_y1 = w - 98, 9, w - 14, 39
    ntd.rounded_rectangle((wp_x0, wp_y0, wp_x1, wp_y1), radius=9, fill=(*SURF1, 255), outline=(*LINE, 255), width=1)
    ntd.text((wp_x0 + 17, (wp_y0 + wp_y1) // 2), "─", font=f_ui, fill=(*TEXT2, 255), anchor="mm")
    ntd.text((wp_x0 + 42, (wp_y0 + wp_y1) // 2), "□", font=f_ui, fill=(*TEXT2, 255), anchor="mm")
    ntd.text((wp_x0 + 67, (wp_y0 + wp_y1) // 2), "×", font=f_ui, fill=(*TEXT2, 255), anchor="mm")

    return notch_layer, bezel, alpha_mask


def _render_arabic_status_sprite(text: str, width: int = 320, height: int = 26):
    """Render properly shaped RTL Arabic text with harakat via headless Chromium/Edge HarfBuzz."""
    from PIL import Image

    candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        shutil.which("chromium") or "",
        shutil.which("google-chrome") or "",
        shutil.which("msedge") or "",
    ]
    browser = next((c for c in candidates if c and Path(c).is_file()), None)
    if browser is None:
        return None

    html = f"""<!doctype html>
<html lang="ar" dir="rtl"><head><meta charset="utf-8"><style>
* {{ margin: 0; padding: 0; box-sizing: border-box; }}
html, body {{ width: 400px; height: 120px; background: #0E0E10; overflow: hidden; }}
#bar {{
  position: fixed;
  top: 0; left: 0;
  width: {width}px; height: {height}px;
  background: #0E0E10;
  display: flex;
  align-items: center;
  justify-content: center;
}}
span {{
  font-family: 'Segoe UI', 'Noto Sans Arabic', 'Tahoma', sans-serif;
  font-size: 11.5px;
  font-weight: 400;
  color: #9E9992;
  -webkit-font-smoothing: antialiased;
  line-height: {height}px;
  transform: translateY(0.5px);
  letter-spacing: 0;
  word-spacing: 0.38em;
}}
</style></head><body><div id="bar"><span>{text}</span></div></body></html>
"""
    with tempfile.TemporaryDirectory(prefix="hyak-ar-") as tmp:
        html_path = Path(tmp) / "ar.html"
        shot_path = Path(tmp) / "ar.png"
        html_path.write_text(html, encoding="utf-8")
        subprocess.run(
            [
                browser,
                "--headless=new",
                "--no-sandbox",
                "--disable-gpu",
                "--force-device-scale-factor=1",
                "--window-size=400,120",
                "--virtual-time-budget=1000",
                f"--screenshot={shot_path}",
                html_path.as_uri(),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return Image.open(shot_path).convert("RGB").crop((0, 0, width, height))


def _draw_diagonal_stripes(img, x0: int, y0: int, w: int, h: int, phase_px: float) -> None:
    from PIL import Image, ImageDraw
    ys = np.arange(h)[:, None]
    xs = np.arange(w)[None, :]
    period = 14.0
    pos = ((xs + ys - phase_px) % period) / period
    is_red = pos < 0.56
    arr = np.empty((h, w, 3), dtype=np.uint8)
    arr[is_red] = RED
    arr[~is_red] = INK
    stripe_img = Image.fromarray(arr, mode="RGB")
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, w - 1, h - 1), radius=h // 2, fill=255)
    img.paste(stripe_img, (x0, y0), mask)


def _sample_daisy_braille(
    sx: int,
    sy: int,
    aspect: float,
    loop_u: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Sculpt a dainty 8-petal minimalist daisy on a Braille dot grid with soft periodic breeze sway."""
    sway = math.sin(2.0 * math.pi * loop_u)
    head_dx = 0.025 * sway
    head_rot = 0.075 * sway

    xs = ((np.arange(sx, dtype=np.float64) + 0.5) / sx - 0.50) * aspect
    ys = (np.arange(sy, dtype=np.float64) + 0.5) / sy - 0.39
    X, Y = np.meshgrid(xs, ys)

    Xh = X - head_dx
    Yh = Y * 1.04
    r = np.hypot(Xh, Yh)

    r_core = 0.165
    in_core = r <= r_core

    in_petal = np.zeros_like(in_core)
    n_petals = 8
    for k in range(n_petals):
        ang = (2.0 * math.pi * k / n_petals) + math.pi / n_petals + head_rot
        ca, sa = math.cos(ang), math.sin(ang)
        u = Xh * ca + Yh * sa
        v = -Xh * sa + Yh * ca
        u_mid = 0.300
        u_rad = 0.155
        v_rad = 0.078 * (0.70 + 0.42 * np.clip((u - 0.14) / 0.22, 0.0, 1.0))
        in_petal |= (((u - u_mid) / u_rad) ** 2 + (v / v_rad) ** 2) <= 1.0
    in_petal &= r > (r_core + 0.024)

    # Stem anchored right at the bottom dot row (standing flush on top of the crimson pill floor)
    y_bot = ys[-1]
    t_up = np.clip((y_bot - Y) / max(0.01, y_bot - 0.16), 0.0, 1.0)
    stem_x = head_dx * (t_up ** 1.4)
    in_stem = (Y >= 0.16) & (np.abs(X - stem_x) <= 0.036) & (~in_core) & (~in_petal)

    # Two cute tiny leaves curving slightly up from the crimson floor
    in_leaf = np.zeros_like(in_core)
    for side in (-1, 1):
        lx_c = stem_x * 0.2 + side * 0.150
        ly_c = y_bot - 0.055
        la = -side * (0.34 - 0.04 * sway * side)
        du = (X - lx_c) * math.cos(la) + (Y - ly_c) * math.sin(la)
        dv = -(X - lx_c) * math.sin(la) + (Y - ly_c) * math.cos(la)
        in_leaf |= ((du / 0.115) ** 2 + (dv / 0.044) ** 2 <= 1.0) & (~in_core) & (~in_petal) & (~in_stem)

    return in_core, in_petal, in_stem, in_leaf, Xh, Yh, r


def _draw_daisy_perched(draw, pill: tuple[int, int, int, int], cw: int, ch: int, loop_u: float) -> None:
    """Draw the dainty Braille daisy standing strictly on top of the crimson @aekasota floor (zero overlap)."""
    sx, sy = 20, 18
    dot_step, dot_sz = 3, 2
    aspect = sx / sy
    in_core, in_petal, in_stem, in_leaf, Xh, Yh, r = _sample_daisy_braille(sx, sy, aspect, loop_u)

    cx = (pill[0] + pill[2]) // 2
    total_w = (sx - 1) * dot_step + dot_sz
    total_h = (sy - 1) * dot_step + dot_sz
    start_x = cx - total_w // 2
    # Bottom pixel of the lowest dot row sits at pill[1] - 1 (flush on the red floor, never inside red!)
    start_y = pill[1] - total_h

    for gy in range(sy):
        py = start_y + gy * dot_step
        if py + dot_sz - 1 >= pill[1]:
            continue
        for gx in range(sx):
            px = start_x + gx * dot_step
            col = None
            if in_core[gy, gx]:
                shade = -Xh[gy, gx] * 5.0 - Yh[gy, gx] * 5.0
                col = DAISY_GOLD_HI if shade > 0.26 else (DAISY_GOLD if shade > -0.16 else DAISY_GOLD_DEEP)
            elif in_petal[gy, gx]:
                col = DAISY_WHITE if r[gy, gx] > 0.24 else DAISY_SOFT
            elif in_stem[gy, gx]:
                col = DAISY_STEM
            elif in_leaf[gy, gx]:
                col = DAISY_LEAF
            if col is not None:
                draw.rectangle((px, py, px + dot_sz - 1, py + dot_sz - 1), fill=col)


def _draw_glyph_cell(
    draw,
    x: int,
    y: int,
    cw: int,
    ch: int,
    baseline: int,
    sym: str,
    font,
    fill,
    bg_ref=SURF1,
    inline_sweep: bool = False,
) -> None:
    if sym in BLOCKS:
        x0, y0, x1, y1 = BLOCKS[sym]
        if inline_sweep:
            y0, y1 = 0.14, 0.88
        draw.rectangle(
            (x + round(x0 * cw), y + round(y0 * ch), x + round(x1 * cw) - 1, y + round(y1 * ch) - 1),
            fill=fill,
        )
    elif sym in SHADES:
        blended = _lerp_rgb(bg_ref, fill, SHADES[sym])
        y0_px = y + round(0.14 * ch) if inline_sweep else y
        y1_px = y + round(0.88 * ch) - 1 if inline_sweep else y + ch - 1
        draw.rectangle((x, y0_px, x + cw - 1, y1_px), fill=blended)
    elif sym != " ":
        draw.text((x, y + baseline), sym, font=font, fill=fill, anchor="ls")


def render_animation(
    out_path: Path,
    total_frames: int = 96,
    fps: int = 16,
    preview_frames: list[int] | None = None,
    preview_dir: Path | None = None,
) -> None:
    from PIL import Image, ImageDraw, ImageFont

    repo_dir = Path(__file__).resolve().parent
    font_jb = _find_font([
        str(repo_dir / "fonts" / "JetBrainsMono-Variable.ttf"),
        r"C:\Users\leo\Documents\dev\BOLADÃO\src\assets\fonts\JetBrainsMono-Variable.ttf",
        "DejaVuSansMono-Bold.ttf",
        "consolab.ttf",
    ])
    font_archivo = _find_font([
        str(repo_dir / "fonts" / "Archivo-Variable.ttf"),
        r"C:\Users\leo\Documents\dev\BOLADÃO\src\assets\fonts\Archivo-Variable.ttf",
        font_jb,
    ])

    # Terminal grid geometry: crisp 126 x 38 cells -> 1024 x 598 (~16:9.3, razor-sharp on GitHub's 896px canvas!)
    cols, rows = 126, 38
    font_size = 13
    f_bold = ImageFont.truetype(font_jb, font_size)
    if hasattr(f_bold, "set_variation_by_axes"):
        try:
            f_bold.set_variation_by_axes([800])
        except OSError:
            pass
    f_med = ImageFont.truetype(font_jb, font_size)
    if hasattr(f_med, "set_variation_by_axes"):
        try:
            f_med.set_variation_by_axes([500])
        except OSError:
            pass
    f_ui = ImageFont.truetype(font_jb, 11)
    if hasattr(f_ui, "set_variation_by_axes"):
        try:
            f_ui.set_variation_by_axes([680])
        except OSError:
            pass
    f_ui_sm = ImageFont.truetype(font_jb, 11)
    if hasattr(f_ui_sm, "set_variation_by_axes"):
        try:
            f_ui_sm.set_variation_by_axes([500])
        except OSError:
            pass
    f_brand = ImageFont.truetype(font_archivo, 13)
    if hasattr(f_brand, "set_variation_by_axes"):
        try:
            f_brand.set_variation_by_axes([860, 125])
        except OSError:
            pass

    cw = round(f_bold.getlength("M"))  # 8 px
    ch = 15                            # tight 15px row height -> dense, silky ASCII Op-Art!
    ascent, descent = f_bold.getmetrics()
    baseline = (ch - (ascent + descent)) // 2 + ascent

    ox = 8
    oy = 0
    w = cols * cw + ox * 2            # 1024 px
    field_h = rows * ch               # 570 px
    bot_h = 28
    h = field_h + bot_h               # 598 px
    aspect = (cols * cw) / (rows * ch)

    # Pre-cache red ASCII glyph masks (huge speedup: 10x faster rendering!)
    glyph_cache: dict[str, Image.Image] = {}
    for sym in set(CONTOUR_POOL + "=-\\|/:."):
        m = Image.new("L", (cw, ch), 0)
        ImageDraw.Draw(m).text((0, baseline), sym, font=f_bold, fill=255, anchor="ls")
        glyph_cache[sym] = m

    notch_layer, bezel, alpha_mask = _build_static_chrome(w, h, field_h, bot_h, f_ui, f_ui_sm, f_brand)
    arabic_sprite = _render_arabic_status_sprite(STATUS_CAPTION, width=320, height=bot_h - 2)

    # Leito TUI card geometry (exact symmetric centering inside field!)
    leito_cols, leito_rows = 72, 15
    lc0 = (cols - leito_cols) // 2
    lr0 = (rows - leito_rows) // 2 + 1
    lc1 = lc0 + leito_cols
    lr1 = lr0 + leito_rows
    lx0, ly0 = ox + lc0 * cw - 14, oy + lr0 * ch - 13
    lx1, ly1 = ox + lc1 * cw + 14, oy + lr1 * ch + 13

    def cell_xy(c_rel: int, r_rel: int) -> tuple[int, int]:
        return ox + (lc0 + c_rel) * cw, oy + (lr0 + r_rel) * ch

    # Brand pill + live cutout "furo" geometry
    bp_x0, bp_y0, bp_x1, bp_y1 = 14, 9, 124, 39
    hole_x0, hole_y0, hole_x1, hole_y1 = bp_x0 + 7, bp_y0 + 7, bp_x0 + 31, bp_y0 + 23

    # Precompute mask of field cells hidden behind the solid Leito (skip drawing invisible cells!)
    # Keep 1-cell margin outside Leito so border edges stay crisp
    hide_c0 = lc0 + 1
    hide_c1 = lc1 - 1
    hide_r0 = lr0 + 1
    hide_r1 = lr1 - 1

    frame_indices = preview_frames if preview_frames is not None else list(range(total_frames))
    rendered: list[Image.Image] = []

    t_start = time.perf_counter()
    for fi in frame_indices:
        loop_u = fi / total_frames
        st = choreography_state(fi, total_frames)

        img = Image.new("RGB", (w, h), INK)
        draw = ImageDraw.Draw(img)

        # 1. Op-Art ASCII Ocean (strictly #FA023E on #161616!)
        cov, depth, angle = evaluate_opart_grid(cols, rows, aspect, loop_u=loop_u, ss=4, duty=0.57)
        for r in range(rows):
            y = oy + r * ch
            in_hide_r = hide_r0 <= r < hide_r1
            for c in range(cols):
                if in_hide_r and hide_c0 <= c < hide_c1:
                    continue
                a = cov[r, c]
                if a <= 0.06:
                    continue
                sym = opart_cell_symbol(a, depth[r, c], angle[r, c])
                if sym != " ":
                    img.paste(RED, (ox + c * cw, y), glyph_cache[sym])

        # 2. Top Architectural Notch + Right WM Controls (composite pre-rendered smooth RGBA)
        img.paste(notch_layer, (0, 0), notch_layer)

        # 3. Top-Left Brand Pill with REAL LIVE "FURO" CUTOUT revealing the flowing crimson ASCII waves!
        hole_patch = img.crop((hole_x0, hole_y0, hole_x1, hole_y1)).copy()
        draw.rounded_rectangle((bp_x0, bp_y0, bp_x1, bp_y1), radius=9, fill=SURF1, outline=LINE, width=1)
        img.paste(hole_patch, (hole_x0, hole_y0))
        draw.rounded_rectangle((hole_x0 - 1, hole_y0 - 1, hole_x1, hole_y1), radius=4, outline=TEXT, width=2)
        draw.text((bp_x0 + 40, (bp_y0 + bp_y1) // 2 + 1), "HYAK", font=f_brand, fill=TEXT, anchor="lm")

        # 4. Solid Floating "Leito" TUI Island (zero blur, zero glassmorphism, 1px hairline border!)
        draw.rounded_rectangle((lx0, ly0, lx1, ly1), radius=11, fill=SURF1, outline=LINE, width=1)

        # 4a. Linux terminal prompt line (row 0)
        px, py = cell_xy(2, 0)
        draw.text((px, py + baseline), "hyak@1337", font=f_bold, fill=RED_TXT, anchor="ls")
        draw.text((px + 9 * cw, py + baseline), ":~", font=f_med, fill=TEXT3, anchor="ls")
        draw.text((px + 12 * cw, py + baseline), "$", font=f_bold, fill=RED, anchor="ls")
        draw.text((px + 14 * cw, py + baseline), "./hyak", font=f_med, fill=TEXT2, anchor="ls")

        # 4b. Expanded geometric block-art HYAK wordmark (rows 2..6) + TTE diagonal crimson glint!
        glint_p = st["hyak_glint_p"]
        art_w = len(HYAK_GLYPHS[0])
        art_h = len(HYAK_GLYPHS)
        max_diag = art_w + art_h * 2.2
        for i, line in enumerate(HYAK_GLYPHS):
            for j, ch_sym in enumerate(line):
                if ch_sym == " ":
                    continue
                x, y = cell_xy(2 + j, 2 + i)
                fill_col = TEXT
                draw_sym = ch_sym
                if glint_p >= 0.0:
                    # Diagonal coordinate normalized 0..1
                    diag = (j + i * 2.2) / max_diag
                    front = glint_p * 1.32 - 0.16
                    dist = front - diag
                    if -0.05 <= dist < 0.03:
                        draw_sym = "▓"
                        fill_col = RED
                    elif 0.03 <= dist < 0.11:
                        fill_col = RED
                    elif 0.11 <= dist < 0.21:
                        t_fade = (dist - 0.11) / 0.10
                        fill_col = _lerp_rgb(RED_TXT, TEXT, t_fade)
                _draw_glyph_cell(draw, x, y, cw, ch, baseline, draw_sym, f_bold, fill_col)

        # Signature BOLADAO crimson pill badge (@aekasota, flush with HYAK baseline) + perched Braille Daisy!
        bx, by = cell_xy(55, 6)
        pill = (bx - 6, by - 4, bx + 15 * cw + 4, by + ch + 2)
        draw.rounded_rectangle(pill, radius=6, fill=RED)
        draw.text((bx + 7.5 * cw - 1, (pill[1] + pill[3]) // 2), "@aekasota", font=f_bold, fill=BG, anchor="mm")
        _draw_daisy_perched(draw, pill, cw, ch, loop_u)

        # 4c. Hairline FTXUI separator (row 8)
        sx0, sy0 = cell_xy(2, 8)
        sx1, _ = cell_xy(70, 8)
        draw.line((sx0, sy0 + ch // 2, sx1, sy0 + ch // 2), fill=LINE, width=1)

        # 4d. The 3 Prioritized Projects (rows 10, 12, 14) with TTE sweep + decrypt shimmer on focus change!
        active_idx = st["active_idx"]
        sweep_p = st["row_sweep_p"]
        for idx, (num, name, desc) in enumerate(PROJECTS):
            row_i = 10 + idx * 2
            x0, y0 = cell_xy(2, row_i)
            is_act = idx == active_idx

            if is_act:
                draw.rounded_rectangle(
                    (x0 - 8, y0 - 4, sx1 + 8, y0 + ch + 4),
                    radius=6,
                    fill=SURF2,
                    outline=LINE,
                    width=1,
                )
                draw.rounded_rectangle((x0 - 2, y0 - 1, x0 + 4 * cw + 2, y0 + ch + 1), radius=4, fill=RED)
                draw.text((x0 + 2 * cw, y0 + ch // 2), num, font=f_bold, fill=BG, anchor="mm")

                # TTE sweep + decrypt shimmer across the active row on transition!
                if sweep_p >= 0.0:
                    full_line = f"{name:<21}{desc}"
                    line_len = len(full_line)
                    front = _ease_in_out_circ(sweep_p) * (line_len + 10)
                    for k, ch_c in enumerate(full_line):
                        if ch_c == " ":
                            continue
                        cx = x0 + (6 + k) * cw
                        is_name = k < len(name)
                        base_col = TEXT if is_name else TEXT2
                        base_font = f_bold if is_name else f_med
                        d_front = front - k
                        if d_front < 0:
                            draw.text((cx, y0 + baseline), ch_c, font=base_font, fill=TEXT3, anchor="ls")
                        elif d_front < 2.5:
                            # Leading TTE sweep block / crimson flash (cap-height aligned)
                            blk = "█" if d_front < 1.2 else "▓"
                            _draw_glyph_cell(
                                draw, cx, y0, cw, ch, baseline, blk, f_bold, RED, bg_ref=SURF2, inline_sweep=True
                            )
                        elif d_front < 5.2:
                            # Brief TTE decrypt cipher resolve!
                            ciph = _det_cipher(idx + 1, k, fi)
                            draw.text((cx, y0 + baseline), ciph, font=f_bold, fill=RED_TXT, anchor="ls")
                        elif d_front < 8.5:
                            t_col = (d_front - 5.2) / 3.3
                            draw.text((cx, y0 + baseline), ch_c, font=base_font, fill=_lerp_rgb(RED_TXT, base_col, t_col), anchor="ls")
                        else:
                            draw.text((cx, y0 + baseline), ch_c, font=base_font, fill=base_col, anchor="ls")
                else:
                    draw.text((x0 + 6 * cw, y0 + baseline), name, font=f_bold, fill=TEXT, anchor="ls")
                    draw.text((x0 + 27 * cw, y0 + baseline), desc, font=f_med, fill=TEXT2, anchor="ls")

                draw.text((sx1 - cw, y0 + baseline), "→", font=f_bold, fill=RED, anchor="ls")
            else:
                draw.text((x0 + cw, y0 + baseline), num, font=f_med, fill=TEXT3, anchor="ls")
                draw.text((x0 + 6 * cw, y0 + baseline), name, font=f_bold, fill=TEXT, anchor="ls")
                draw.text((x0 + 27 * cw, y0 + baseline), desc, font=f_med, fill=TEXT3, anchor="ls")

        # 5. Bottom BOLADAO Telemetry Status Bar
        by_bar = field_h
        draw.rectangle((0, by_bar, w - 1, h - 1), fill=BG)
        draw.line((0, by_bar, w - 1, by_bar), fill=LINE, width=1)
        bar_mid = by_bar + bot_h // 2

        draw.text((16, bar_mid), "60/40", font=f_ui_sm, fill=TEXT, anchor="lm")
        # Periodic diagonal stripe advance: 4 exact periods (4 * 14 = 56 px) per loop -> 100% seamless!
        _draw_diagonal_stripes(img, 62, bar_mid - 4, 84, 8, phase_px=loop_u * 56.0)
        if arabic_sprite is not None:
            img.paste(arabic_sprite, ((w - arabic_sprite.width) // 2, by_bar + 1))
        else:
            draw.text((w // 2, bar_mid), STATUS_CAPTION, font=f_ui_sm, fill=TEXT3, anchor="mm")
        draw.text((w - 28, bar_mid), "@aekasota", font=f_ui_sm, fill=RED_TXT, anchor="rm")
        if st["cursor_on"]:
            draw.rectangle((w - 22, bar_mid - 6, w - 15, bar_mid + 5), fill=RED)

        # 6. Apply crisp 4x-supersampled rounded transparent outer corners + 1px bezel
        rgba = img.convert("RGBA")
        rgba.putalpha(alpha_mask)
        rgba = Image.alpha_composite(rgba, bezel)

        if preview_frames is not None and preview_dir is not None:
            p_out = preview_dir / f"frame_{fi:03d}.png"
            rgba.save(p_out)
            print(f"Saved preview {p_out}")
        else:
            rendered.append(rgba)

    if preview_frames is None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        frame_ms = round(1000 / fps)
        rendered[0].save(
            out_path,
            format="WEBP",
            save_all=True,
            append_images=rendered[1:],
            duration=[frame_ms] * len(rendered),
            loop=0,
            lossless=True,
            quality=80,
            method=5,
            kmin=0,
            kmax=0,
        )
        elapsed = time.perf_counter() - t_start
        size_kb = out_path.stat().st_size / 1024
        print(f"Rendered {len(rendered)} frames -> {out_path} ({w}x{h}, {size_kb:.1f} KB, {elapsed:.1f}s)")


# ── Live 24-bit Truecolor Linux Terminal Mode (`python render.py --live`) ───
def run_live() -> None:
    """Run the exact same Op-Art ASCII TUI live at 20 fps in any Truecolor Linux terminal."""
    cols, rows = os.get_terminal_size()
    cols = max(84, min(cols, 140))
    rows = max(24, min(rows, 44))
    aspect = (cols * 0.5) / rows

    FG_RED = "\x1b[38;2;250;2;62m"
    FG_RED_TXT = "\x1b[38;2;255;92;122m"
    FG_TEXT = "\x1b[38;2;242;238;230m"
    FG_TEXT2 = "\x1b[38;2;168;163;156m"
    FG_TEXT3 = "\x1b[38;2;138;133;128m"
    FG_LINE = "\x1b[38;2;42;42;47m"
    FG_BG = "\x1b[38;2;14;14;16m"
    BG_INK = "\x1b[48;2;22;22;22m"
    BG_SURF1 = "\x1b[48;2;23;23;26m"
    BG_SURF2 = "\x1b[48;2;31;31;35m"
    BG_RED = "\x1b[48;2;250;2;62m"
    BOLD = "\x1b[1m"
    RST = "\x1b[0m"

    lw, lh = 70, 15
    lc0 = max(2, (cols - lw) // 2)
    lr0 = max(2, (rows - lh) // 2)

    sys.stdout.write("\x1b[?1049h\x1b[?25l")
    sys.stdout.flush()
    total = 96
    frame = 0
    try:
        while True:
            t0 = time.perf_counter()
            loop_u = (frame % total) / total
            st = choreography_state(frame % total, total)
            cov, depth, angle = evaluate_opart_grid(cols, rows - 1, aspect, loop_u=loop_u, ss=2, duty=0.57)

            lines: list[str] = []
            for r in range(rows - 1):
                if lr0 <= r < lr0 + lh:
                    ir = r - lr0
                    left = "".join(opart_cell_symbol(cov[r, c], depth[r, c], angle[r, c]) for c in range(lc0))
                    right = "".join(
                        opart_cell_symbol(cov[r, c], depth[r, c], angle[r, c]) for c in range(lc0 + lw, cols)
                    )
                    if ir == 0:
                        mid = f"{BG_SURF1}{FG_LINE}╭{'─' * (lw - 2)}╮"
                    elif ir == lh - 1:
                        mid = f"{BG_SURF1}{FG_LINE}╰{'─' * (lw - 2)}╯"
                    elif ir == 1:
                        prompt = f"  {FG_RED_TXT}{BOLD}hyak@1337{RST}{BG_SURF1}{FG_TEXT3}:~ {FG_RED}{BOLD}${RST}{BG_SURF1}{FG_TEXT2} ./hyak"
                        pad = lw - 2 - 22
                        mid = f"{BG_SURF1}{FG_LINE}│{prompt}{' ' * max(0, pad)}{FG_LINE}│"
                    elif 2 <= ir <= 7:
                        # Build live Unicode Braille daisy rows (rows 2..6) perched over @aekasota (row 7)
                        if ir == 2:
                            d_core, d_petal, d_stem, d_leaf, _, _, _ = _sample_daisy_braille(20, 16, 1.25, loop_u)
                            daisy_rows = []
                            for dri in range(4):
                                segs = []
                                for dci in range(10):
                                    bits = 0
                                    col_ansi = FG_TEXT
                                    for d_mask, d_col in (
                                        (d_leaf, "\x1b[38;2;52;164;98m"),
                                        (d_stem, "\x1b[38;2;74;201;122m"),
                                        (d_petal, FG_TEXT),
                                        (d_core, "\x1b[38;2;255;181;71m"),
                                    ):
                                        mb = 0
                                        for ddy in range(4):
                                            for ddx in range(2):
                                                if d_mask[dri * 4 + ddy, dci * 2 + ddx]:
                                                    mb |= BRAILLE_BITS[ddy][ddx]
                                        if mb:
                                            bits |= mb
                                            col_ansi = d_col
                                    segs.append(f"{col_ansi}{chr(0x2800 + bits)}" if bits else " ")
                                daisy_rows.append("".join(segs))
                            mid = f"{BG_SURF1}{FG_LINE}│{' ' * (lw - 2)}│"
                        elif 3 <= ir <= 6:
                            art = HYAK_GLYPHS[ir - 3]
                            d_row = daisy_rows[ir - 3]
                            gap = lw - 2 - 2 - len(art) - 13
                            mid = f"{BG_SURF1}{FG_LINE}│  {FG_TEXT}{art}{' ' * max(1, gap)}{d_row}   {FG_LINE}│"
                        else:  # ir == 7: bottom row of HYAK + @aekasota crimson pill directly under daisy!
                            art = HYAK_GLYPHS[4]
                            badge = f"{BG_RED}{FG_BG}{BOLD} @aekasota {RST}{BG_SURF1}"
                            gap = lw - 2 - 2 - len(art) - 14
                            mid = f"{BG_SURF1}{FG_LINE}│  {FG_TEXT}{art}{' ' * max(1, gap)}{badge}   {FG_LINE}│"
                    elif ir == 8:
                        mid = f"{BG_SURF1}{FG_LINE}│  {'─' * (lw - 6)}  │"
                    elif ir in (10, 11, 12):
                        p_idx = ir - 10
                        num, name, desc = PROJECTS[p_idx]
                        if p_idx == st["active_idx"]:
                            body = f" {BG_RED}{FG_BG}{BOLD} {num} {RST}{BG_SURF2}  {FG_TEXT}{BOLD}{name:<19}{RST}{BG_SURF2}{FG_TEXT2}{desc:<35}{FG_RED}{BOLD}→ {RST}{BG_SURF1}"
                            mid = f"{BG_SURF1}{FG_LINE}│ {BG_SURF2}{body} {FG_LINE}│"
                        else:
                            body = f"  {FG_TEXT3}{num}   {FG_TEXT}{BOLD}{name:<19}{RST}{BG_SURF1}{FG_TEXT3}{desc:<37}"
                            mid = f"{BG_SURF1}{FG_LINE}│ {body} {FG_LINE}│"
                    else:
                        mid = f"{BG_SURF1}{FG_LINE}│{' ' * (lw - 2)}│"
                    lines.append(f"{BG_INK}{FG_RED}{BOLD}{left}{RST}{mid}{RST}{BG_INK}{FG_RED}{BOLD}{right}{RST}")
                else:
                    row_s = "".join(opart_cell_symbol(cov[r, c], depth[r, c], angle[r, c]) for c in range(cols))
                    lines.append(f"{BG_INK}{FG_RED}{BOLD}{row_s}{RST}")

            cur = f"{FG_RED}█" if st["cursor_on"] else " "
            bar = f"{BG_SURF1} {FG_TEXT}60/40  {FG_RED}▓▓░░▓▓░░{FG_TEXT3}{STATUS_CAPTION.center(max(20, cols - 32))}{FG_RED_TXT}@aekasota {cur} {RST}"
            lines.append(bar)
            sys.stdout.write("\x1b[H" + "\n".join(lines))
            sys.stdout.flush()
            frame += 1
            dt = time.perf_counter() - t0
            time.sleep(max(0.0, 0.055 - dt))
    except KeyboardInterrupt:
        pass
    finally:
        sys.stdout.write("\x1b[?25h\x1b[?1049l\x1b[0m")
        sys.stdout.flush()


def main() -> int:
    parser = argparse.ArgumentParser(description="hyak Op-Art ASCII Linux Terminal Renderer")
    parser.add_argument("--live", action="store_true", help="Run live in a Truecolor Linux terminal")
    parser.add_argument("--preview", action="store_true", help="Render diagnostic PNG frames")
    parser.add_argument("--frames", type=int, default=120, help="Total frames in seamless loop")
    parser.add_argument("--fps", type=int, default=20, help="Playback frames per second")
    parser.add_argument("--out", type=Path, default=Path(__file__).resolve().parent / "assets" / "hyak-terminal.webp")
    args = parser.parse_args()

    if args.live:
        run_live()
        return 0
    if args.preview:
        pdir = Path(r"C:\Users\leo\.gemini\antigravity\brain\c4e90d84-12e7-4b6a-9108-e5757bcb04f2\scratch\preview")
        pdir.mkdir(parents=True, exist_ok=True)
        render_animation(args.out, total_frames=args.frames, fps=args.fps, preview_frames=[0, 31, 63, 80], preview_dir=pdir)
        return 0
    render_animation(args.out, total_frames=args.frames, fps=args.fps)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
