import json
from pathlib import Path
from functools import lru_cache
from typing import List, Dict

DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "questions.json"

@lru_cache(maxsize=1)
def _load_questions() -> List[Dict]:
    try:
        with open(DATA_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        raise RuntimeError(f"Не найден файл вопросов: {DATA_PATH}")
    except json.JSONDecodeError as e:
        raise RuntimeError(f"Ошибка в JSON {DATA_PATH}: {e}")

def get_questions_by_mode(mode: str) -> List[Dict]:
    all_q = _load_questions()
    return [q for q in all_q if mode in q.get("modes", []) and q.get("active", True)]

def get_question_by_id(qid: str) -> Dict | None:
    for q in _load_questions():
        if q["id"] == qid:
            return q
    return None
