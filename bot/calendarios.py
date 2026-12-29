def abrir(principal, ref: str):
    """Calendario por identificador (último tramo de su URL) o por nombre visible.

    El identificador no cambia aunque se renombre el calendario en Radicale.
    """
    calendars = principal.calendars()
    for calendar in calendars:
        if str(calendar.url).rstrip("/").rsplit("/", 1)[-1] == ref:
            return calendar
    for calendar in calendars:
        if calendar.name == ref:
            return calendar
    raise LookupError(f"No existe el calendario {ref!r} en Radicale")
