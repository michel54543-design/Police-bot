"""Проверка сообщений после прохождения капчи."""
import json
import logging
import re
import time
import unicodedata
from pathlib import Path

STATE = Path(__file__).with_name("newcomers.json")
DAY = 86400


def load():
    try:
        return {key: float(end) for key, end in json.loads(STATE.read_text()).items()
                if float(end) > time.time()}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, AttributeError, TypeError):
        logging.exception("Cannot restore newcomer restrictions")
        return {}


expires = load()


def record(chat_id, user_id):
    now = time.time()
    for key in list(expires):
        if expires[key] <= now:
            del expires[key]
    expires[f"{chat_id}:{user_id}"] = now + DAY
    try:
        tmp = STATE.with_suffix(".tmp")
        tmp.write_text(json.dumps(expires))
        tmp.replace(STATE)
    except OSError:
        logging.exception("Cannot save newcomer restrictions")


def active(chat_id, user_id):
    return expires.get(f"{chat_id}:{user_id}", 0) > time.time()


def vacancy(text):
    text = unicodedata.normalize("NFKC", text).casefold().replace("ё", "е")
    text = " ".join(re.sub(r"[\u200b-\u200f\ufeff]", "", text).split())
    return all(re.search(pattern, text) for pattern in (
        r"\bваканси[яию]|\bтребуется\s+менеджер\s+чата",
        r"\b(?:оплата|зарплата|заработок|доход)\b",
        r"\b(?:пиши|пишите|обращайтесь|откликнуться)\b.{0,30}(?:@|t\.me/)[a-z0-9_]{2,29}bot\b",
    ))


def restricted(message, bot_username):
    if message.forward_origin:
        return True
    allowed = {x.lower() for x in (bot_username, message.from_user.username) if x}
    for entity in [*(message.entities or []), *(message.caption_entities or [])]:
        if entity.type in ("url", "text_link", "email"):
            return True
        if entity.type == "text_mention" and entity.user.id != message.from_user.id:
            return True
    text = message.text or message.caption or ""
    if re.search(r"(?i)\b(?:https?://|tg://|www\.|t\.me/)", text):
        return True
    return any(name.lower() not in allowed for name in
               re.findall(r"(?<!\w)@([a-zA-Z0-9_]{3,32})\b", text))
