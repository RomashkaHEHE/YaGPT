"""Fast, whole-utterance station time and date queries."""
from datetime import datetime
import os
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DAYS = "понедельник вторник среда четверг пятница суббота воскресенье".split()
MONTHS = "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split()
TIME = re.compile(r"(?:сколько (?:сейчас )?врем(?:я|ени)|который (?:сейчас )?час|"
                  r"какое (?:сейчас )?время|точное время|время|время сейчас)(?: сейчас)?")
DATE = re.compile(r"(?:(?:какое|какая) (?:сегодня |сейчас )?(?:число|дата)|дата)(?: сегодня)?")
DAY = re.compile(r"какой (?:сегодня )?день(?: недели)?(?: сегодня)?")


def answer(text, now=None):
    q = re.sub(r"[\s.,!?…:;–—-]+", " ", text.lower()).strip()
    q = re.sub(r"^(?:(?:джарвис|jarvis|скажи|подскажи|мне|пожалуйста) )+", "", q)
    q = q.removesuffix(" пожалуйста")
    if not any(pattern.fullmatch(q) for pattern in (TIME, DATE, DAY)):
        return None
    try:
        zone = ZoneInfo(os.getenv("YAGPT_TIMEZONE", "Asia/Yekaterinburg"))
    except (ValueError, ZoneInfoNotFoundError):
        return None
    local = now.astimezone(zone) if now else datetime.now(zone)
    if TIME.fullmatch(q):
        return f"Сейчас {local.hour}:{local.minute:02d}."
    weekday = DAYS[local.weekday()]
    if "недели" in q:
        return f"Сегодня {weekday}."
    return f"Сегодня {weekday}, {local.day} {MONTHS[local.month-1]} {local.year} года."
