import json
import math
import re
from functools import lru_cache
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

ASSETS = Path(__file__).with_name("assets")

WIDTH = 1080
BACKGROUND = (26, 26, 36)
PANEL = (205, 205, 205)
PANEL_TEXT = (28, 28, 38)
TEXT = (255, 255, 255)
MUTED = (150, 150, 162)
RED = (225, 6, 0)
TABLE_LEFT = 25
TABLE_RIGHT = 1046
STRIP_HEIGHT = 36
ROW_HEIGHT = 51
BOTTOM_MARGIN = 42

CYRILLIC = re.compile(r"[\u0400-\u04ff]")
LAP_TIME = re.compile(r"(?:(\d+):)?(\d+(?:\.\d+)?)")

# Ergast/Jolpica constructorId -> assets/teams/<id>.png. Names are matched as a
# fallback so older cached results without constructorId still get a logo.
TEAM_KEYWORDS = (
    ("racing bulls", "rb"), ("alphatauri", "rb"), ("toro rosso", "rb"), ("visa cash app", "rb"),
    ("red bull", "red_bull"), ("mclaren", "mclaren"), ("mercedes", "mercedes"),
    ("ferrari", "ferrari"), ("aston", "aston_martin"), ("sauber", "sauber"),
    ("alfa romeo", "sauber"), ("audi", "audi"), ("haas", "haas"), ("williams", "williams"),
    ("alpine", "alpine"), ("cadillac", "cadillac"), (r"\brb\b", "rb"),
)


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


def lap_seconds(lap: str) -> float | None:
    match = LAP_TIME.fullmatch(lap.strip()) if lap else None
    if not match:
        return None
    return int(match[1] or 0) * 60 + float(match[2])


def gap_to_pole(lap: str, pole: str) -> str:
    seconds, pole_seconds = lap_seconds(lap), lap_seconds(pole)
    if seconds is None or pole_seconds is None:
        return lap
    return f"+{max(seconds - pole_seconds, 0):.3f}"


@lru_cache(maxsize=96)
def card_font(size: int, weight: int, cyrillic: bool = False, italic: bool = False, width: int = 125):
    # Saira Expanded is the closest open font to the F1 typeface; it has no
    # Cyrillic, so Russian strings use Montserrat with the same weights.
    family = "Montserrat" if cyrillic else "Saira"
    font = ImageFont.truetype(ASSETS / f"{family}{'-Italic' if italic else ''}.ttf", size)
    values = []
    for axis in font.get_variation_axes():
        name = axis["name"].decode() if isinstance(axis["name"], bytes) else axis["name"]
        value = width if name.lower().startswith("width") else weight
        values.append(min(max(value, axis["minimum"]), axis["maximum"]))
    font.set_variation_by_axes(values)
    return font


def fit_font(draw, value, size, weight, max_width=None, *, italic=False, width=125, min_size=14):
    cyrillic = bool(CYRILLIC.search(value))
    # Montserrat is optically larger than Saira at the same point size.
    size = round(size * 0.86) if cyrillic else size
    font = card_font(size, weight, cyrillic, italic, width)
    while max_width and draw.textlength(value, font=font) > max_width and size > min_size:
        size -= 1
        font = card_font(size, weight, cyrillic, italic, width)
    return font


def text(draw, xy, value, size, weight, fill, anchor="ls", max_width=None, *, italic=False, width=125):
    font = fit_font(draw, value, size, weight, max_width, italic=italic, width=width)
    if max_width and draw.textlength(value, font=font) > max_width:
        while value and draw.textlength(value + "…", font=font) > max_width:
            value = value[:-1]
        value += "…"
    draw.text(xy, value, font=font, fill=fill, anchor=anchor)
    return draw.textlength(value, font=font)


@lru_cache(maxsize=1)
def circuit_outlines():
    # Source: bacinger/f1-circuits (MIT). Coordinates projected to local metres.
    return json.loads((ASSETS / "circuit-outlines.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def circuit_markings_2026():
    # MultiViewer lap positions and corner data. Madring and Sepang use FIA
    # reference maps matched to the public outlines from bacinger/f1-circuits.
    return json.loads((ASSETS / "circuit-markings-2026.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def f1_logo():
    with Image.open(ASSETS / "f1-logo.png") as source:
        logo = source.convert("RGBA")
    return logo.resize((round(logo.width * 54 / logo.height), 54), Image.LANCZOS)


@lru_cache(maxsize=32)
def team_logo(team: str):
    key = team.strip().lower()
    if not (ASSETS / "teams" / f"{key}.png").is_file():
        key = next((logo for word, logo in TEAM_KEYWORDS if re.search(word, key)), "")
    path = ASSETS / "teams" / f"{key}.png"
    if not key or not path.is_file():
        return None
    with Image.open(path) as source:
        logo = source.convert("RGBA")
    # Equalise visual weight: wide marks get wider, tall crests stay compact.
    scale = min(32 / math.sqrt(logo.width * logo.height), 54 / logo.width, 36 / logo.height)
    return logo.resize((round(logo.width * scale), round(logo.height * scale)), Image.LANCZOS)


@lru_cache(maxsize=8)
def card_background(height: int) -> Image.Image:
    scale = 2
    w, h = WIDTH * scale, height * scale
    image = Image.new("RGB", (w, h), BACKGROUND)

    # Red halftone dots fading out of the top-right and bottom-left corners.
    dots = Image.new("RGBA", (w, h))
    draw = ImageDraw.Draw(dots)
    step = 16
    corners = ((WIDTH + 40, -20, 540), (-40, height + 30, min(460, 120 + height // 3)))
    for row in range(height // step + 2):
        for col in range(WIDTH // step + 2):
            x, y = col * step + 6, row * step + 6
            strength = max(max(0.0, 1 - math.dist((x, y), (cx, cy)) / radius) for cx, cy, radius in corners)
            if strength <= 0:
                continue
            noise = ((col * 73856093) ^ (row * 19349663)) % 1000 / 1000
            strength *= 0.55 + 0.45 * noise
            if strength < 0.06:
                continue
            r = (1.0 + 1.8 * strength) * scale
            alpha = round(40 + 190 * min(strength * 1.3, 1))
            draw.ellipse((x * scale - r, y * scale - r, x * scale + r, y * scale + r), fill=(200, 16, 22, alpha))
    image.paste(dots, (0, 0), dots)

    # Diagonal speed panels on top of the dots.
    panels = Image.new("RGBA", (w, h))
    draw = ImageDraw.Draw(panels)
    slope = 1.25

    def band(start, end, fill):
        x0, x1 = -400, WIDTH + 400
        points = [(x0, start - slope * x0), (x1, start - slope * x1), (x1, end - slope * x1), (x0, end - slope * x0)]
        draw.polygon([(x * scale, y * scale) for x, y in points], fill=fill)

    for start, end, fill in (
        (380, 520, (0, 0, 0, 46)),
        (780, 1120, (255, 255, 255, 8)),
        (1180, 1260, (0, 0, 0, 40)),
        (1420, 1700, (255, 255, 255, 10)),
        (1760, 1840, (0, 0, 0, 46)),
        (1980, 2420, (255, 255, 255, 8)),
        (height + 380, height + 560, (255, 255, 255, 7)),
    ):
        band(start, end, fill)
    image.paste(panels, (0, 0), panels)
    return image.resize((WIDTH, height), Image.LANCZOS)


def new_card(height):
    image = card_background(height).copy()
    return image, ImageDraw.Draw(image)


def draw_header(image, draw, title, subtitle=""):
    logo = f1_logo()
    image.paste(logo, ((WIDTH - logo.width) // 2, 58), logo)
    text(draw, (WIDTH // 2, 172), title.upper(), 54, 800, TEXT, "ms", 1010)
    if subtitle:
        text(draw, (WIDTH // 2, 228), subtitle.upper(), 49, 320, TEXT, "ms", 1010)


def draw_strip(draw, top, labels):
    draw.rectangle((TABLE_LEFT, top - 4, TABLE_RIGHT, top - 1), fill=RED)
    draw.rectangle((TABLE_LEFT, top, TABLE_RIGHT, top + STRIP_HEIGHT - 1), fill=PANEL)
    for x, label, anchor in labels:
        text(draw, (x, top + 26), label.upper(), 21, 420, PANEL_TEXT, anchor, italic=True)
    return top + STRIP_HEIGHT


def png(image):
    output = BytesIO()
    image.save(output, format="PNG", optimize=True)
    return output.getvalue()


def draw_track_markings(image, track, turns, center, bounds):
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
                draw.polygon(corners, fill=BACKGROUND if (row + col) % 2 else TEXT)
        draw.polygon([offset(-6, -9), offset(6, -9), offset(6, 9), offset(-6, 9)], outline=BACKGROUND)

        # Put the arrow beside the start straight so it does not cover the line.
        side = 1 if nx * (x - center[0]) + ny * (y - center[1]) >= 0 else -1
        arrow = [offset(6, side * 20), offset(34, side * 20)]
        head = [offset(23, side * 20 - 7), arrow[1], offset(23, side * 20 + 7)]
        draw.line(arrow, fill=RED, width=3)
        draw.line(head, fill=RED, width=3, joint="curve")
        mask.line(arrow, fill=255, width=22)
        mask.line(head, fill=255, width=12)

    for number, (x, y) in turns.items():
        directions = [
            (math.cos(i * math.pi / 4), math.sin(i * math.pi / 4))
            for i in range(8)
        ]
        directions.sort(key=lambda d: d[0] * (x - center[0]) + d[1] * (y - center[1]), reverse=True)
        candidates = ((distance, dx, dy) for distance in (34, 48, 62) for dx, dy in directions)
        for distance, dx, dy in candidates:
            cx, cy = round(x + dx * distance), round(y + dy * distance)
            box = (cx - 17, cy - 17, cx + 18, cy + 18)
            if box[0] < bounds[0] or box[1] < bounds[1] or box[2] > bounds[2] or box[3] > bounds[3]:
                continue
            if occupied.crop(box).getbbox():
                continue
            draw.line([(x, y), (cx, cy)], fill=(120, 120, 132), width=1)
            draw.ellipse(box, fill=PANEL, outline=TEXT, width=1)
            text(draw, (cx, cy), number, 20, 750, PANEL_TEXT, "mm", width=100)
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

    footer_top = 790
    height = footer_top + ROW_HEIGHT + BOTTOM_MARGIN
    image, draw = new_card(height)
    subtitle = f"{menu_label} · {circuit_name}" if menu_label else circuit_name
    draw_header(image, draw, grand_prix, subtitle)
    draw_strip(draw, 252, [
        (50, "Трасса", "ls"),
        (TABLE_RIGHT - 25, f"{season} · Этап {round_number:02}", "rs"),
    ])

    center = (WIDTH // 2, 536)
    xs, ys = zip(*points)
    sideways = bool(markings) and max(ys) - min(ys) > 1.25 * (max(xs) - min(xs))
    if sideways:
        xs, ys = ys, tuple(-x for x in xs)
    x_span, y_span = max(xs) - min(xs), max(ys) - min(ys)
    scale = min(800 / max(x_span, 1), 340 / max(y_span, 1))
    x_center = (min(xs) + max(xs)) / 2
    y_center = (min(ys) + max(ys)) / 2

    def project(point):
        x, y = point
        if sideways:
            x, y = y, -x
        return center[0] + (x - x_center) * scale, center[1] + (y - y_center) * scale

    track = [project(point) for point in points]
    draw.line([*track, track[0]], fill=TEXT, width=10, joint="curve")
    if markings:
        draw_track_markings(
            image, track, {number: project(point) for number, point in markings["turns"].items()},
            center, (40, 300, WIDTH - 40, footer_top - 12),
        )

    draw.rectangle((TABLE_LEFT, footer_top, TABLE_RIGHT, footer_top + ROW_HEIGHT - 1), fill=PANEL)
    middle = footer_top + ROW_HEIGHT // 2
    text(draw, (50, middle), "СТАРТ ГОНКИ", 27, 360, PANEL_TEXT, "lm")
    text(draw, (TABLE_RIGHT - 25, middle), race_time, 30, 800, PANEL_TEXT, "rm", 620)
    return png(image)


def draw_checkbox(draw, x, middle, active):
    box = (x, middle - 16, x + 32, middle + 16)
    if active:
        draw.rectangle(box, fill=RED)
        draw.line([(x + 7, middle), (x + 14, middle + 7), (x + 26, middle - 8)], fill=TEXT, width=4, joint="curve")
    else:
        draw.rectangle(box, outline=PANEL_TEXT, width=3)
        draw.line((x + 9, middle, x + 23, middle), fill=PANEL_TEXT, width=3)


@lru_cache(maxsize=16)
def render_summary_cover(title: str, status: str, detail: str, active: bool = False) -> bytes:
    strip_top = 214
    row_top = strip_top + STRIP_HEIGHT
    height = row_top + ROW_HEIGHT * (2 if detail else 1) + BOTTOM_MARGIN
    image, draw = new_card(height)
    draw_header(image, draw, title)
    draw_strip(draw, strip_top, [(50, "Статус", "ls")])

    draw.rectangle((TABLE_LEFT, row_top, TABLE_RIGHT, row_top + ROW_HEIGHT - 1), fill=PANEL)
    middle = row_top + ROW_HEIGHT // 2
    draw_checkbox(draw, 50, middle, active)
    text(draw, (104, middle), status.upper(), 30, 800, PANEL_TEXT, "lm", TABLE_RIGHT - 129)
    if detail:
        text(draw, (104, middle + ROW_HEIGHT), detail.upper(), 26, 360, TEXT, "lm", TABLE_RIGHT - 129)
    return png(image)


@lru_cache(maxsize=1)
def render_help_cover() -> bytes:
    image, draw = new_card(640)
    draw_header(image, draw, "О боте", "Уведомления о сессиях Формулы 1")
    draw_strip(draw, 252, [(50, "Разработчики", "ls")])

    size = 168
    supersample = 4
    mask = Image.new("L", (size * supersample, size * supersample))
    ImageDraw.Draw(mask).ellipse((0, 0, size * supersample - 1, size * supersample - 1), fill=255)
    mask = mask.resize((size, size), Image.LANCZOS)
    ring = Image.new("L", (size * supersample + 24, size * supersample + 24))
    ImageDraw.Draw(ring).ellipse((0, 0, ring.width - 1, ring.height - 1), fill=255)
    ring = ring.resize((size + 6, size + 6), Image.LANCZOS)

    for x, nickname, login in ((300, "Ilimated", "il1mated"), (780, "krunpy", "krunpy0")):
        with Image.open(ASSETS / f"github-{login}.png") as source:
            avatar = ImageOps.fit(source.convert("RGB"), (size, size))
        image.paste(RED, (x - size // 2 - 3, 324), ring)
        image.paste(avatar, (x - size // 2, 327), mask)
        text(draw, (x, 548), nickname.upper(), 34, 800, TEXT, "ms")
        text(draw, (x, 584), f"github.com/{login}", 22, 360, MUTED, "ms")
    return png(image)


@lru_cache(maxsize=32)
def render_result_card(
    grand_prix: str,
    season: int,
    round_number: int,
    qualifying: bool,
    rows: tuple[tuple[str, str, str, str, str], ...],
) -> bytes:
    rows_top = 252 + STRIP_HEIGHT
    height = rows_top + ROW_HEIGHT * len(rows) + BOTTOM_MARGIN
    image, draw = new_card(height)
    session = "Результаты квалификации" if qualifying else "Результаты гонки"
    draw_header(image, draw, grand_prix, session)

    position_x, driver_x, team_x, time_x = 73, 130, 709, 919
    draw_strip(draw, 252, [
        (driver_x, "Пилот", "ls"),
        (team_x, "Команда", "ms"),
        (time_x, "Отставание" if qualifying else "Время / отрыв", "ms"),
    ])

    for index, (position, given_name, family_name, team, timing) in enumerate(rows):
        top = rows_top + index * ROW_HEIGHT
        middle = top + ROW_HEIGHT // 2
        baseline = middle + 11
        leader = index == 0
        if leader:
            draw.rectangle((TABLE_LEFT, top, TABLE_RIGHT, top + ROW_HEIGHT - 1), fill=PANEL)
        color = PANEL_TEXT if leader else TEXT

        text(draw, (position_x, baseline), position, 30, 800, color, "ms", 56, width=100)
        name_width = 470
        if given_name:
            used = text(draw, (driver_x, baseline), given_name.upper(), 28, 360, color, "ls", 220)
            name_width -= used + 6
        text(draw, (driver_x + 470 - name_width, baseline), family_name.upper(), 29, 800, color, "ls", name_width)

        logo = team_logo(team) if team else None
        if logo:
            image.paste(logo, (team_x - logo.width // 2, middle - logo.height // 2), logo)
        elif team:
            text(draw, (team_x, baseline), team.upper()[:3], 22, 700, color, "ms", 90)

        display_time = format_card_time(timing) or "-"
        text(draw, (time_x, baseline), display_time, 31, 400, color, "ms", 230, width=115)

    return png(image)
