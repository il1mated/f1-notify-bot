import json
import math
import re
from functools import lru_cache
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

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


@lru_cache(maxsize=1)
def circuit_markings_2026():
    # MultiViewer lap positions and corner data. Madring and Sepang use FIA
    # reference maps matched to the public outlines from bacinger/f1-circuits.
    return json.loads((ASSETS / "circuit-markings-2026.json").read_text(encoding="utf-8"))


def draw_track_markings(image, track, turns):
    draw = ImageDraw.Draw(image)
    occupied = Image.new("L", image.size)
    mask = ImageDraw.Draw(occupied)
    mask.line([*track, track[0]], fill=255, width=15, joint="curve")
    x, y = track[0]
    ahead = next((point for point in track[1:] if math.dist((x, y), point) >= 24), None)
    if ahead:
        dx, dy = ahead[0] - x, ahead[1] - y
        length = math.hypot(dx, dy)
        ux, uy = dx / length, dy / length
        nx, ny = -uy, ux

        def offset(forward, sideways):
            return x + forward * ux + sideways * nx, y + forward * uy + sideways * ny

        # Six alternating squares straddle the start line.
        for row in range(2):
            for col in range(3):
                a, b = -6 + row * 6, -9 + col * 6
                corners = [offset(a, b), offset(a + 6, b), offset(a + 6, b + 6), offset(a, b + 6)]
                draw.polygon(corners, fill="#111111" if (row + col) % 2 else "#ffffff")
        draw.polygon([offset(-6, -9), offset(6, -9), offset(6, 9), offset(-6, 9)], outline="#111111")

        # Put the arrow beside the start straight so it does not cover the line.
        side = 1 if nx * (x - 480) + ny * (y - 375) >= 0 else -1
        arrow = [offset(6, side * 20), offset(34, side * 20)]
        head = [offset(23, side * 20 - 7), arrow[1], offset(23, side * 20 + 7)]
        draw.line(arrow, fill="#111111", width=3)
        draw.line(head, fill="#111111", width=3, joint="curve")
        mask.line(arrow, fill=255, width=22)
        mask.line(head, fill=255, width=12)

    for number, (x, y) in turns.items():
        directions = [
            (math.cos(i * math.pi / 4), math.sin(i * math.pi / 4))
            for i in range(8)
        ]
        directions.sort(key=lambda direction: direction[0] * (x - 480) + direction[1] * (y - 375), reverse=True)
        candidates = ((distance, dx, dy) for distance in (34, 48, 62) for dx, dy in directions)
        for distance, dx, dy in candidates:
            cx, cy = round(x + dx * distance), round(y + dy * distance)
            box = (cx - 17, cy - 17, cx + 18, cy + 18)
            if box[0] < 46 or box[1] < 174 or box[2] > 914 or box[3] > 577:
                continue
            if occupied.crop(box).getbbox():
                continue
            draw.line([(x, y), (cx, cy)], fill="#777777", width=1)
            draw.ellipse(box, fill="#ffffff", outline="#818181", width=1)
            draw.text((cx, cy), number, font=card_font(21, 600, True), fill="#111111", anchor="mm")
            mask.rectangle((box[0] - 5, box[1] - 5, box[2] + 5, box[3] + 5), fill=255)
            break


@lru_cache(maxsize=32)
def render_race_cover(circuit_id, grand_prix, circuit_name, season, round_number, race_time, menu_label=""):
    markings = circuit_markings_2026().get(circuit_id) if season == 2026 else None
    points = markings["points"] if markings else circuit_outlines().get(circuit_id)
    if not points:
        if menu_label:
            return render_summary_cover(f"Формула 1 · {season}", grand_prix, race_time)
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
    subtitle = f"{menu_label} · {circuit_name}" if menu_label else circuit_name
    draw.text((38, 122), subtitle, font=card_font(29, 400, False), fill=muted, anchor="lm")

    draw.rounded_rectangle((38, 166, 922, 585), radius=12, outline="#c8c8c8")
    xs, ys = zip(*points)
    sideways = bool(markings) and max(ys) - min(ys) > 1.25 * (max(xs) - min(xs))
    if sideways:
        xs, ys = ys, tuple(-x for x in xs)
    x_span, y_span = max(xs) - min(xs), max(ys) - min(ys)
    scale = min(742 / max(x_span, 1), 329 / max(y_span, 1))
    x_center = (min(xs) + max(xs)) / 2
    y_center = (min(ys) + max(ys)) / 2
    def project(point):
        x, y = point
        if sideways:
            x, y = y, -x
        return 480 + (x - x_center) * scale, 375 + (y - y_center) * scale

    track = [project(point) for point in points]
    draw.line([*track, track[0]], fill=ink, width=10, joint="curve")
    if markings:
        draw_track_markings(image, track, {number: project(point) for number, point in markings["turns"].items()})

    draw.text((38, 623), "Старт гонки", font=card_font(23, 400, False), fill=muted, anchor="lm")
    draw.text((38, 664), race_time, font=card_font(31, 600, False), fill=ink, anchor="lm")
    draw.text(
        (922, 664), f"{season} / Этап {round_number:02}",
        font=card_font(25, 400, False), fill=muted, anchor="rm",
    )
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


@lru_cache(maxsize=16)
def render_summary_cover(title: str, status: str, detail: str, active: bool = False) -> bytes:
    image = Image.new("RGB", (960, 335), "#ffffff")
    draw = ImageDraw.Draw(image)
    ink = "#111111"
    draw.text((38, 67), title, font=card_font(56, 600, False), fill=ink, anchor="lm")
    draw.rounded_rectangle((38, 130, 922, 296), radius=12, outline="#c8c8c8")
    draw.rounded_rectangle(
        (66, 163, 128, 225), radius=12, fill=ink if active else "#ffffff", outline=ink, width=2,
    )
    if active:
        draw.line([(82, 196), (93, 207), (114, 181)], fill="#ffffff", width=4, joint="curve")
    else:
        draw.line((84, 194, 110, 194), fill=ink, width=3)
    font = card_font(40, 600, False)
    if draw.textlength(status, font=font) > 716:
        font = card_font(30, 600, False)
    draw.text((153, 194), status, font=font, fill=ink, anchor="lm")
    if detail:
        draw.text((153, 250), detail, font=card_font(27, 400, False), fill="#4a4a4a", anchor="lm")
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


@lru_cache(maxsize=1)
def render_help_cover() -> bytes:
    image = Image.new("RGB", (960, 570), "#ffffff")
    draw = ImageDraw.Draw(image)
    ink = "#111111"
    muted = "#4a4a4a"
    border = "#c8c8c8"
    draw.text((38, 66), "О боте", font=card_font(66, 600, False), fill=ink, anchor="lm")
    draw.text(
        (38, 132), "Бот присылает уведомления о сессиях Формулы 1.",
        font=card_font(31, 400, False), fill=muted, anchor="lm",
    )
    draw.text((38, 224), "Разработчики", font=card_font(36, 600, False), fill=ink, anchor="lm")
    draw.line((38, 262, 922, 262), fill=border)

    mask = Image.new("L", (172, 172))
    ImageDraw.Draw(mask).ellipse((0, 0, 171, 171), fill=255)
    profiles = [(258, "Ilimated", "il1mated"), (702, "krunpy", "krunpy0")]
    for x, nickname, login in profiles:
        with Image.open(ASSETS / f"github-{login}.png") as source:
            avatar = ImageOps.fit(source.convert("RGB"), mask.size)
        image.paste(avatar, (x - 86, 296), mask)
        draw.ellipse((x - 86, 296, x + 85, 467), outline=border)
        draw.text((x, 511), nickname, font=card_font(32, 600, False), fill=ink, anchor="mm")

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
