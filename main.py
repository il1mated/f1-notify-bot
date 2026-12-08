import asyncio
import os
import logging
import datetime
import re
from html import escape, unescape
from dotenv import load_dotenv
from aiohttp import ClientError, web

from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram import F, Router, Bot, Dispatcher, types
from aiogram.filters import CommandStart
from aiogram.enums import ParseMode, ButtonStyle
from aiogram.client.default import DefaultBotProperties
from aiogram.filters.callback_data import CallbackData
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest

import db
import scheduler
import api_client
from result_cards import gap_to_pole, render_help_cover, render_race_cover, render_result_card, render_summary_cover
from constants import (
    COUNTRY_FLAGS,
    TIMING_LABELS,
    SESSIONS_LABELS,
    ALLOWED_TIMINGS,
    ALLOWED_SESSIONS,
)
from utils import (
    format_session_datetime,
    check_race_status,
    parse_notify_timings,
    serialize_notify_timings,
    format_timings_display,
)

load_dotenv()

TOKEN = os.getenv("TOKEN")

bot = Bot(token=TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher()
router = Router()
dp.include_router(router)


def get_main_menu_text_and_markup():
    builder = InlineKeyboardBuilder()
    builder.button(text="Расписание", callback_data="races")
    builder.button(text="Напоминания о гонках", callback_data="notifications", style=ButtonStyle.PRIMARY)
    builder.button(text="Помощь", callback_data="help")
    builder.adjust(1)
    return "Привет!", builder.as_markup()


class RaceCallback(CallbackData, prefix="race"):
    round: int


class RaceResultsCallback(CallbackData, prefix="race_res"):
    round: int


class QualiResultsCallback(CallbackData, prefix="quali_res"):
    round: int


async def show_text_panel(message, text, markup):
    options = {"reply_markup": markup, "parse_mode": ParseMode.HTML, "disable_web_page_preview": True}
    if isinstance(message, types.Message) and message.photo:
        await message.answer(text, **options)
        try:
            await message.delete()
        except TelegramAPIError:
            await message.edit_reply_markup(reply_markup=None)
    else:
        await message.edit_text(text, **options)


async def show_photo_panel(message, text, markup, renderer, *args, send=False):
    plain_text = unescape(re.sub(r"<[^>]+>", "", text))
    if len(plain_text.encode("utf-16-le")) // 2 <= 1024:
        try:
            png = await asyncio.to_thread(renderer, *args)
            if png:
                photo = types.BufferedInputFile(png, filename="f1-card.png")
                if send:
                    await message.answer_photo(photo, caption=text, reply_markup=markup, parse_mode=ParseMode.HTML)
                    return
                await message.edit_media(
                    media=types.InputMediaPhoto(
                        media=photo,
                        caption=text,
                        parse_mode=ParseMode.HTML,
                    ),
                    reply_markup=markup,
                )
                return
        except TelegramBadRequest as exc:
            if "message is not modified" in exc.message:
                return
            logging.exception("Could not display the F1 card")
        except (OSError, ValueError, TelegramAPIError):
            logging.exception("Could not display the F1 card")
    if send:
        await message.answer(text, reply_markup=markup)
    else:
        await show_text_panel(message, text, markup)


async def show_main_menu(message, *, send=False):
    text, markup = get_main_menu_text_and_markup()
    year = datetime.date.today().year
    try:
        data = await asyncio.wait_for(api_client.get_races_data(year), timeout=3)
    except (ClientError, TimeoutError, ValueError):
        data = None
    races = (data or {}).get("MRData", {}).get("RaceTable", {}).get("Races", [])
    if not races:
        await show_photo_panel(
            message, text, markup, render_summary_cover,
            f"Формула 1 · {year}", "Календарь пока недоступен", "",
            send=send,
        )
        return

    races = sorted(races, key=lambda race: int(race["round"]))
    upcoming = next((race for race in races if check_race_status(race["date"], race.get("time")) == ""), None)
    race = upcoming or races[-1]
    label = "Ближайший этап" if upcoming else "Последний этап сезона"
    circuit = race["Circuit"]
    race_time = format_session_datetime(race["date"], race.get("time"))
    caption = f"<b>{label}</b>\n{escape(race['raceName'])}\n{race_time}"
    await show_photo_panel(
        message, caption, markup, render_race_cover,
        circuit.get("circuitId"), race["raceName"], circuit["circuitName"],
        year, int(race["round"]), race_time, label, send=send,
    )


@router.message(CommandStart())
async def cmd_start(message: types.Message):
    user = message.from_user
    if user:
        exists = await db.check_user(user.id)
        if not exists:
            created = await db.create_user(user.username, user.first_name, user.last_name, user.id)
            print(f"Зареган ли юзер: {created}")

    await show_main_menu(message, send=True)


@router.callback_query(F.data == "races")
async def get_races(callback: types.CallbackQuery):
    data = await api_client.get_races_data(datetime.date.today().year)
    if data is None:
        await callback.answer("Ошибка при загрузке данных, попробуйте позже", show_alert=True)
        return
    races = data["MRData"]["RaceTable"]["Races"]
    print(races)
    builder = InlineKeyboardBuilder()
    for race in races:
        status = check_race_status(race["date"], race.get("time"))
        if status == "🏁":
            style = ButtonStyle.DANGER
        elif status == "🟢":
            style = ButtonStyle.SUCCESS
        else:
            style = None

        flag = COUNTRY_FLAGS.get(race["Circuit"]["Location"]["country"], "")
        builder.button(
            text=f" {status} {flag} {race['Circuit']['Location']['locality']} ",
            callback_data=RaceCallback(round=int(race["round"])),
            style=style
        )
    await callback.answer("")

    if callback.message:
        builder.adjust(3)
        builder.button(text="В меню", callback_data="to_menu")
        builder.adjust(3, 3, 3, 3, 3, 3, 3, 1)

        await show_text_panel(callback.message, "Гран-при этого сезона:", builder.as_markup())


def has_race_results(data: dict | None) -> bool:
    if not data or not isinstance(data, dict):
        return False
    races = data.get("MRData", {}).get("RaceTable", {}).get("Races", [])
    return bool(races and races[0].get("Results"))


def has_qualifying_results(data: dict | None) -> bool:
    if not data or not isinstance(data, dict):
        return False
    races = data.get("MRData", {}).get("RaceTable", {}).get("Races", [])
    return bool(races and races[0].get("QualifyingResults"))


async def check_race_results_available(year: int, round_number: int, race: dict) -> bool:
    if db.cache:
        try:
            cached = await db.cache.get(f"results_{year}_{round_number}", ignore_expiration=True)
            if has_race_results(cached):
                return True
        except Exception:
            pass

    status = check_race_status(race["date"], race.get("time"))
    if status == "":
        return False

    try:
        data = await api_client.get_race_results(year, round_number)
        return has_race_results(data)
    except Exception:
        return False


async def check_quali_results_available(year: int, round_number: int, race: dict) -> bool:
    if db.cache:
        try:
            cached = await db.cache.get(f"qualifying_{year}_{round_number}", ignore_expiration=True)
            if has_qualifying_results(cached):
                return True
        except Exception:
            pass

    quali = race.get("Qualifying")
    if quali and quali.get("date"):
        status = check_race_status(quali["date"], quali.get("time"))
        if status == "":
            return False

    try:
        data = await api_client.get_qualifying_results(year, round_number)
        return has_qualifying_results(data)
    except Exception:
        return False


@router.callback_query(RaceCallback.filter())
async def get_race_details(callback: types.CallbackQuery, callback_data: RaceCallback):
    round_number = callback_data.round
    data = await api_client.get_race_data(datetime.date.today().year, round_number)
    if data is None:
        await callback.answer("Ошибка при загрузке данных, попробуйте позже", show_alert=True)
        return
    races = data["MRData"]["RaceTable"]["Races"]

    if not races:
        await callback.answer("Гонка не найдена", show_alert=True)
        return

    race = races[0]

    location = race["Circuit"]["Location"]
    circuit = race["Circuit"]
    race_time = format_session_datetime(race["date"], race.get("time"))
    text = (
        f"<b><a href='{escape(race['url'])}'>{escape(race['raceName'])}</a></b>\n"
        f"{escape(location['locality'])}, {escape(location['country'])}\n"
        f"<a href='{escape(circuit['url'])}'>{escape(circuit['circuitName'])}</a>\n\n"
        f"<b>Гонка:</b> {race_time}\n"
    )

    sessions = [
        ("FP1", race.get("FirstPractice")),
        ("FP2", race.get("SecondPractice")),
        ("FP3", race.get("ThirdPractice")),
        ("Спринт-квалификация", race.get("SprintQualifying")),
        ("Спринт", race.get("Sprint")),
        ("Квалификация", race.get("Qualifying")),
    ]

    session_lines = []
    for label, session in sessions:
        if session:
            session_lines.append(f"{label}: {format_session_datetime(session['date'], session.get('time'))}")

    if session_lines:
        text += "\n" + "\n".join(session_lines)

    year = int(race.get("season", datetime.date.today().year))
    has_race, has_quali = await asyncio.gather(
        check_race_results_available(year, round_number, race),
        check_quali_results_available(year, round_number, race),
    )

    builder = InlineKeyboardBuilder()
    if has_race:
        builder.button(text="Результаты гонки", callback_data=RaceResultsCallback(round=round_number), style=ButtonStyle.SUCCESS)
    if has_quali:
        builder.button(text="Результаты квалификации", callback_data=QualiResultsCallback(round=round_number), style=ButtonStyle.PRIMARY)
    builder.button(text="Назад", callback_data="races")
    builder.adjust(1)
    await callback.answer()
    if callback.message:
        await show_photo_panel(
            callback.message, text, builder.as_markup(), render_race_cover,
            circuit.get("circuitId"), race["raceName"], circuit["circuitName"],
            year, round_number, race_time,
        )


async def show_results(callback, race, year, round_number, qualifying, rows, text):
    builder = InlineKeyboardBuilder()
    builder.button(text="Назад", callback_data=RaceCallback(round=round_number))
    markup = builder.as_markup()
    await callback.answer()
    if not callback.message:
        return

    await show_photo_panel(
        callback.message, text, markup, render_result_card,
        race["raceName"], int(race.get("season", year)), round_number, qualifying, tuple(rows),
    )


@router.callback_query(RaceResultsCallback.filter())
async def get_race_results_handler(callback: types.CallbackQuery, callback_data: RaceResultsCallback):
    round_number = callback_data.round
    year = datetime.date.today().year
    data = await api_client.get_race_results(year, round_number)
    if data is None:
        await callback.answer("Ошибка при загрузке данных, попробуйте позже", show_alert=True)
        return
    races = data["MRData"]["RaceTable"]["Races"]

    if not races or not races[0].get("Results"):
        await callback.answer("Результаты ещё не доступны", show_alert=True)
        return

    race = races[0]
    results = race["Results"]

    text = f"<b>Результаты: {escape(race['raceName'])}</b>\n\n"
    rows = []
    for result in results[:10]:  # пока только топ10
        position = str(result["position"])
        driver = result["Driver"]
        driver_name = f"{driver['givenName']} {driver['familyName']}"
        constructor = result["Constructor"]["name"]
        team = result["Constructor"].get("constructorId") or constructor
        time_info = (result.get("Time") or {}).get("time") or result.get("status") or ""
        rows.append((position, driver["givenName"], driver["familyName"], team, time_info))
        text += f"<b>{escape(position)}. {escape(driver_name)}</b> ({escape(constructor)}) — {escape(time_info)}\n"

    await show_results(callback, race, year, round_number, False, rows, text)


@router.callback_query(QualiResultsCallback.filter())
async def get_qualifying_results_handler(callback: types.CallbackQuery, callback_data: QualiResultsCallback):
    round_number = callback_data.round
    year = datetime.date.today().year
    data = await api_client.get_qualifying_results(year, round_number)
    if data is None:
        await callback.answer("Ошибка при загрузке данных, попробуйте позже", show_alert=True)
        return
    races = data["MRData"]["RaceTable"]["Races"]

    if not races or not races[0].get("QualifyingResults"):
        await callback.answer("Результаты квалификации ещё не доступны", show_alert=True)
        return

    race = races[0]
    results = race["QualifyingResults"]

    text = f"<b>Квалификация: {escape(race['raceName'])}</b>\n\n"
    rows = []
    pole_time = results[0].get("Q3") or ""
    for index, result in enumerate(results):
        position = str(result["position"])
        driver = result["Driver"]
        driver_name = f"{driver['givenName']} {driver['familyName']}"
        time_info = result.get("Q3") or result.get("Q2") or result.get("Q1") or ""
        constructor = result.get("Constructor") or {}
        team = constructor.get("constructorId") or constructor.get("name") or ""
        gap = gap_to_pole(result["Q3"], pole_time) if index and pole_time and result.get("Q3") else time_info
        rows.append((position, driver["givenName"], driver["familyName"], team, gap))
        text += f"<b>{escape(position)}. {escape(driver_name)}</b> — {escape(time_info)}\n"

    await show_results(callback, race, year, round_number, True, rows, text)


@router.callback_query(F.data == "to_menu")
async def to_menu(callback: types.CallbackQuery):
    await callback.answer("")
    if callback.message:
        await show_main_menu(callback.message)


@router.callback_query(F.data == "help")
async def help_handler(callback: types.CallbackQuery):
    await callback.answer("")
    if callback.message:
        text = (
            "<b>О боте</b>\n\n"
            "Бот присылает уведомления о сессиях Формулы 1.\n\n"
            "<b>Разработчики:</b>\n"
            '<a href="https://github.com/il1mated">Ilimated</a> · '
            '<a href="https://github.com/krunpy0">krunpy</a>'
        )
        builder = InlineKeyboardBuilder()
        builder.button(text="В меню", callback_data="to_menu")
        await show_photo_panel(callback.message, text, builder.as_markup(), render_help_cover)


async def get_notifications_panel(tg_id: int):
    user_data = await db.get_user(tg_id)
    if not user_data:
        builder = InlineKeyboardBuilder()
        builder.button(text="В меню", callback_data="to_menu")
        return "Пользователь не найден. Нажмите /start", builder.as_markup(), None

    is_subscribed = user_data.get("is_subscribed", False)
    notify_timing = user_data.get("notify_timing", "1h")
    notify_sessions = user_data.get("notify_sessions", "main")

    timings = parse_notify_timings(notify_timing)
    status_str = "<b>Подписаны</b>" if is_subscribed else "<b>Не подписаны</b>"
    timing_str = format_timings_display(timings)
    sessions_str = SESSIONS_LABELS.get(notify_sessions, notify_sessions)

    text = (
        f"<b>Настройки уведомлений</b>\n\n"
        f"Статус: {status_str}\n"
        f"Время: <b>{timing_str}</b>\n"
        f"Сессии: <b>{sessions_str}</b>\n\n"
        f"<i>Нажмите кнопки ниже для изменения настроек:</i>"
    )

    builder = InlineKeyboardBuilder()

    if is_subscribed:
        builder.button(text="Отписаться от уведомлений", callback_data="unsubscribe", style=ButtonStyle.DANGER)
    else:
        builder.button(text="Подписаться на уведомления", callback_data="subscribe", style=ButtonStyle.SUCCESS)

    timing_1d_mark = "✓ " if "1d" in timings else ""
    timing_1h_mark = "✓ " if "1h" in timings else ""
    timing_15m_mark = "✓ " if "15m" in timings else ""

    builder.button(text=f"{timing_1d_mark}1 день", callback_data="set_timing:1d")
    builder.button(text=f"{timing_1h_mark}1 час", callback_data="set_timing:1h")
    builder.button(text=f"{timing_15m_mark}15 мин", callback_data="set_timing:15m")

    sess_main_mark = "✓ " if notify_sessions == "main" else ""
    sess_all_mark = "✓ " if notify_sessions == "all" else ""

    builder.button(text=f"{sess_main_mark}Важные", callback_data="set_sessions:main")
    builder.button(text=f"{sess_all_mark}Все сессии", callback_data="set_sessions:all")

    builder.button(text="В меню", callback_data="to_menu")

    builder.adjust(1, 3, 2, 1)
    return text, builder.as_markup(), bool(is_subscribed)


async def show_notifications(callback: types.CallbackQuery, toast: str = ""):
    text, markup, is_subscribed = await get_notifications_panel(callback.from_user.id)
    await callback.answer(toast if is_subscribed is not None else "")
    if not callback.message:
        return
    if is_subscribed is None:
        await show_text_panel(callback.message, text, markup)
        return
    status = "Вы подписаны" if is_subscribed else "Вы не подписаны"
    detail = "Бот напомнит о выбранных сессиях" if is_subscribed else "Подпишитесь, чтобы получать напоминания"
    await show_photo_panel(
        callback.message, text, markup, render_summary_cover,
        "Напоминания о гонках", status, detail, is_subscribed,
    )


@router.callback_query(F.data == "notifications")
async def user_notifications(callback: types.CallbackQuery):
    await show_notifications(callback)


@router.callback_query(F.data == "subscribe")
async def subscribe(callback: types.CallbackQuery):
    user = callback.from_user
    await db.set_subscription(user.id, True)
    await show_notifications(callback, "Вы подписались на уведомления")


@router.callback_query(F.data == "unsubscribe")
async def unsubscribe(callback: types.CallbackQuery):
    user = callback.from_user
    await db.set_subscription(user.id, False)
    await show_notifications(callback, "Вы отписались от уведомлений")


@router.callback_query(F.data.startswith("set_timing:"))
async def set_timing(callback: types.CallbackQuery):
    user = callback.from_user
    timing = callback.data.split(":")[1]
    if timing not in ALLOWED_TIMINGS:
        await callback.answer("Некорректное значение времени", show_alert=True)
        return

    user_data = await db.get_user(user.id)
    current_raw = user_data.get("notify_timing", "1h") if user_data else "1h"
    current_timings = parse_notify_timings(current_raw)

    if timing in current_timings:
        if len(current_timings) == 1:
            await callback.answer("Выберите хотя бы один вариант времени", show_alert=True)
            return
        current_timings.remove(timing)
    else:
        current_timings.append(timing)

    new_timing_str = serialize_notify_timings(current_timings)
    await db.update_user_settings(user.id, notify_timing=new_timing_str)
    await show_notifications(callback, "Настройки времени обновлены")


@router.callback_query(F.data.startswith("set_sessions:"))
async def set_sessions(callback: types.CallbackQuery):
    user = callback.from_user
    sessions = callback.data.split(":")[1]
    if sessions not in ALLOWED_SESSIONS:
        await callback.answer("Некорректное значение сессий", show_alert=True)
        return
    await db.update_user_settings(user.id, notify_sessions=sessions)
    await show_notifications(callback, "Виды сессий обновлены")


# ---------------------------------------------------------------------------
# Polling-health tracking
# ---------------------------------------------------------------------------
# An asyncio.Event that is *set* when polling works normally.
# Cleared when the bot is stuck in a TelegramConflictError retry loop.
polling_healthy: asyncio.Event | None = None


class _ConflictDetector(logging.Handler):
    """Watch ``aiogram.dispatcher`` logs for consecutive ConflictError lines.

    When *threshold* consecutive "Failed to fetch updates" errors appear,
    the polling_healthy event is cleared so that the scheduler can pause.
    Any "Connection established" or successful update resets the counter.
    """

    def __init__(self, event: asyncio.Event, threshold: int = 3):
        super().__init__(level=logging.ERROR)
        self._event = event
        self._threshold = threshold
        self._consecutive_failures = 0

    def emit(self, record: logging.LogRecord) -> None:
        msg = record.getMessage()
        if "Failed to fetch updates" in msg and "ConflictError" in msg:
            self._consecutive_failures += 1
            if self._consecutive_failures >= self._threshold:
                self._event.clear()
        elif "Connection established" in msg or record.levelno <= logging.INFO:
            self.reset()

    def reset(self) -> None:
        self._consecutive_failures = 0
        self._event.set()


async def health_handler(request: web.Request) -> web.Response:
    return web.json_response({"status": "ok"})


async def main():
    global polling_healthy

    await db.init_pool()
    await api_client.init_session()

    logging.basicConfig(level=logging.INFO)

    # Polling-health event — set = healthy, clear = unhealthy
    polling_healthy = asyncio.Event()
    polling_healthy.set()  # assume healthy at startup

    # Install conflict detector on aiogram's dispatcher logger
    conflict_handler = _ConflictDetector(polling_healthy, threshold=3)
    logging.getLogger("aiogram.dispatcher").addHandler(conflict_handler)

    # Mark polling as healthy whenever an update is successfully received
    @dp.update.outer_middleware()
    async def _mark_polling_healthy(handler, event, data):
        conflict_handler.reset()  # also resets consecutive failure counter
        return await handler(event, data)

    # Start health-check HTTP server
    health_app = web.AppRunner(web.Application())
    health_app.app.router.add_get("/health", health_handler)
    await health_app.setup()
    site = web.TCPSite(health_app, "0.0.0.0", int(os.getenv("PORT", "8080")))
    await site.start()
    logging.info("Health endpoint listening on port %s", os.getenv("PORT", "8080"))

    scheduler_task = asyncio.create_task(
        scheduler.start_reminder_scheduler(bot, polling_healthy=polling_healthy)
    )
    try:
        await dp.start_polling(bot)
    finally:
        scheduler_task.cancel()
        await health_app.cleanup()
        await api_client.close_session()
        await db.close_pool()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
