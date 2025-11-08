import os
import re
from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN не задан в .env")

# Безопасный парсинг chat_id (на случай inline-комментария или пробела)
_manager_raw = os.getenv("MANAGER_CHAT_ID", "").strip()
if _manager_raw:
    _manager_raw = _manager_raw.split("#", 1)[0].strip()
MANAGER_CHAT_ID = int(_manager_raw) if _manager_raw else None

REPORT_FORMAT = os.getenv("REPORT_FORMAT", "pdf").lower()
if REPORT_FORMAT not in {"pdf", "xlsx", "csv"}:
    REPORT_FORMAT = "pdf"

PHOTOS_MAX = int(os.getenv("PHOTOS_MAX", "5"))

def _parse_ints_csv(raw: str) -> set[int]:
    if not raw:
        return set()
    raw = raw.split("#", 1)[0].strip()
    tokens = re.split(r"[,\s]+", raw)
    out = set()
    for t in tokens:
        t = t.strip()
        if t and re.fullmatch(r"-?\d+", t):
            try:
                out.add(int(t))
            except Exception:
                pass
    return out

# Доступ к боту
ALLOWED_USER_IDS = _parse_ints_csv(os.getenv("ALLOWED_USER_IDS", ""))  # пусто — значит всем
# Менеджеры (видят «Все диагностики»)
MANAGER_USER_IDS = _parse_ints_csv(os.getenv("MANAGER_USER_IDS", ""))

# Redis DSN для FSM и истории (FSM уже на Redis; история будет использовать этот же DSN)
REDIS_DSN = os.getenv("REDIS_DSN", "").strip()

# Лимиты истории
HISTORY_MAX_PER_USER = int(os.getenv("HISTORY_MAX_PER_USER", "100"))
HISTORY_MAX_GLOBAL = int(os.getenv("HISTORY_MAX_GLOBAL", "5000"))
HISTORY_PAGE_SIZE = int(os.getenv("HISTORY_PAGE_SIZE", "5"))