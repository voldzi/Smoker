"""Request-local language and time zone for the Pi web interface."""

import json
import os
import re
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

LANGUAGES = ("cs", "en")
ENGLISH = json.loads(Path(__file__).with_name("messages.en.json").read_text(encoding="utf-8"))
language = ContextVar("language", default="cs")
time_zone = ContextVar("time_zone", default=ZoneInfo("UTC"))


def preferred_language(header: str | None) -> str:
    if not header:
        return "cs"
    choices = []
    for item in header.split(","):
        locale, *parameters = item.strip().lower().split(";")
        code = locale.split("-", 1)[0]
        if code not in LANGUAGES:
            continue
        try:
            weight = float(next((part.strip()[2:] for part in parameters if part.strip().startswith("q=")), "1"))
        except ValueError:
            continue
        if 0 < weight <= 1:
            choices.append((weight, code))
    return max(choices, key=lambda pair: pair[0])[1] if choices else "en"


def local_zone(configured: str | None) -> ZoneInfo:
    system_target = str(Path("/etc/localtime").resolve()).partition("/zoneinfo/")[2]
    for candidate in (configured, os.environ.get("TZ"), system_target, "UTC"):
        if candidate:
            try:
                return ZoneInfo(candidate)
            except (ValueError, ZoneInfoNotFoundError):
                continue
    raise ValueError("Time-zone data is unavailable.")


@contextmanager
def localized(code: str, zone: ZoneInfo):
    active_language, active_zone = language.set(code), time_zone.set(zone)
    try:
        yield
    finally:
        time_zone.reset(active_zone)
        language.reset(active_language)


def text(source: str, *values, code: str | None = None) -> str:
    message = ENGLISH.get(source, source) if (code or language.get()) == "en" else source
    return message.format(*values) if values else message


# Only tr("…") literals are used by the browser. Server HTML stays on the Pi.
BROWSER_KEYS = {
    json.loads(literal)
    for filename in ("history.js", "service.js")
    for literal in re.findall(r'\btr\(("(?:[^"\\]|\\.)*")\)', Path(__file__).with_name(filename).read_text(encoding="utf-8"))
}


def script() -> str:
    messages = {key: value for key, value in ENGLISH.items() if key in BROWSER_KEYS} if language.get() == "en" else {}
    return "globalThis.udirnaLocale = " + json.dumps({"language": language.get(), "timezone": time_zone.get().key,
                                                      "messages": messages}, ensure_ascii=False) + ";\n"
