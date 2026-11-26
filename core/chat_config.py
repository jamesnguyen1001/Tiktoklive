import re

DEFAULT_GREETINGS = ["Hi", "Hello"]
MIN_CHAT_INTERVAL_SEC = 30
DEFAULT_INTERVAL_MIN_SEC = 120
DEFAULT_INTERVAL_MAX_SEC = 360


def parse_greeting_list(raw_text: str) -> list[str]:
    if not raw_text or not isinstance(raw_text, str):
        return list(DEFAULT_GREETINGS)
    items: list[str] = []
    for part in re.split(r"[,\r\n]+", raw_text):
        cleaned = part.strip()
        if cleaned and cleaned not in items:
            items.append(cleaned)
    return items if items else list(DEFAULT_GREETINGS)


def parse_comment_lines(raw_text: str) -> list[str]:
    if not raw_text or not isinstance(raw_text, str):
        return []
    items: list[str] = []
    for line in raw_text.splitlines():
        cleaned = line.strip()
        if cleaned and cleaned not in items:
            items.append(cleaned)
    return items


def sanitize_chat_intervals(min_minutes_raw: str | float | int, max_minutes_raw: str | float | int) -> tuple[int, int]:
    try:
        min_min = float(str(min_minutes_raw).strip())
        min_sec = max(MIN_CHAT_INTERVAL_SEC, int(round(min_min * 60)))
    except (ValueError, TypeError):
        min_sec = DEFAULT_INTERVAL_MIN_SEC

    try:
        max_min = float(str(max_minutes_raw).strip())
        max_sec = max(min_sec, max(MIN_CHAT_INTERVAL_SEC, int(round(max_min * 60))))
    except (ValueError, TypeError):
        max_sec = max(min_sec, DEFAULT_INTERVAL_MAX_SEC)

    return min_sec, max_sec
