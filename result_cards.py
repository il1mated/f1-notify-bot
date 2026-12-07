import re
from functools import lru_cache
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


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
    font = ImageFont.truetype(Path(__file__).with_name("assets") / f"{family}.ttf", size)
    font.set_variation_by_axes([weight])
    return font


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
