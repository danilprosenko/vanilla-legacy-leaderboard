"""Рендер трёх лидербордов VANILLA LEGACY (спокойный тёмно-зелёный стиль)."""

from __future__ import annotations

import argparse
import json
import math
import random
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

W, H = 965, 800

BASE_DIR = Path(__file__).resolve().parent
FONT_DIR = BASE_DIR / "fonts"
BUNDLED_FONT = FONT_DIR / "NotoSans-BoldItalic.ttf"
FONT_BLACK_ITALIC = str(BUNDLED_FONT) if BUNDLED_FONT.is_file() else r"C:\Windows\Fonts\seguibli.ttf"

WHITE = (246, 250, 247, 255)
MINT = (160, 235, 195, 255)
DARK = (6, 16, 14, 255)


def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def make_background(seed: int = 17) -> Image.Image:
    random.seed(seed)

    base = Image.new("RGB", (W, H))
    draw = ImageDraw.Draw(base)
    top, mid, bottom = (5, 14, 14), (16, 46, 38), (3, 9, 8)
    for y in range(H):
        t = y / (H - 1)
        if t < 0.5:
            color = lerp(top, mid, t / 0.5)
        else:
            color = lerp(mid, bottom, (t - 0.5) / 0.5)
        draw.line([(0, y), (W, y)], fill=color)

    # Мягкое изумрудное свечение.
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse([W * 0.12, -H * 0.25, W * 0.88, H * 0.95], fill=(45, 155, 115, 42))
    glow = glow.filter(ImageFilter.GaussianBlur(130))
    base = Image.alpha_composite(base.convert("RGBA"), glow)

    # Диагональные световые полосы.
    beams = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    bd = ImageDraw.Draw(beams)
    for x in (-200, 220, 650):
        bd.polygon(
            [(x, -50), (x + 180, -50), (x + 520, H + 50), (x + 340, H + 50)],
            fill=(100, 210, 165, 12),
        )
    beams = beams.filter(ImageFilter.GaussianBlur(40))
    base = Image.alpha_composite(base, beams)

    # Тонкие контурные линии (топография).
    contours = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    cd = ImageDraw.Draw(contours)
    for index in range(9):
        base_y = 90 + index * 82
        amplitude = 10 + index * 2
        phase = random.uniform(0, 6.28)
        frequency = random.uniform(0.006, 0.012)
        points = []
        for x in range(-10, W + 20, 14):
            y = base_y + amplitude * math.sin(x * frequency + phase)
            points.append((x, y))
        cd.line(points, fill=(90, 175, 135, 24), width=1)
    contours = contours.filter(ImageFilter.GaussianBlur(0.8))
    base = Image.alpha_composite(base, contours)

    # Лёгкое зерно.
    grain = Image.effect_noise((W, H), 16).convert("RGBA")
    grain.putalpha(12)
    base = Image.alpha_composite(base, grain)

    # Виньетка.
    mask = Image.new("L", (W, H), 0)
    ImageDraw.Draw(mask).ellipse([-W * 0.2, -H * 0.2, W * 1.2, H * 1.2], fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(160))
    dark = Image.new("RGBA", (W, H), (2, 7, 6, 255))
    dark.putalpha(ImageOps.invert(mask).point(lambda v: int(v * 0.55)))
    base = Image.alpha_composite(base, dark)

    return base.convert("RGB")


def load_font(path: str, size: int) -> ImageFont.FreeTypeFont:
    candidates = [
        path,
        str(FONT_DIR / "NotoSans-BoldItalic.ttf"),
        str(FONT_DIR / "NotoSans-Bold.ttf"),
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-BoldOblique.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-BoldItalic.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
    ]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            try:
                return ImageFont.truetype(candidate, size)
            except OSError:
                continue
    raise RuntimeError(
        "Не найден TTF-шрифт с кириллицей. Положи fonts/NotoSans-BoldItalic.ttf "
        "рядом с render_leaderboards.py или установи fonts-dejavu-core."
    )


def text_width(font: ImageFont.FreeTypeFont, text: str) -> int:
    return int(font.getlength(text))


def draw_glow_text(
    image: Image.Image,
    xy,
    text: str,
    font: ImageFont.FreeTypeFont,
    fill=WHITE,
    anchor="mm",
    glow_color=(90, 220, 165),
    glow_radius=11,
    shadow=True,
) -> None:
    glow = Image.new("RGBA", image.size, (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.text(xy, text, font=font, fill=glow_color + (255,), anchor=anchor)
    glow = glow.filter(ImageFilter.GaussianBlur(glow_radius))
    image.alpha_composite(glow)

    draw = ImageDraw.Draw(image)
    if shadow:
        draw.text(
            (xy[0] + 3, xy[1] + 4),
            text,
            font=font,
            fill=(2, 10, 8, 230),
            anchor=anchor,
            stroke_width=2,
            stroke_fill=(2, 10, 8, 230),
        )
    draw.text(
        xy,
        text,
        font=font,
        fill=fill,
        anchor=anchor,
        stroke_width=2,
        stroke_fill=(8, 30, 24, 255),
    )


def crown_palette(rank: int):
    if rank == 1:
        return (255, 206, 84, 255), (120, 80, 10, 255), (255, 238, 170, 255)
    if rank == 2:
        return (225, 230, 240, 255), (95, 100, 115, 255), (255, 255, 255, 255)
    return (208, 130, 58, 255), (90, 50, 20, 255), (245, 185, 125, 255)


def draw_crown(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    rank: int,
    width: int = 30,
    height: int = 22,
) -> None:
    fill, outline, highlight = crown_palette(rank)
    left = cx - width / 2
    right = cx + width / 2
    top = cy - height / 2
    bottom = cy + height / 2
    points = [
        (left, bottom),
        (left, top + height * 0.25),
        (left + width * 0.25, bottom - height * 0.2),
        (cx, top),
        (right - width * 0.25, bottom - height * 0.2),
        (right, top + height * 0.25),
        (right, bottom),
    ]
    draw.polygon(points, fill=fill, outline=outline)
    draw.line(points + [points[0]], fill=highlight, width=1)


def format_playtime(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, rem = divmod(total, 3600)
    minutes = rem // 60
    if hours:
        return f"{hours} ч {minutes:02d} м"
    return f"{minutes} м"


def format_distance(meters: float) -> str:
    return f"{max(0, int(round(meters)))} м"


def top_items(items: list[dict], key: str, limit: int = 10) -> list[dict]:
    return sorted(items or [], key=lambda item: float(item.get(key, 0) or 0), reverse=True)[:limit]


def render_metric(background: Image.Image, stats: dict, metric: str, out_path: Path) -> None:
    image = background.copy().convert("RGBA")
    draw = ImageDraw.Draw(image)

    season = str(stats.get("season") or "1")
    updated_raw = str(stats.get("updated") or "")
    try:
        updated = datetime.fromisoformat(updated_raw.replace("Z", "+00:00"))
        updated_text = updated.strftime("%d.%m.%Y %H:%M")
    except ValueError:
        updated_text = ""

    if metric == "playtime":
        subtitle = "ВРЕМЯ НА СЕРВЕРЕ"
        value_header = "ВРЕМЯ"
        items = top_items(stats.get("playtime", []), "seconds")
        value_fn = lambda item: format_playtime(item.get("seconds", 0))
    elif metric == "kills":
        subtitle = "УБИЙСТВА ИГРОКОВ"
        value_header = "УБИЙСТВА"
        items = top_items(stats.get("kills", []), "kills")
        value_fn = lambda item: str(int(item.get("kills", 0) or 0))
    else:
        subtitle = "ДАЛЬНОСТЬ УБИЙСТВА"
        value_header = "ДАЛЬНОСТЬ"
        items = top_items(stats.get("distance", []), "meters")
        value_fn = lambda item: format_distance(item.get("meters", 0))

    # Заголовок без слова LEADERBOARD.
    title_font = load_font(FONT_BLACK_ITALIC, 64)
    subtitle_font = load_font(FONT_BLACK_ITALIC, 34)

    title = "VANILLA LEGACY"
    while text_width(title_font, title) > 880 and title_font.size > 34:
        title_font = load_font(FONT_BLACK_ITALIC, title_font.size - 2)

    draw_glow_text(image, (W / 2, 64), title, title_font, fill=WHITE)
    draw_glow_text(
        image,
        (W / 2, 142),
        subtitle,
        subtitle_font,
        fill=MINT,
        glow_color=(70, 190, 140),
        glow_radius=7,
        shadow=False,
    )

    # Геометрия таблицы.
    left, right = 35, 930
    rank_right = 120
    nick_right = 700
    header_top, header_bottom = 188, 242
    row_top = 248
    row_h = 46

    panel = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    pd = ImageDraw.Draw(panel)
    pd.rounded_rectangle([22, 178, 943, 716], radius=8, fill=(4, 16, 13, 135))
    pd.rectangle([left, header_top, right, header_bottom], fill=(6, 26, 21, 175))
    image.alpha_composite(panel)
    draw = ImageDraw.Draw(image)

    table = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    td = ImageDraw.Draw(table)

    line_color = (175, 230, 200, 145)
    td.line([(left, header_top), (right, header_top)], fill=line_color, width=2)
    td.line([(left, header_bottom), (right, header_bottom)], fill=line_color, width=2)
    td.line([(rank_right, header_top), (rank_right, header_bottom + row_h * 10)], fill=line_color, width=1)
    td.line([(nick_right, header_top), (nick_right, header_bottom + row_h * 10)], fill=line_color, width=1)
    td.line([(left, header_top), (left, header_bottom + row_h * 10)], fill=(175, 230, 200, 90), width=1)
    td.line([(right, header_top), (right, header_bottom + row_h * 10)], fill=(175, 230, 200, 90), width=1)

    for index in range(10):
        y = row_top + index * row_h
        fill_alpha = 120 if index % 2 == 0 else 92
        td.rounded_rectangle(
            [rank_right + 1, y + 2, right - 1, y + 40],
            radius=3,
            fill=(205, 245, 220, fill_alpha),
            outline=(205, 245, 220, 85),
            width=1,
        )

    image.alpha_composite(table)
    draw = ImageDraw.Draw(image)

    # Шапка.
    header_font = load_font(FONT_BLACK_ITALIC, 29)
    draw.text(
        ((rank_right + nick_right) / 2, (header_top + header_bottom) / 2),
        "NICKNAME",
        font=header_font,
        fill=WHITE,
        anchor="mm",
        stroke_width=2,
        stroke_fill=(4, 18, 14, 220),
    )
    draw.text(
        ((nick_right + right) / 2, (header_top + header_bottom) / 2),
        value_header,
        font=header_font,
        fill=WHITE,
        anchor="mm",
        stroke_width=2,
        stroke_fill=(4, 18, 14, 220),
    )

    name_font_base = load_font(FONT_BLACK_ITALIC, 29)
    value_font_base = load_font(FONT_BLACK_ITALIC, 30)
    rank_font = load_font(FONT_BLACK_ITALIC, 27)

    for index in range(10):
        y = row_top + index * row_h
        center_y = y + 21
        rank = index + 1

        if index < len(items):
            item = items[index]
            name = str(item.get("name") or "—")
            value = value_fn(item)
        else:
            name, value = "—", "—"

        if rank <= 3:
            draw_crown(draw, 58, center_y - 1, rank)
            draw.text(
                (88, center_y),
                str(rank),
                font=rank_font,
                fill=WHITE,
                anchor="mm",
                stroke_width=2,
                stroke_fill=(4, 18, 14, 220),
            )
        else:
            draw.text(
                (78, center_y),
                str(rank),
                font=rank_font,
                fill=(220, 240, 230, 255),
                anchor="mm",
                stroke_width=2,
                stroke_fill=(4, 18, 14, 220),
            )

        font = name_font_base
        while text_width(font, name) > 540 and font.size > 18:
            font = load_font(FONT_BLACK_ITALIC, font.size - 1)
        draw.text(
            ((rank_right + nick_right) / 2, center_y),
            name,
            font=font,
            fill=WHITE,
            anchor="mm",
            stroke_width=2,
            stroke_fill=(4, 18, 14, 220),
        )

        value_font = value_font_base
        while text_width(value_font, value) > 180 and value_font.size > 20:
            value_font = load_font(FONT_BLACK_ITALIC, value_font.size - 1)
        draw.text(
            ((nick_right + right) / 2, center_y),
            value,
            font=value_font,
            fill=WHITE,
            anchor="mm",
            stroke_width=2,
            stroke_fill=(4, 18, 14, 220),
        )

    # Футер.
    footer_bg = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(footer_bg).rectangle([0, 716, W, H], fill=(2, 10, 8, 120))
    image.alpha_composite(footer_bg)
    draw = ImageDraw.Draw(image)

    footer_font = load_font(FONT_BLACK_ITALIC, 18)
    if updated_text:
        draw.text(
            (left, 774),
            f"ОБНОВЛЕНО: {updated_text}",
            font=footer_font,
            fill=(170, 220, 195, 220),
            anchor="lm",
        )
    draw.text(
        (right, 774),
        f"СЕЗОН {season}",
        font=footer_font,
        fill=(190, 235, 210, 230),
        anchor="rm",
    )

    image.convert("RGB").save(out_path, "PNG")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--stats", default="stats_example.json")
    parser.add_argument("--out", default="out")
    args = parser.parse_args()

    base = Path(__file__).resolve().parent
    stats_path = (base / args.stats).resolve() if not Path(args.stats).is_absolute() else Path(args.stats)
    out_dir = (base / args.out).resolve() if not Path(args.out).is_absolute() else Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    stats = json.loads(stats_path.read_text(encoding="utf-8"))
    background = make_background()

    for metric, filename in (
        ("playtime", "leaderboard_playtime.png"),
        ("kills", "leaderboard_kills.png"),
        ("distance", "leaderboard_distance.png"),
    ):
        render_metric(background, stats, metric, out_dir / filename)
        print(f"OK: {out_dir / filename}")


if __name__ == "__main__":
    main()
