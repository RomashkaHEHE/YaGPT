"""A single Midi room. Only owner DM can publish material or subscribe to it.

The room's Codex handle is authoritative here. Never resume the handle supplied
by a microphone or copy a privileged Codex handle across the boundary.
"""
from contextlib import contextmanager
import json
import re
import uuid

import conversation as sessions
from dialog_control import new_dialog
import knowledge
import voice_history

TTL = 600
LAST_FILE = "midi_last_file"
KEY = "midi_room"
PLACE = r"(?:колонк[еу]|станци[ию]|миди)"
LABEL = rf"(?:для (?:колонки|станции|миди)|на {PLACE}|обсудим на {PLACE})"
RECEIPT = "Передал на Миди. Можно спрашивать вслух. После 10 минут тишины или «новый чат» доступ закончится."
LINKED = "Общий разговор с Миди. Следующие обычные сообщения и файлы без подписи будут доступны в комнате. После 10 минут тишины связь закроется. /separate — отключить."
GET_FILE = re.compile(r"(?:файл\w*|документ\w*|вложени\w*|телеграм\w*|telegram|тг)\b")


def normalized(text):
    q = " ".join(text.casefold().replace("ё", "е").split()).rstrip("?!.,… ")
    return re.sub(r"^(?:джарвис|jarvis)[, ]+", "", q)


def read(c, key):
    row = c.execute("SELECT v FROM flags WHERE k=?", (key,)).fetchone()
    if row:
        value = json.loads(row[0])
        # A long generation is not 10 minutes of inactivity. Abandon its lease
        # at the systemd request deadline if the serving process was killed.
        if sessions.stamp() - value["time"] < (900 if value.get("pending") else TTL):
            return value
        c.execute("DELETE FROM flags WHERE k=?", (key,))
    return {}


def write(c, key, value):
    if not value:
        c.execute("DELETE FROM flags WHERE k=?", (key,))
        return
    value["time"] = sessions.stamp()
    c.execute("INSERT OR REPLACE INTO flags VALUES(?,?)", (key, json.dumps(value, ensure_ascii=False)))


@contextmanager
def state():
    with sessions.database() as c:
        c.execute("BEGIN IMMEDIATE")
        yield c, read(c, KEY)


def clear(c):
    c.execute("DELETE FROM flags WHERE k IN (?,?)", (KEY, LAST_FILE))


def publish(c, room, material, linked=False):
    # Replacing a source also drops the old resume handle: it may contain
    # quotations from the former source even when retrieval is disabled.
    if room.get("material"):
        room.clear()
    room.pop("pending", None)
    room["material"] = material
    room["linked"] = linked
    write(c, KEY, room)
    return {"text": LINKED if linked else RECEIPT}


def document(caption, location):
    digest = location.name.split("-", 1)[0]
    with state() as (c, room):
        write(c, LAST_FILE, {"digest": digest})
        if re.fullmatch(LABEL, normalized(caption)) or (room.get("linked") and not caption):
            return publish(c, room, {"digest": digest}, bool(room.get("linked")))


def job_context(room):
    material = room.get("material", {})
    lines = []
    if material.get("digest"):
        lines.append("Документ владельца в knowledge_read: document." + material["digest"] + ".1 и далее.")
    if material.get("text"):
        lines.append(sessions.excerpt(material["text"], 1800))
    history = voice_history.history(room.get("ref"), include_telegram=True)
    for _, question, answer in [item for item in history if item[2].strip() != "[SKIP]"][-3:]:
        lines.append(sessions.excerpt(question, 360) + " → " + sessions.excerpt(answer, 510))
    return "\n".join(lines)


def telegram(text, run, channel):
    """Call only for paired private Telegram text or confirmed voice notes."""
    q = normalized(text)
    with state() as (c, room):
        if new_dialog(text) and not room.get("linked") and not room.get("material"):
            write(c, LAST_FILE, {})
            return None
        if new_dialog(text) or q in ("/separate", "отключи общий разговор", "отвяжи колонку",
                                     "отдельный разговор", "начни отдельный разговор"):
            clear(c)
            if not new_dialog(text):
                return {"text": "Общий разговор с Миди завершён."}
            return None
        if q in ("/context", "какой сейчас диалог") and room.get("linked"):
            return {"text": LINKED}
        if re.fullmatch(rf"(?:передай|отправь|покажи) (?:последний |этот )?(?:файл|документ) на {PLACE}", q):
            file = read(c, LAST_FILE)
            if not file:
                return {"text": "Нет недавнего файла. Пришли его с подписью «для колонки»."}
            return publish(c, room, {"digest": file["digest"]}, bool(room.get("linked")))
        supplied = re.fullmatch(rf"(?:джарвис[, ]+)?{LABEL}\s*:\s*(.+)", text.strip(), re.I | re.S)
        if supplied:
            value = supplied[1].strip()
            if knowledge.SECRET.search(value):
                return {"text": "Похоже на секрет. На колонку не передавал."}
            return publish(c, room, {"text": value}, bool(room.get("linked")))
        if q in ("/join", "продолжим с колонки", "продолжим со станции", "продолжим с миди",
                 "продолжим разговор с колонки", "подключись к разговору на колонке"):
            if not room.get("ref") and not room.get("material"):
                return {"text": "На Миди нет активного разговора."}
            room["linked"] = True
            write(c, KEY, room)
            return {"text": LINKED}
        link = re.fullmatch(rf"/link(?: (\d{{1,9}}))?|(?:давай )?продолжим(?: разговор)? на {PLACE}", q)
        if link:
            row = (c.execute("SELECT * FROM sessions WHERE id=?", (int(link[1]),)).fetchone()
                   if link[1] else sessions.selected(c, "telegram"))
            if not row or (not link[1] and sessions.stamp() - row["touched"] >= sessions.TTL):
                return {"text": "Нет выбранной темы. Пришли «Для колонки: …» или выбери диалог из /history."}
            pair = c.execute("SELECT brief FROM exchanges WHERE ref=? ORDER BY rowid DESC LIMIT 1",
                             (row["ref"],)).fetchone()
            if not pair or knowledge.SECRET.search(pair[0]):
                return {"text": "Не передал выдержку. Пришли нужное в виде «Для колонки: …»."}
            return publish(c, {}, {"text": pair[0]}, True)
        if room.get("linked") and q.startswith("/resume"):
            clear(c)
        task = sessions.task_prompt(text)
        if task is not None and room.get("linked"):
            return {"text": sessions.enqueue(c,channel,task,job_context(room))}
        if not room.get("linked") or q.startswith("/"):
            return None
    return turn(text, run, telegram=True)


def job_status(c, q):
    match = re.fullmatch(
        r"(?:сколько осталось до|как там|как продвигается|что (?:там )?с|готов(?: ли)?|"
        r"когда будет готов|статус) (?:мо[а-я]+ |последн[а-я]+ )?(отчет|доклад|задач|поручени)[а-я]*", q)
    if not match:
        return None
    # Do not expose prompts, results, IDs or arbitrary searches to the room.
    rows = c.execute("SELECT prompt,state FROM jobs ORDER BY id DESC LIMIT 100")
    job = next((r for r in rows if match[1] in ("задач", "поручени")
                or match[1] in r["prompt"].casefold().replace("ё", "е")), None)
    if not job:
        return "Такого фонового задания пока не вижу."
    return {"queued": "Задание ещё в очереди.", "running": "Ещё работаю. Точного времени завершения пока нет.",
            "done": "Уже готово. Результат доступен в личном Телеграме.",
            "failed": "Задание завершилось с ошибкой.", "interrupted": "Выполнение прервалось."}[job["state"]]


def turn(text, run, telegram=False):
    prefix, words = (voice_history.TELEGRAM, text) if telegram else voice_history.split_prompt(text)
    follow = not telegram and voice_history.clarification(text)
    q = normalized(words)
    with state() as (c, room):
        if telegram and not room.get("linked"):
            return {"error": "Общий разговор уже завершён. Сообщение не отправлено."}
        if not telegram and not follow and new_dialog(words):
            clear(c)
            return {"text": "Начинаем новый разговор."}
        material = room.get("material", {})
        ref = room.get("ref")
        status = None if follow else job_status(c, q)
        if follow and not ref and "Предыдущий ответ ещё не звучал." in prefix:
            return {"text": "[SKIP]", "thread": str(uuid.uuid4())}
        if not follow and not telegram and q in ("продолжим в телеграме", "продолжим в телеграмме",
                                                  "продолжим в тг", "продолжим в telegram"):
            status = ("Можешь писать в общий разговор." if room.get("linked") else
                      "Напиши мне в личном Телеграме «продолжим с колонки».")
        if not follow and not telegram and re.fullmatch(
                r"(?:я |тебе |сейчас |щас |потом |скоро )*(?:пришлю|отправлю|скину|перешлю)"
                r"(?: (?:тебе|сейчас|документ|файл|текст|рецепт))* в (?:телеграмм?е?|тг|telegram)"
                r"(?: (?:документ|файл|текст|рецепт))?", q):
            status = "Хорошо. Подпиши файл «для колонки» или начни сообщение со слов «для колонки» и двоеточия."
        if not follow and not material and GET_FILE.search(q) and re.search(r"\b(?:отправил[аи]?|прислал[аи]?|скинул[аи]?|переслал[аи]?)\b", q):
            status = "Напиши мне в личном Телеграме «передай последний файл на колонку» или добавь подпись «для колонки»."
        if status:
            # The audio adapter expects a handle even for a local reply.
            # A placeholder is never passed to Codex.
            return {"text": status, "thread": ref or str(uuid.uuid4())}
        if room.get("pending"):
            return {"error": "Миди ещё обрабатывает предыдущую реплику."}
        token = uuid.uuid4().hex
        room["pending"] = token
        write(c, KEY, room)

    result = {}
    try:
        prompt = (prefix or voice_history.PREFIX) + words
        if material and (not room.get("presented") or room.get("long_file")):
            data = (knowledge.document_parts(material["digest"], words)
                    if "digest" in material else material)
            prompt += voice_history.MATERIAL + json.dumps(data, ensure_ascii=False)
            room["presented"] = True
            room["long_file"] = data.get("всего_частей", 0) > 3
        result = run(prompt, ref)
    finally:
        with state() as (c, latest):
            stale = latest.get("pending") != token
            if not stale:
                latest.pop("pending")
                if result.get("thread"):
                    latest["ref"] = result["thread"]
                    if material:
                        latest.update(presented=room["presented"],long_file=room["long_file"])
                write(c, KEY, latest)
    if stale:
        return {"error": "Разговор сменился во время ответа. Старый ответ пропущен."}
    if telegram and result.get("text"):
        result["text"] = "Миди · общий разговор · /separate\n\n" + result["text"]
    return result
