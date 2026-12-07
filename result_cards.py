import re
import json
from functools import lru_cache
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ASSETS = Path(__file__).with_name("assets")


def format_card_time(timing: str) -> str:
    laps = re.fullmatch(r"\+(\d+) Laps?", timing)
    if laps:
        return f"+{laps[1]} кр."
    return {
        "Did not finish": "Сход",
        "DNF": "Сход",
        "Did not start": "Не стартовал",
        "DNS": "Не стартовал",
        "Disqualified": "Дисквалификация",
        "DSQ": "Дисквалификация",
        "Finished": "Финишировал",
        "Not classified": "Не классифицирован",
    }.get(timing, timing)


@lru_cache(maxsize=48)
def card_font(size: int, weight: int, mono: bool) -> ImageFont.FreeTypeFont:
    family = "GeistMono" if mono else "Geist"
    font = ImageFont.truetype(ASSETS / f"{family}.ttf", size)
    font.set_variation_by_axes([weight])
    return font


@lru_cache(maxsize=1)
def circuit_outlines():
    # Source: bacinger/f1-circuits (MIT). Coordinates projected to local metres.
    return json.loads((ASSETS / "circuit-outlines.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=32)
def render_race_cover(circuit_id, grand_prix, circuit_name, season, round_number, race_time):
    points = circuit_outlines().get(circuit_id)
    if not points:
        return None

    image = Image.new("RGB", (960, 720), "#ffffff")
    draw = ImageDraw.Draw(image)
    ink = "#111111"
    muted = "#4a4a4a"
    title_size = 62
    while draw.textlength(grand_prix, font=card_font(title_size, 600, False)) > 884:
        title_size -= 2
        if title_size < 24:
            return None
    draw.text((38, 65), grand_prix, font=card_font(title_size, 600, False), fill=ink, anchor="lm")
    draw.text((38, 122), circuit_name, font=card_font(29, 400, False), fill=muted, anchor="lm")

    draw.rounded_rectangle((38, 166, 922, 585), radius=12, outline="#c8c8c8")
    xs, ys = zip(*points)
    x_span, y_span = max(xs) - min(xs), max(ys) - min(ys)
    scale = min(742 / max(x_span, 1), 329 / max(y_span, 1))
    x_center = (min(xs) + max(xs)) / 2
    y_center = (min(ys) + max(ys)) / 2
    track = [(480 + (x - x_center) * scale, 375 + (y - y_center) * scale) for x, y in points]
    draw.line([*track, track[0]], fill=ink, width=10, joint="curve")

    draw.text((38, 623), "Старт гонки", font=card_font(23, 400, False), fill=muted, anchor="lm")
    draw.text((38, 664), race_time, font=card_font(31, 600, False), fill=ink, anchor="lm")
    draw.text(
        (922, 664), f"{season} / Этап {round_number:02}",
        font=card_font(25, 400, False), fill=muted, anchor="rm",
    )
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


@lru_cache(maxsize=32)
def render_result_card(
    grand_prix: str,
    season: int,
    round_number: int,
    qualifying: bool,
    rows: tuple[tuple[str, str, str, str], ...],
) -> bytes:
    width = 960
    inset = 38
    table_top = 168
    header_height = 50
    row_height = 70
    table_bottom = table_top + header_height + row_height * len(rows)
    image = Image.new("RGB", (width, table_bottom + inset), "#ffffff")
    draw = ImageDraw.Draw(image)
    ink = "#111111"
    muted = "#4a4a4a"
    border = "#c8c8c8"

    def label(x, y, value, size, color, width, *, right=False, weight=400, mono=False):
        while True:
            font = card_font(size, weight, mono)
            if draw.textlength(value, font=font) <= width or size <= 20:
                break
            size -= 2
        if draw.textlength(value, font=font) > width:
            while value and draw.textlength(value + "…", font=font) > width:
                value = value[:-1]
            value += "…"
        draw.text(
            (x, y), value, font=font, fill=color,
            anchor="rm" if right else "lm",
        )

    session = "Квалификация" if qualifying else "Результаты гонки"
    label(inset, 67, session, 66, ink, width - 2 * inset, weight=600)
    label(inset, 122, grand_prix, 32, muted, 578)
    label(width - inset, 122, f"{season} / Этап {round_number:02}", 24, muted, 270, right=True)

    table_right = width - inset
    draw.rounded_rectangle(
        (inset, table_top, table_right, table_bottom),
        radius=12, outline=border,
    )
    driver_x = 130
    time_x = table_right - 22
    header_y = table_top + header_height // 2
    label(51, header_y, "Место", 23, muted, 73, weight=500)
    label(driver_x, header_y, "Пилот", 23, muted, 480, weight=500)
    label(time_x, header_y, "Время круга" if qualifying else "Время / отставание", 23, muted, 280, right=True, weight=500)

    for index, (position, driver, team, timing) in enumerate(rows):
        y = table_top + header_height + index * row_height
        center = y + row_height // 2
        draw.line((inset + 1, y, table_right - 1, y), fill=border)
        if position == "1":
            draw.rounded_rectangle((55, center - 17, 97, center + 17), radius=7, fill=ink)
        label(84, center, position, 25, "#ffffff" if position == "1" else muted, 48, right=True, mono=True)
        label(driver_x, y + (23 if team else row_height // 2), driver, 32, ink, 480, weight=600)
        if team:
            label(driver_x, y + 50, team, 23, muted, 480)
        display_time = format_card_time(timing) or "—"
        label(time_x, center, display_time, 28, ink, 256, right=True, mono=display_time.isascii())

    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()
