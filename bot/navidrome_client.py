from __future__ import annotations

import hashlib
import logging
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import requests

from .config import config

logger = logging.getLogger(__name__)

API_VERSION = "1.16.1"
CLIENT_NAME = "comidas-bot"


class NavidromeError(RuntimeError):
    pass


@dataclass(frozen=True)
class Album:
    id: str
    artist: str
    name: str
    label: str
    genre: str
    created: datetime


def _auth_params() -> dict[str, str]:
    salt = secrets.token_hex(8)
    token = hashlib.md5((config.navidrome_password + salt).encode()).hexdigest()
    return {
        "u": config.navidrome_username,
        "t": token,
        "s": salt,
        "v": API_VERSION,
        "c": CLIENT_NAME,
        "f": "json",
    }


def _call(endpoint: str, params: list[tuple[str, str]] | None = None, post: bool = False) -> dict:
    url = f"{config.navidrome_url.rstrip('/')}/rest/{endpoint}"
    data = list(_auth_params().items()) + (params or [])
    if post:
        # POST de formulario: createPlaylist con cientos de songId no cabe en una URL
        r = requests.post(url, data=data, timeout=60)
    else:
        r = requests.get(url, params=data, timeout=60)
    r.raise_for_status()
    body = r.json().get("subsonic-response", {})
    if body.get("status") != "ok":
        err = body.get("error", {})
        raise NavidromeError(f"{endpoint}: {err.get('message', 'error desconocido')} (código {err.get('code')})")
    return body


def _parse_created(value: str) -> datetime:
    # Navidrome devuelve nanosegundos ("...35.912977294Z"); fromisoformat solo admite 6 decimales
    value = value.rstrip("Z")
    if "." in value:
        head, frac = value.split(".", 1)
        value = f"{head}.{frac[:6]}"
    return datetime.fromisoformat(value).replace(tzinfo=timezone.utc)


def library_id(name: str) -> str:
    folders = _call("getMusicFolders").get("musicFolders", {}).get("musicFolder", [])
    for folder in folders:
        if str(folder.get("name", "")).lower() == name.lower():
            return str(folder["id"])
    raise NavidromeError(f"El usuario {config.navidrome_username} no tiene acceso a la librería {name!r}")


def recent_albums(library: str, days: int) -> list[Album]:
    """Discos de la librería `library` añadidos en los últimos `days` días, más nuevos primero."""
    folder_id = library_id(library)
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    albums: list[Album] = []
    offset, page_size = 0, 500
    while True:
        body = _call("getAlbumList2", [
            ("type", "newest"), ("size", str(page_size)), ("offset", str(offset)), ("musicFolderId", folder_id),
        ])
        batch = body.get("albumList2", {}).get("album", [])
        for a in batch:
            created = _parse_created(a["created"])
            if created < cutoff:
                return albums
            labels = ", ".join(l["name"] for l in a.get("recordLabels") or [] if l.get("name"))
            genres = ", ".join(g["name"] for g in a.get("genres") or [] if g.get("name")) or a.get("genre", "")
            albums.append(Album(
                id=a["id"],
                artist=a.get("displayArtist") or a.get("artist", ""),
                name=a.get("name", ""),
                label=labels,
                genre=genres,
                created=created,
            ))
        if len(batch) < page_size:
            return albums
        offset += page_size


def album_song_ids(album_id: str) -> list[str]:
    songs = _call("getAlbum", [("id", album_id)]).get("album", {}).get("song", [])
    return [s["id"] for s in songs]


def replace_playlist(name: str, song_ids: list[str]) -> int:
    """Crea la playlist `name` del usuario, o sustituye todas sus pistas si ya existe.
    Devuelve el número de pistas que ha quedado dentro."""
    existing = None
    for pl in _call("getPlaylists").get("playlists", {}).get("playlist", []):
        if pl.get("name") == name and pl.get("owner") == config.navidrome_username:
            existing = pl["id"]
            break

    params = [("songId", sid) for sid in song_ids]
    if existing:
        params.insert(0, ("playlistId", existing))
    else:
        params.insert(0, ("name", name))
    body = _call("createPlaylist", params, post=True)
    return int(body.get("playlist", {}).get("songCount", len(song_ids)))
