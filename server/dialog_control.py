"""Local conversation controls. Only match a whole, direct request."""
import re

_CHAT = r"(?:чат|диалог|разговор)"
_END = rf"(?:закончи|закрой|заверши|завершай) (?:(?:этот|текущий|наш|нынешний) )?{_CHAT}"
_START = r"(?:начни|открой|создай|заведи|начнем|создадим|откроем)"
_NEW = rf"(?:{_START} )?новый {_CHAT}"
_RESET = re.compile(
    rf"(?:(?:пожалуйста|давай) )?(?:"
    rf"{_END}(?: (?:и |а потом |затем )?(?:{_NEW}|{_START} новый))?"
    rf"|{_NEW}|(?:начни|начнем) (?:{_CHAT} )?с чистого листа"
    rf"|(?:сбрось|очисти) (?:текущий )?контекст"
    rf")(?: пожалуйста)?"
)


def new_dialog(text):
    q = " ".join(text.casefold().replace("ё", "е").split())
    if q == "/new":
        return True
    q = re.sub(r"[\s.,!?…:;–—-]+", " ", q).strip()
    q = re.sub(r"^(?:джарвис|jarvis) ", "", q)
    return bool(_RESET.fullmatch(q))
