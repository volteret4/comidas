"""Elección de discos de la librería `temp` de Navidrome para escuchar en el turno de mañana.

La noche antes de cada día con turno (MT/M/T en el calendario Turnos) el bot:
  1. lista los discos añadidos a `temp` en los últimos días (artista, álbum, sello, género),
  2. regenera la playlist de prueba con TODOS esos discos para poder escucharlos antes de elegir,
  3. deja marcar los que quieres y crea con ellos la playlist del turno.
"""
from __future__ import annotations

import asyncio
import html
import logging
from datetime import date, time as dt_time, timedelta
from zoneinfo import ZoneInfo

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.error import BadRequest
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes

from .. import navidrome_client
from ..caldav_client import fetch_shifts
from ..config import config
from ..db import cursor, get_connection
from .planning import today_local

logger = logging.getLogger(__name__)

PAGE_SIZE = 8
_WEEKDAYS = ("lun", "mar", "mié", "jue", "vie", "sáb", "dom")


def _fmt_day(d: date) -> str:
    return f"{_WEEKDAYS[d.weekday()]} {d.strftime('%d/%m')}"


def _shift_playlist_name(target: date, shift: str | None) -> str:
    return f"Turno {target.isoformat()} {shift}" if shift else f"Discos {target.isoformat()}"


# ---------------------------------------------------------------------------
# Creación de la oferta
# ---------------------------------------------------------------------------

def _build_preview(albums: list[navidrome_client.Album]) -> int:
    song_ids: list[str] = []
    for a in albums:
        song_ids += navidrome_client.album_song_ids(a.id)
    return navidrome_client.replace_playlist(config.music_preview_playlist, song_ids)


async def offer(context: ContextTypes.DEFAULT_TYPE, chat_id: int, target: date, shift: str | None) -> None:
    if not config.navidrome_password:
        await context.bot.send_message(chat_id, "Falta NAVIDROME_PASSWORD en el .env, no puedo hablar con Navidrome.")
        return
    try:
        albums = await asyncio.to_thread(
            navidrome_client.recent_albums, config.navidrome_library, config.music_lookback_days
        )
        n_tracks = await asyncio.to_thread(_build_preview, albums) if albums else 0
    except Exception as exc:
        logger.exception("Fallo al consultar Navidrome")
        await context.bot.send_message(chat_id, f"No he podido consultar Navidrome: {exc}")
        return

    if not albums:
        await context.bot.send_message(
            chat_id,
            f"No hay discos nuevos en {config.navidrome_library} en los últimos "
            f"{config.music_lookback_days} días para el turno del {_fmt_day(target)}.",
        )
        return

    conn = get_connection()
    with cursor(conn) as cur:
        cur.execute("UPDATE music_offers SET status='superseded' WHERE status='open'")
        cur.execute(
            "INSERT INTO music_offers (target_date, shift_type) VALUES (?, ?)",
            (target.isoformat(), shift),
        )
        offer_id = cur.lastrowid
        cur.executemany(
            """INSERT INTO music_offer_albums (offer_id, idx, album_id, artist, album, label, genre)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            [(offer_id, i, a.id, a.artist, a.name, a.label, a.genre) for i, a in enumerate(albums)],
        )

    turno = f"turno {shift}" if shift else "día libre"
    await context.bot.send_message(
        chat_id,
        f"🎧 Mañana {_fmt_day(target)} tienes {turno}. ¿Qué discos quieres para la playlist?\n"
        f"Hay {len(albums)} discos añadidos a {config.navidrome_library} en los últimos "
        f"{config.music_lookback_days} días. He renovado la playlist «{config.music_preview_playlist}» "
        f"con todos ellos ({n_tracks} pistas) por si quieres probarlos antes de elegir.",
    )
    text, markup = _render(offer_id, 0)
    await context.bot.send_message(chat_id, text, reply_markup=markup, parse_mode=ParseMode.HTML)


# ---------------------------------------------------------------------------
# Render del selector paginado
# ---------------------------------------------------------------------------

def _render(offer_id: int, page: int) -> tuple[str, InlineKeyboardMarkup]:
    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM music_offer_albums WHERE offer_id=? ORDER BY idx", (offer_id,)
    ).fetchall()
    total = len(rows)
    pages = max(1, -(-total // PAGE_SIZE))
    page = max(0, min(page, pages - 1))
    n_selected = sum(r["selected"] for r in rows)
    chunk = rows[page * PAGE_SIZE : (page + 1) * PAGE_SIZE]

    lines = [f"<b>Página {page + 1}/{pages}</b> · seleccionados: {n_selected}/{total}", ""]
    for r in chunk:
        mark = "✅" if r["selected"] else "▫️"
        lines.append(f"{mark} <b>{r['idx'] + 1}.</b> {html.escape(r['artist'])} — <i>{html.escape(r['album'])}</i>")
        lines.append(f"      🏷 {html.escape(r['label'] or 's/sello')} · 🎵 {html.escape(r['genre'] or 's/género')}")

    num_buttons = [
        InlineKeyboardButton(
            f"{'✅' if r['selected'] else ''}{r['idx'] + 1}", callback_data=f"mus:t:{offer_id}:{r['idx']}:{page}"
        )
        for r in chunk
    ]
    keyboard = [num_buttons[i : i + 4] for i in range(0, len(num_buttons), 4)]
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("◀️", callback_data=f"mus:p:{offer_id}:{page - 1}"))
    nav.append(InlineKeyboardButton("☑️ Toda la página", callback_data=f"mus:a:{offer_id}:{page}"))
    if page < pages - 1:
        nav.append(InlineKeyboardButton("▶️", callback_data=f"mus:p:{offer_id}:{page + 1}"))
    keyboard.append(nav)
    keyboard.append([
        InlineKeyboardButton(f"🎶 Crear playlist ({n_selected})", callback_data=f"mus:ok:{offer_id}"),
        InlineKeyboardButton("✖️ Cancelar", callback_data=f"mus:x:{offer_id}"),
    ])
    return "\n".join(lines), InlineKeyboardMarkup(keyboard)


async def _edit(query, offer_id: int, page: int) -> None:
    text, markup = _render(offer_id, page)
    try:
        await query.edit_message_text(text, reply_markup=markup, parse_mode=ParseMode.HTML)
    except BadRequest as exc:
        if "not modified" not in str(exc).lower():
            raise


# ---------------------------------------------------------------------------
# Callbacks
# ---------------------------------------------------------------------------

async def on_music_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    parts = query.data.split(":")
    action, offer_id = parts[1], int(parts[2])

    conn = get_connection()
    offer_row = conn.execute("SELECT * FROM music_offers WHERE id=?", (offer_id,)).fetchone()
    if offer_row is None or offer_row["status"] != "open":
        await query.answer("Esta selección ya no está activa.")
        await query.edit_message_reply_markup(None)
        return

    if action == "t":
        idx, page = int(parts[3]), int(parts[4])
        with cursor(conn) as cur:
            cur.execute(
                "UPDATE music_offer_albums SET selected = 1 - selected WHERE offer_id=? AND idx=?",
                (offer_id, idx),
            )
        await query.answer()
        await _edit(query, offer_id, page)
    elif action == "p":
        await query.answer()
        await _edit(query, offer_id, int(parts[3]))
    elif action == "a":
        page = int(parts[3])
        lo, hi = page * PAGE_SIZE, (page + 1) * PAGE_SIZE
        with cursor(conn) as cur:
            # si ya están todos marcados, desmarca; si no, marca todos
            all_on = cur.execute(
                "SELECT MIN(selected) FROM music_offer_albums WHERE offer_id=? AND idx>=? AND idx<?",
                (offer_id, lo, hi),
            ).fetchone()[0]
            cur.execute(
                "UPDATE music_offer_albums SET selected=? WHERE offer_id=? AND idx>=? AND idx<?",
                (0 if all_on else 1, offer_id, lo, hi),
            )
        await query.answer()
        await _edit(query, offer_id, page)
    elif action == "x":
        with cursor(conn) as cur:
            cur.execute("UPDATE music_offers SET status='cancelled' WHERE id=?", (offer_id,))
        await query.answer("Cancelado")
        await query.edit_message_text("Selección de discos cancelada.")
    elif action == "ok":
        await _create_playlist(query, offer_row)


async def _create_playlist(query, offer_row) -> None:
    conn = get_connection()
    offer_id = offer_row["id"]
    selected = conn.execute(
        "SELECT * FROM music_offer_albums WHERE offer_id=? AND selected=1 ORDER BY idx", (offer_id,)
    ).fetchall()
    if not selected:
        await query.answer("No has marcado ningún disco.", show_alert=True)
        return
    await query.answer("Creando playlist…")

    name = _shift_playlist_name(date.fromisoformat(offer_row["target_date"]), offer_row["shift_type"])

    def build() -> int:
        song_ids: list[str] = []
        for r in selected:
            song_ids += navidrome_client.album_song_ids(r["album_id"])
        return navidrome_client.replace_playlist(name, song_ids)

    try:
        n_tracks = await asyncio.to_thread(build)
    except Exception as exc:
        logger.exception("Fallo al crear la playlist en Navidrome")
        await query.message.reply_text(f"No he podido crear la playlist: {exc}")
        return

    with cursor(conn) as cur:
        cur.execute("UPDATE music_offers SET status='done', playlist_name=? WHERE id=?", (name, offer_id))

    lines = [f"🎶 Playlist <b>{html.escape(name)}</b> creada en Navidrome ({n_tracks} pistas):", ""]
    lines += [f"• {html.escape(r['artist'])} — <i>{html.escape(r['album'])}</i>" for r in selected]
    await query.edit_message_text("\n".join(lines), parse_mode=ParseMode.HTML)


# ---------------------------------------------------------------------------
# Disparadores: comando manual y job nocturno
# ---------------------------------------------------------------------------

async def _shift_for(target: date) -> str | None:
    shifts = await asyncio.to_thread(fetch_shifts, target, target)
    return shifts.get(target)


async def discos_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    target = today_local() + timedelta(days=1)
    try:
        shift = await _shift_for(target)
    except Exception:
        logger.exception("Fallo al leer el calendario Turnos")
        shift = None
    await update.message.reply_text("Buscando discos nuevos en Navidrome…")
    await offer(context, update.effective_chat.id, target, shift)


async def nightly_music_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    target = today_local() + timedelta(days=1)
    try:
        shift = await _shift_for(target)
    except Exception as exc:
        logger.exception("Fallo al leer el calendario Turnos")
        await context.bot.send_message(
            config.telegram_chat_id, f"No he podido leer el calendario de turnos para los discos de mañana: {exc}"
        )
        return
    if shift is None:
        logger.info("Mañana %s no hay turno, no pregunto por discos", target)
        return
    await offer(context, config.telegram_chat_id, target, shift)


def register(application: Application) -> None:
    application.add_handler(CommandHandler("discos", discos_command))
    application.add_handler(CallbackQueryHandler(on_music_callback, pattern="^mus:"))


def schedule_music_job(application: Application) -> None:
    hour, minute = (int(x) for x in config.music_job_time.split(":"))
    application.job_queue.run_daily(
        nightly_music_job,
        time=dt_time(hour=hour, minute=minute, tzinfo=ZoneInfo(config.tz)),
        name="nightly_music",
    )
