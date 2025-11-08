# app/handlers/diagnostic.py
import re
import json
import time
import asyncio
from datetime import datetime

from aiogram import Router, F, Bot
from aiogram.types import Message, CallbackQuery, BufferedInputFile
from aiogram.fsm.context import FSMContext
from aiogram.filters import Command, BaseFilter
from aiogram.exceptions import TelegramBadRequest

from redis.asyncio import Redis

from app.states import Diagnostic, Manager, Auth, Profile
from app.keyboards import (
    answers_kb,
    waiting_photos_kb,
    review_kb,
    main_menu_kb,
    note_prompt_kb,
    history_list_kb,
    history_detail_kb,
    catalog_modes_kb,
    catalog_mode_kb,
    catalog_list_back_kb,
    manager_menu_kb,
    manager_filters_kb,
    manager_techs_kb,
    _filters_summary_text,
    pre_comment_kb,
)
from app.services.questions import get_questions_by_mode
from app.services.reporting.pdf import build_pdf
from app.services.reporting.xlsx import build_xlsx
from app.services.reporting.csv_builder import build_csv
from app.services.mgmt_notify import notify_management_robust
from app.services.tg_files import download_file_bytes
from app.config import (
    REPORT_FORMAT, PHOTOS_MAX, MANAGER_CHAT_ID, ALLOWED_USER_IDS, MANAGER_USER_IDS,
    REDIS_DSN, HISTORY_MAX_PER_USER, HISTORY_MAX_GLOBAL, HISTORY_PAGE_SIZE
)

router = Router()

# ---------- Доступ ----------
class IsAllowedUser(BaseFilter):
    def __init__(self, allowed_ids: set[int]):
        self.allowed_ids = allowed_ids

    async def __call__(self, event) -> bool:
        if not self.allowed_ids:
            return True
        uid = None
        if isinstance(event, Message) and event.from_user:
            uid = event.from_user.id
        elif isinstance(event, CallbackQuery) and event.from_user:
            uid = event.from_user.id
        return bool(uid and uid in self.allowed_ids)

router.message.filter(IsAllowedUser(ALLOWED_USER_IDS))
router.callback_query.filter(IsAllowedUser(ALLOWED_USER_IDS))

def _is_manager(user_id: int) -> bool:
    return bool(MANAGER_USER_IDS) and (user_id in MANAGER_USER_IDS)

MODE_HUMAN = {
    "full": "Полная диагностика",
    "brakes": "Диагностика тормозов",
    "short": "Краткая диагностика",
}

# Быстрые пресеты комментариев
PRESET_TEXTS = {
    "wear": "Сильный износ",
    "leak": "Подтёки",
    "adjust": "Требуется регулировка",
}

def _sanitize_filename(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", s or "")

def _progress_text(idx: int, total: int, category: str, text: str) -> str:
    cat = f"{category}" if category else ""
    return f"Вопрос {idx}/{total} • {cat}\n{text}"

def _gen_report_id(user_id: int) -> str:
    now = datetime.now()
    date_part = now.strftime("%Y%m%d")
    seq = int(now.strftime("%H%M%S%f")) % 1_000_000
    return f"DIAG-{date_part}-{seq:06d}"

async def _send_or_edit(target, text: str, reply_markup=None):
    if isinstance(target, CallbackQuery):
        try:
            await target.message.edit_text(text, reply_markup=reply_markup)
        except TelegramBadRequest:
            await target.message.answer(text, reply_markup=reply_markup)
    else:
        await target.answer(text, reply_markup=reply_markup)

# ---------- История (Redis + фолбэк в память) ----------
_history_r: Redis | None = None
_MEM_REPORTS: dict[str, dict] = {}
_MEM_USER_LIST: dict[int, list[str]] = {}
_MEM_ALL_LIST: list[str] = []

async def _get_history_redis() -> Redis | None:
    global _history_r
    if _history_r is not None:
        return _history_r
    dsn = REDIS_DSN
    if not dsn:
        _history_r = None
        return None
    try:
        _history_r = Redis.from_url(dsn)
        await _history_r.ping()
        return _history_r
    except Exception:
        _history_r = None
        return None

def _json_loads_bytes(b: bytes | str | None) -> dict | None:
    if not b:
        return None
    if isinstance(b, (bytes, bytearray)):
        try:
            return json.loads(b.decode("utf-8"))
        except Exception:
            return None
    try:
        return json.loads(b)
    except Exception:
        return None

async def history_save(report: dict):
    r = await _get_history_redis()
    rid = report["report_id"]
    uid = int(report.get("user_id", 0) or report.get("technician", {}).get("user_id", 0))
    if r:
        try:
            pipe = r.pipeline()
            pipe.set(f"history:report:{rid}", json.dumps(report, ensure_ascii=False))
            pipe.lpush(f"history:user:{uid}:reports", rid)
            pipe.ltrim(f"history:user:{uid}:reports", 0, HISTORY_MAX_PER_USER - 1)
            pipe.lpush("history:all:reports", rid)
            pipe.ltrim("history:all:reports", 0, HISTORY_MAX_GLOBAL - 1)
            await pipe.execute()
            return
        except Exception:
            pass
    # fallback in-memory
    _MEM_REPORTS[rid] = report
    ul = _MEM_USER_LIST.setdefault(uid, [])
    ul.insert(0, rid)
    del ul[HISTORY_MAX_PER_USER:]
    _MEM_ALL_LIST.insert(0, rid)
    del _MEM_ALL_LIST[HISTORY_MAX_GLOBAL:]

async def history_get(rid: str) -> dict | None:
    r = await _get_history_redis()
    if r:
        try:
            s = await r.get(f"history:report:{rid}")
            return _json_loads_bytes(s)
        except Exception:
            pass
    return _MEM_REPORTS.get(rid)

async def history_list_user(uid: int, page: int, page_size: int = HISTORY_PAGE_SIZE):
    r = await _get_history_redis()
    if r:
        try:
            key = f"history:user:{uid}:reports"
            total = await r.llen(key)
            start = max((page - 1), 0) * page_size
            end = start + page_size - 1
            ids_b = await r.lrange(key, start, end)
            ids = [i.decode() if isinstance(i, (bytes, bytearray)) else str(i) for i in ids_b]
            items: list[dict] = []
            if ids:
                payloads = await r.mget([f"history:report:{i}" for i in ids])
                for p in payloads:
                    obj = _json_loads_bytes(p)
                    if obj:
                        items.append(obj)
            pages = (total + page_size - 1) // page_size if total else 1
            return items, int(total), int(pages)
        except Exception:
            pass
    # fallback
    ids = _MEM_USER_LIST.get(uid, [])
    total = len(ids)
    start = max(page - 1, 0) * page_size
    end = start + page_size
    slice_ids = ids[start:end]
    items = [(_MEM_REPORTS.get(i) or {}) for i in slice_ids]
    pages = (total + page_size - 1) // page_size if total else 1
    return items, total, pages

async def history_list_all(page: int, page_size: int = HISTORY_PAGE_SIZE):
    r = await _get_history_redis()
    if r:
        try:
            key = "history:all:reports"
            total = await r.llen(key)
            start = max((page - 1), 0) * page_size
            end = start + page_size - 1
            ids_b = await r.lrange(key, start, end)
            ids = [i.decode() if isinstance(i, (bytes, bytearray)) else str(i) for i in ids_b]
            items: list[dict] = []
            if ids:
                payloads = await r.mget([f"history:report:{i}" for i in ids])
                for p in payloads:
                    obj = _json_loads_bytes(p)
                    if obj:
                        items.append(obj)
            pages = (total + page_size - 1) // page_size if total else 1
            return items, int(total), int(pages)
        except Exception:
            pass
    # fallback
    total = len(_MEM_ALL_LIST)
    start = max(page - 1, 0) * page_size
    end = start + page_size
    slice_ids = _MEM_ALL_LIST[start:end]
    items = [(_MEM_REPORTS.get(i) or {}) for i in slice_ids]
    pages = (total + page_size - 1) // page_size if total else 1
    return items, total, pages

def _format_report_line(item: dict) -> str:
    dt = item.get("created_at", "-")
    plate = (item.get("vehicle", {}) or {}).get("plate", "-")
    mode_h = item.get("mode_human", "-")
    counts = item.get("counts", {}) or {}
    rn = counts.get("replace_now", 0)
    att = counts.get("attention", 0)
    ok = counts.get("ok", 0)
    rid = item.get("report_id", "")
    return f"• {dt} | {plate} | {mode_h} | К замене: {rn} / Контроль: {att} / Ок: {ok} | ID: {rid}"

# ---------- Профиль: UI ----------
def _profile_kb():
    from aiogram.utils.keyboard import InlineKeyboardBuilder
    from aiogram.types import InlineKeyboardButton
    kb = InlineKeyboardBuilder()
    kb.row(
        InlineKeyboardButton(text="✏️ Изменить ФИО", callback_data="prof:edit:fio"),
        InlineKeyboardButton(text="✏️ Изменить смену", callback_data="prof:edit:shift"),
    )
    kb.row(
        InlineKeyboardButton(text="📝 Заметка: добавить/изменить", callback_data="prof:edit:note"),
        InlineKeyboardButton(text="🧹 Очистить заметку", callback_data="prof:clear:note"),
    )
    kb.row(InlineKeyboardButton(text="🏠 В меню", callback_data="menu:home"))
    return kb.as_markup()

async def _render_profile(cb_or_msg, state: FSMContext):
    data = await state.get_data()
    profile = data.get("user_profile", {}) or {}
    fio = profile.get("fio") or "-"
    shift = profile.get("shift") or "-"
    note = profile.get("note") or "-"
    user = cb_or_msg.from_user if isinstance(cb_or_msg, (Message, CallbackQuery)) else None
    uname = user.username if user else ""
    uid = user.id if user else ""

    text = (
        "👤 Профиль\n"
        f"ФИО: <b>{fio}</b>\n"
        f"Смена: <b>{shift}</b>\n"
        f"Telegram: @{uname} | ID: {uid}\n"
        f"Моя заметка: {note}"
    )
    await _send_or_edit(cb_or_msg, text, reply_markup=_profile_kb())

@router.message(Command("profile"))
async def cmd_profile(message: Message, state: FSMContext):
    await _render_profile(message, state)

@router.callback_query(F.data == "menu:profile")
async def menu_profile(cb: CallbackQuery, state: FSMContext):
    await _render_profile(cb, state)
    await cb.answer()

@router.callback_query(F.data == "prof:clear:note")
async def profile_clear_note(cb: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    profile = data.get("user_profile", {}) or {}
    profile["note"] = None
    await state.update_data(user_profile=profile)
    await _render_profile(cb, state)
    await cb.answer("Заметка очищена")

@router.callback_query(F.data == "prof:edit:fio")
async def profile_edit_fio(cb: CallbackQuery, state: FSMContext):
    await state.set_state(Profile.editing_name)
    await cb.message.answer("Введите новое ФИО (текстом). Для отмены — /cancel")
    await cb.answer()

@router.message(Profile.editing_name)
async def profile_edit_fio_receive(message: Message, state: FSMContext):
    fio = (message.text or "").strip()
    if not fio:
        await message.answer("ФИО не должно быть пустым. Введите ещё раз:")
        return
    data = await state.get_data()
    profile = data.get("user_profile", {}) or {}
    profile["fio"] = fio
    await state.update_data(user_profile=profile)
    await state.set_state()
    await message.answer("ФИО обновлено.")
    await _render_profile(message, state)

@router.callback_query(F.data == "prof:edit:shift")
async def profile_edit_shift(cb: CallbackQuery, state: FSMContext):
    await state.set_state(Profile.editing_shift)
    await cb.message.answer("Введите вашу смену (например: 1-я / 2-я / дневная). Для отмены — /cancel")
    await cb.answer()

@router.message(Profile.editing_shift)
async def profile_edit_shift_receive(message: Message, state: FSMContext):
    shift = (message.text or "").strip()
    if not shift:
        await message.answer("Смена не должна быть пустой. Введите ещё раз:")
        return
    data = await state.get_data()
    profile = data.get("user_profile", {}) or {}
    profile["shift"] = shift
    await state.update_data(user_profile=profile)
    await state.set_state()
    await message.answer("Смена обновлена.")
    await _render_profile(message, state)

@router.callback_query(F.data == "prof:edit:note")
async def profile_edit_note(cb: CallbackQuery, state: FSMContext):
    await state.set_state(Profile.editing_note)
    await cb.message.answer("Отправьте текст заметки одним сообщением. Для удаления используйте кнопку «Очистить заметку». Для отмены — /cancel")
    await cb.answer()

@router.message(Profile.editing_note)
async def profile_edit_note_receive(message: Message, state: FSMContext):
    note = (message.text or "").strip()
    data = await state.get_data()
    profile = data.get("user_profile", {}) or {}
    profile["note"] = note
    await state.update_data(user_profile=profile)
    await state.set_state()
    await message.answer("Заметка обновлена.")
    await _render_profile(message, state)

# ---------- Старт диагностики (перехват запуска режима) ----------
@router.callback_query(F.data.startswith("mode:"))
async def choose_mode(cb: CallbackQuery, state: FSMContext):
    mode = cb.data.split(":")[1]
    data = await state.get_data()
    profile = data.get("user_profile") or {}
    fio_ok = bool(profile.get("fio"))
    shift_ok = bool(profile.get("shift"))

    await state.update_data(pending_mode=mode)

    if not (fio_ok and shift_ok):
        await state.set_state(Auth.collecting_name)
        await cb.answer()
        await cb.message.answer("Перед началом укажите, пожалуйста, ваше ФИО:")
        try:
            await cb.message.edit_reply_markup()
        except Exception:
            pass
        return

    await state.set_state(Auth.collecting_pre_comment)
    await cb.answer()
    await cb.message.answer(
        "Добавить комментарий перед началом работы? "
        "Отправьте текст одним сообщением или нажмите «Пропустить».",
        reply_markup=pre_comment_kb()
    )
    try:
        await cb.message.edit_reply_markup()
    except Exception:
        pass

# ---------- Основной поток диагностики ----------
@router.message(Diagnostic.collecting_plate)
async def collect_plate(message: Message, state: FSMContext):
    plate = (message.text or "").strip()
    await state.update_data(vehicle={"plate": plate})
    await state.set_state(Diagnostic.collecting_mileage)
    await message.answer("Введите пробег (км):")

@router.message(Diagnostic.collecting_mileage)
async def collect_mileage(message: Message, state: FSMContext):
    digits = re.sub(r"[^\d]", "", message.text or "")
    if not digits:
        await message.answer("Пожалуйста, введите целое число (км).")
        return
    mileage = int(digits)
    data = await state.get_data()
    vehicle = data.get("vehicle", {}) or {}
    vehicle["mileage"] = mileage
    mode = data.get("mode") or data.get("pending_mode")
    await state.update_data(mode=mode, pending_mode=None)

    questions = get_questions_by_mode(mode)
    if not questions:
        await message.answer("Для выбранного режима нет вопросов. Нажмите /start и выберите другой режим.")
        await state.clear()
        return

    await state.update_data(vehicle=vehicle, questions=questions, index=0, responses=[])
    await state.set_state(Diagnostic.asking_question)
    await ask_current_question(message, state)

async def ask_current_question(message_or_cb, state: FSMContext):
    data = await state.get_data()
    idx = data.get("index", 0)
    questions = data["questions"]
    total = len(questions)
    if idx >= total:
        await go_next(message_or_cb, state)
        return
    q = questions[idx]
    header = _progress_text(idx + 1, total, q.get("category", ""), q["text"])
    can_back = idx > 0
    await _send_or_edit(message_or_cb, header, reply_markup=answers_kb(q, can_back))

@router.callback_query(F.data == "nav:resume")
async def resume_draft(cb: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    paused = data.get("paused_draft")

    if paused:
        await state.update_data(
            mode=paused.get("mode"),
            vehicle=paused.get("vehicle", {}),
            questions=paused.get("questions", []),
            index=paused.get("index", 0),
            responses=paused.get("responses", []),
            current_response=paused.get("current_response"),
            awaiting_note_for_last=paused.get("awaiting_note_for_last", False),
            album_buffers=paused.get("album_buffers", {}),
            paused_draft=None,
        )
        if paused.get("current_response"):
            await state.set_state(Diagnostic.waiting_photos)
            await _send_or_edit(cb, "Продолжим загрузку фото.\nПришлите 1–5 фото и нажмите «Готово».", reply_markup=waiting_photos_kb())
        elif paused.get("awaiting_note_for_last"):
            last_resp = (paused.get("responses") or [])[-1] if paused.get("responses") else None
            last_code = last_resp.get("answer_code") if last_resp else None
            show_presets = bool(last_code and last_code != "OK")
            allow_opt = bool(last_code == "ATTENTION")
            await state.set_state(Diagnostic.asking_question)
            await _send_or_edit(
                cb, "Добавить комментарий к ответу?",
                reply_markup=note_prompt_kb(show_presets=show_presets, allow_optional_photos=allow_opt)
            )
        elif paused.get("index", 0) < len(paused.get("questions", [])):
            await state.set_state(Diagnostic.asking_question)
            await ask_current_question(cb, state)
        else:
            await state.set_state(Diagnostic.review)
            await show_review(cb, state)
        await cb.answer("Черновик восстановлен.")
        return

    if not data.get("questions"):
        await cb.answer("Черновик не найден.", show_alert=True)
        return
    if data.get("current_response"):
        await state.set_state(Diagnostic.waiting_photos)
        await _send_or_edit(cb, "Продолжим загрузку фото.\nПришлите 1–5 фото и нажмите «Готово».", reply_markup=waiting_photos_kb())
    elif data.get("index", 0) < len(data.get("questions", [])):
        await state.set_state(Diagnostic.asking_question)
        await ask_current_question(cb, state)
    else:
        await state.set_state(Diagnostic.review)
        await show_review(cb, state)
    await cb.answer("Продолжаем черновик.")

@router.callback_query(F.data == "nav:pause")
async def pause_flow(cb: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    paused = {
        "mode": data.get("mode"),
        "vehicle": data.get("vehicle", {}),
        "questions": list(data.get("questions", [])),
        "index": int(data.get("index", 0)),
        "responses": list(data.get("responses", [])),
        "current_response": data.get("current_response"),
        "awaiting_note_for_last": bool(data.get("awaiting_note_for_last", False)),
        "album_buffers": dict(data.get("album_buffers", {})),
        "paused_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }
    await state.update_data(paused_draft=paused)
    await state.set_state(Diagnostic.paused)
    await _send_or_edit(
        cb,
        "Диагностика поставлена на паузу. Черновик сохранён. Можно продолжить в любое время.",
        reply_markup=main_menu_kb(has_draft=True, is_manager=_is_manager(cb.from_user.id)),
    )
    await cb.answer("Пауза.")

@router.callback_query(F.data.startswith("ans:"))
async def on_answer(cb: CallbackQuery, state: FSMContext):
    _, qid, ans_idx = cb.data.split(":")
    ans_idx = int(ans_idx)
    data = await state.get_data()
    idx = data.get("index", 0)
    questions = data["questions"]
    if idx >= len(questions):
        await cb.answer()
        return
    current_q = questions[idx]
    if current_q["id"] != qid:
        await cb.answer()
        return

    answer = current_q["answers"][ans_idx]
    partial = {
        "question_id": current_q["id"],
        "question": current_q["text"],
        "category": current_q.get("category", ""),
        "answer_label": answer["label"],
        "answer_code": answer["code"],
        "photos": [],
    }

    # Обязательные фото для REPLACE_NOW
    if answer["code"] == "REPLACE_NOW" and answer.get("requires_photo", True):
        await state.update_data(current_response=partial)
        await state.set_state(Diagnostic.waiting_photos)
        await _send_or_edit(
            cb,
            "Вы выбрали пункт, требующий замены.\nПришлите 1–5 фото (можно несколькими сообщениями или альбомом). "
            "Когда закончите — нажмите «Готово».",
            reply_markup=waiting_photos_kb(),
        )
        await cb.answer()
        return

    # Ответ без обязательных фото: комментарий + (для ATTENTION) опциональные фото
    responses = data.get("responses", [])
    responses.append(partial)
    await state.update_data(
        responses=responses,
        index=idx + 1,
        awaiting_note_for_last=True
    )
    show_presets = (answer["code"] != "OK")
    allow_opt = (answer["code"] == "ATTENTION")
    await _send_or_edit(
        cb,
        "Добавить комментарий к ответу?",
        reply_markup=note_prompt_kb(show_presets=show_presets, allow_optional_photos=allow_opt)
    )
    await cb.answer()

@router.callback_query(F.data == "note:optphoto")
async def note_optphoto(cb: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    responses = data.get("responses", [])
    if not responses:
        await cb.answer()
        return
    last = dict(responses[-1])
    last["photos"] = list(last.get("photos", []))
    last["optional_mode"] = True
    last["photos_required"] = False
    await state.update_data(current_response=last, awaiting_note_for_last=False)
    await state.set_state(Diagnostic.waiting_photos)
    await _send_or_edit(cb, "Добавьте фото (опционально). Когда закончите — нажмите «Готово».", reply_markup=waiting_photos_kb())
    await cb.answer("Опциональные фото")

@router.callback_query(F.data == "note:add")
async def note_add(cb: CallbackQuery, state: FSMContext):
    cur_state = await state.get_state()
    context = "photos" if cur_state == Diagnostic.waiting_photos.state else "answer"
    await state.update_data(note_context=context, awaiting_note_for_last=False)
    await _send_or_edit(cb, "Отправьте текст комментария одним сообщением.\nДля отмены — /cancel")
    await state.set_state(Diagnostic.waiting_note)
    await cb.answer()

@router.callback_query(F.data == "note:skip")
async def note_skip(cb: CallbackQuery, state: FSMContext):
    await state.update_data(awaiting_note_for_last=False)
    await go_next(cb, state)
    await cb.answer()

@router.callback_query(F.data.startswith("note:preset:"))
async def note_preset(cb: CallbackQuery, state: FSMContext):
    code = cb.data.split(":")[2]
    text = PRESET_TEXTS.get(code)
    if not text:
        await cb.answer()
        return
    cur_state = await state.get_state()
    data = await state.get_data()

    if cur_state == Diagnostic.waiting_photos.state:
        cr = data.get("current_response") or {}
        note_prev = cr.get("note", "")
        cr["note"] = f"{note_prev}; {text}" if note_prev else text
        await state.update_data(current_response=cr)
        await cb.answer("Комментарий добавлен.")
        return

    responses = data.get("responses", [])
    if responses:
        note_prev = responses[-1].get("note", "")
        responses[-1]["note"] = f"{note_prev}; {text}" if note_prev else text
        await state.update_data(responses=responses, awaiting_note_for_last=False)
    await cb.answer("Комментарий добавлен.")
    await go_next(cb, state)

@router.message(Diagnostic.waiting_note)
async def note_receive(message: Message, state: FSMContext):
    text = (message.text or "").strip()
    data = await state.get_data()
    context = data.get("note_context", "answer")

    if context == "photos":
        cr = data.get("current_response")
        if cr:
            cr["note"] = text if not cr.get("note") else f"{cr['note']}; {text}"
            await state.update_data(current_response=cr)
        await message.answer("Комментарий добавлен.", reply_markup=waiting_photos_kb())
        await state.set_state(Diagnostic.waiting_photos)
    else:
        responses = data.get("responses", [])
        if responses:
            responses[-1]["note"] = text if not responses[-1].get("note") else f"{responses[-1]['note']}; {text}"
            await state.update_data(responses=responses)
        await message.answer("Комментарий добавлен.")
        await state.set_state(Diagnostic.asking_question)
        await state.update_data(awaiting_note_for_last=False)
        await go_next(message, state)

# -------------------- Фото и альбомы --------------------
async def _finalize_album(message: Message, state: FSMContext, album_id: str, last_seen: float):
    await asyncio.sleep(0.8)
    data = await state.get_data()
    album_buffers = data.get("album_buffers", {}) or {}
    buf = album_buffers.get(album_id)
    if not buf or buf.get("last_seen") != last_seen:
        return
    cr = data.get("current_response")
    if not cr:
        album_buffers.pop(album_id, None)
        await state.update_data(album_buffers=album_buffers)
        return
    photos = cr.get("photos", [])
    available = max(PHOTOS_MAX - len(photos), 0)
    to_add = buf.get("files", [])[:available]
    cr["photos"] = photos + to_add
    album_buffers.pop(album_id, None)
    await state.update_data(current_response=cr, album_buffers=album_buffers)
    ignored = len(buf.get("files", [])) - len(to_add)
    total_now = len(cr["photos"])
    txt = f"Принято {len(to_add)} фото альбома ({total_now}/{PHOTOS_MAX})."
    if ignored > 0:
        txt += " Лимит достигнут, лишние фото проигнорированы."
    await message.answer(txt, reply_markup=waiting_photos_kb())

@router.message(Diagnostic.waiting_photos, F.photo)
async def on_photo(message: Message, state: FSMContext):
    data = await state.get_data()
    cr = data.get("current_response")
    if not cr:
        return

    # Альбом
    if message.media_group_id:
        album_id = str(message.media_group_id)
        album_buffers = data.get("album_buffers", {}) or {}
        buf = album_buffers.get(album_id, {"files": [], "last_seen": 0.0})
        file_id = message.photo[-1].file_id
        if file_id not in buf["files"]:
            buf["files"].append(file_id)
        buf["last_seen"] = time.time()
        album_buffers[album_id] = buf
        await state.update_data(album_buffers=album_buffers)
        asyncio.create_task(_finalize_album(message, state, album_id, buf["last_seen"]))
        return

    # Обычное фото
    photos = cr.get("photos", [])
    if len(photos) >= PHOTOS_MAX:
        await message.answer(f"Достигнут лимит фото ({PHOTOS_MAX}). Нажмите «Готово».", reply_markup=waiting_photos_kb())
        return
    file_id = message.photo[-1].file_id
    photos.append(file_id)
    cr["photos"] = photos
    await state.update_data(current_response=cr)
    await message.answer(f"Фото принято ({len(photos)}/{PHOTOS_MAX}). Ещё отправьте фото или нажмите «Готово».", reply_markup=waiting_photos_kb())

@router.callback_query(Diagnostic.waiting_photos, F.data == "photos:done")
async def photos_done(cb: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    cr = data.get("current_response", {})
    photos = cr.get("photos", [])
    optional_mode = bool(cr.get("optional_mode"))
    photos_required = bool(cr.get("photos_required", True))

    # Обязательные фото (REPLACE_NOW) — минимум одно
    if not optional_mode and photos_required and len(photos) == 0:
        await cb.answer("Нужно минимум 1 фото.", show_alert=True)
        return

    responses = data.get("responses", [])
    idx = data.get("index", 0)

    if optional_mode:
        if responses:
            updated = {k: v for k, v in cr.items() if k not in {"optional_mode", "photos_required"}}
            responses[-1] = updated
        await state.update_data(responses=responses, current_response=None, awaiting_note_for_last=False)
        await cb.answer("Фото сохранены.")
        await state.set_state(Diagnostic.asking_question)
        await go_next(cb, state)
        return

    responses.append(cr)
    await state.update_data(responses=responses, index=idx + 1, current_response=None)
    await cb.answer("Фото сохранены.")
    await state.set_state(Diagnostic.asking_question)
    await go_next(cb, state)

@router.callback_query(F.data == "nav:back_from_photos")
async def back_from_photos(cb: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    cr = data.get("current_response")
    if not cr:
        await cb.answer()
        return

    if cr.get("optional_mode"):
        await state.update_data(current_response=None, awaiting_note_for_last=True)
        responses = data.get("responses", [])
        last = responses[-1] if responses else {}
        show_presets = last.get("answer_code") != "OK"
        allow_opt = last.get("answer_code") == "ATTENTION"
        await state.set_state(Diagnostic.asking_question)
        await _send_or_edit(
            cb,
            "Добавить комментарий к ответу?",
            reply_markup=note_prompt_kb(show_presets=show_presets, allow_optional_photos=allow_opt)
        )
        await cb.answer("Назад.")
        return

    await state.update_data(current_response=None)
    await state.set_state(Diagnostic.asking_question)
    await ask_current_question(cb, state)
    await cb.answer("Назад к ответам.")

@router.callback_query(F.data == "nav:skip")
async def skip_question(cb: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    idx = data.get("index", 0)
    questions = data["questions"]
    if idx >= len(questions):
        await cb.answer()
        return
    q = questions[idx]
    if q.get("required", False):
        await cb.answer("Этот вопрос обязательный, пропустить нельзя.", show_alert=True)
        return
    responses = data.get("responses", [])
    responses.append({
        "question_id": q["id"],
        "question": q["text"],
        "category": q.get("category", ""),
        "answer_label": "Пропущено",
        "answer_code": "NA",
        "photos": []
    })
    await state.update_data(responses=responses, index=idx + 1)
    await cb.answer("Пропущено.")
    await go_next(cb, state)

@router.callback_query(F.data == "nav:back")
async def go_back(cb: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    idx = data.get("index", 0)
    if idx <= 0:
        await cb.answer()
        return
    responses = data.get("responses", [])
    if responses:
        responses.pop()
    await state.update_data(responses=responses, index=idx - 1, awaiting_note_for_last=False)
    await cb.answer("Назад.")
    await ask_current_question(cb, state)

@router.callback_query(F.data == "nav:review")
async def go_review(cb: CallbackQuery, state: FSMContext):
    await state.set_state(Diagnostic.review)
    await show_review(cb, state)

@router.callback_query(F.data == "nav:cancel")
@router.message(Command("cancel"))
async def cancel_flow(event, state: FSMContext):
    cur_state = await state.get_state()
    msg = event.message if isinstance(event, CallbackQuery) else event
    data = await state.get_data()

    # Отмена во время ввода комментария — мягкий откат
    if cur_state == Diagnostic.waiting_note.state:
        context = data.get("note_context", "answer")
        if context == "photos":
            await state.set_state(Diagnostic.waiting_photos)
            await msg.answer("Комментарий отменён. Возвращаюсь к добавлению фото.", reply_markup=waiting_photos_kb())
            return
        else:
            responses = data.get("responses", [])
            idx = data.get("index", 0)
            if responses:
                responses.pop()
            new_idx = max(idx - 1, 0)
            await state.update_data(responses=responses, index=new_idx, awaiting_note_for_last=False)
            await state.set_state(Diagnostic.asking_question)
            await msg.answer("Комментарий отменён. Вернёмся к выбору ответа.")
            await ask_current_question(msg, state)
            return

    # Отмена на экране «Добавить комментарий?» — мягкий откат
    if cur_state == Diagnostic.asking_question.state and data.get("awaiting_note_for_last"):
        responses = data.get("responses", [])
        idx = data.get("index", 0)
        if responses:
            responses.pop()
        new_idx = max(idx - 1, 0)
        await state.update_data(responses=responses, index=new_idx, awaiting_note_for_last=False)
        await msg.answer("Комментарий отменён. Вернёмся к выбору ответа.")
        await ask_current_question(msg, state)
        return

    # Полная отмена с сохранением paused черновика и профиля
    paused = data.get("paused_draft")
    profile = data.get("user_profile")
    await state.clear()
    if paused:
        await state.update_data(paused_draft=paused)
    if profile:
        await state.update_data(user_profile=profile)

    await msg.answer("Диагностика отменена. Нажмите /start для возврата в меню.")

async def go_next(cb_or_msg, state: FSMContext):
    data = await state.get_data()
    idx = data.get("index", 0)
    questions = data["questions"]
    if idx >= len(questions):
        await state.set_state(Diagnostic.review)
        await show_review(
            cb_or_msg if isinstance(cb_or_msg, CallbackQuery) else None,
            state,
            cb_or_msg if isinstance(cb_or_msg, Message) else None,
        )
        return
    await ask_current_question(cb_or_msg, state)

async def show_review(cb: CallbackQuery | None, state: FSMContext, message: Message | None = None):
    data = await state.get_data()
    responses = data.get("responses", [])
    rn = [r for r in responses if r["answer_code"] == "REPLACE_NOW"]
    att = [r for r in responses if r["answer_code"] == "ATTENTION"]
    ok = [r for r in responses if r["answer_code"] == "OK"]
    text = (
        "Предпросмотр результата:\n"
        f"• К замене сейчас: {len(rn)}\n"
        f"• Под наблюдение: {len(att)}\n"
        f"• В норме: {len(ok)}\n\n"
        "Сформировать отчёт или вернуться к вопросам для правок."
    )
    if cb:
        await _send_or_edit(cb, text, reply_markup=review_kb())
        await cb.answer()
    elif message:
        await message.answer(text, reply_markup=review_kb())

# ---------- Формирование отчёта ----------
@router.callback_query(Diagnostic.review, F.data == "review:back")
async def review_back_to_questions(cb: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    questions = data.get("questions", [])
    responses = data.get("responses", [])
    new_index = min(len(responses), max(len(questions) - 1, 0))
    await state.update_data(index=new_index)
    await state.set_state(Diagnostic.asking_question)
    await ask_current_question(cb, state)
    await cb.answer("Назад к вопросам.")

@router.callback_query(Diagnostic.review, F.data == "report:build")
async def build_report_cb(cb: CallbackQuery, state: FSMContext, bot: Bot):
    data = await state.get_data()
    responses = data.get("responses", [])
    mode = data.get("mode")
    vehicle = data.get("vehicle", {}) or {}
    now = datetime.now().strftime("%Y-%m-%d %H:%M")

    rn = [r for r in responses if r["answer_code"] == "REPLACE_NOW"]
    att = [r for r in responses if r["answer_code"] == "ATTENTION"]
    ok = [r for r in responses if r["answer_code"] == "OK"]

    # Фото для PDF: для REPLACE_NOW и ATTENTION (опционально)
    for item in rn + att:
        fids = item.get("photos", [])[:PHOTOS_MAX]
        photo_bytes_list = []
        for fid in fids:
            try:
                b = await download_file_bytes(bot, fid)
                photo_bytes_list.append(b)
            except Exception:
                pass
        item["photo_bytes_list"] = photo_bytes_list

    profile = data.get("user_profile", {}) or {}
    user_fmt = (profile.get("report_format") or REPORT_FORMAT).lower()
    if user_fmt not in {"pdf", "xlsx", "csv"}:
        user_fmt = REPORT_FORMAT

    report_id = _gen_report_id(cb.from_user.id)

    tech_fio = profile.get("fio") or (cb.from_user.full_name or "").strip() or "-"
    tech_shift = profile.get("shift") or ""
    tech_username = cb.from_user.username or ""
    tech_user_id = cb.from_user.id
    pre_comment = data.get("prework_comment")

    filename_base = f"{report_id}_{_sanitize_filename(vehicle.get('plate','AUTO'))}_{mode}"

    if user_fmt == "pdf":
        report_data = {
            "report_id": report_id,
            "meta": {
                "plate": vehicle.get("plate", "-"),
                "mileage": vehicle.get("mileage", "-"),
                "mode_human": MODE_HUMAN.get(mode, mode),
                "created_at": now,
                "technician": {
                    "fio": tech_fio,
                    "shift": tech_shift,
                    "username": tech_username,
                    "user_id": tech_user_id,
                },
                "prework_comment": pre_comment or ""
            },
            "replace_now": rn,
            "attention": att,
            "ok": ok
        }
        file_bytes = build_pdf(report_data)
        file_name = f"{filename_base}.pdf"
    else:
        rows: list[dict] = []

        def add_rows(section: str, items: list[dict]):
            for r in items:
                rows.append({
                    "ID отчёта": report_id,
                    "Раздел": section,
                    "Категория": r.get("category", ""),
                    "Вопрос": r.get("question", ""),
                    "Ответ": r.get("answer_label", ""),
                    "Код": r.get("answer_code", ""),
                    "Комментарий": r.get("note", "")
                })

        add_rows("К замене сейчас", rn)
        add_rows("Под наблюдение", att)
        add_rows("В норме", ok)

        if user_fmt == "xlsx":
            file_bytes = build_xlsx(rows)
            file_name = f"{filename_base}.xlsx"
        else:
            file_bytes = build_csv(rows)
            file_name = f"{filename_base}.csv"

    # Отправляем пользователю
    input_file = BufferedInputFile(file_bytes, filename=file_name)
    sent = await cb.message.answer_document(input_file, caption="Отчёт сформирован ✅")
    doc_id = sent.document.file_id if sent.document else None

    # Сводка и пересылка в управленческий чат
    summary = (
        f"Новая диагностика\n"
        f"ID: {report_id}\n"
        f"Авто: {vehicle.get('plate','-')} | Пробег: {vehicle.get('mileage','-')} км\n"
        f"Режим: {MODE_HUMAN.get(mode, mode)}\n"
        f"К замене: {len(rn)} | Под наблюдение: {len(att)} | В норме: {len(ok)}\n"
        f"Исполнитель: {tech_fio} | {tech_shift} | @{tech_username} | ID: {tech_user_id}"
    )

    ok_mgmt = await notify_management_robust(
        bot=bot,
        manager_chat_id=MANAGER_CHAT_ID,
        summary_text=summary,
        src_chat_id=sent.chat.id,
        src_message_id=sent.message_id,
        file_id=doc_id,
        file_bytes=file_bytes,
        filename=file_name
    )

    # Сохраняем в историю
    try:
        await history_save({
            "report_id": report_id,
            "created_at": now,
            "created_ts": int(datetime.now().timestamp()),
            "user_id": tech_user_id,
            "username": tech_username,
            "technician": {
                "fio": tech_fio,
                "shift": tech_shift,
                "username": tech_username,
                "user_id": tech_user_id,
            },
            "vehicle": {"plate": vehicle.get("plate","-"), "mileage": vehicle.get("mileage","-")},
            "mode": mode,
            "mode_human": MODE_HUMAN.get(mode, mode),
            "counts": {"replace_now": len(rn), "attention": len(att), "ok": len(ok)},
            "format": user_fmt,
            "file_id": doc_id,
            "file_name": file_name,
            "summary": summary,
        })
    except Exception:
        pass

    if not ok_mgmt:
        await cb.message.answer(
            "⚠️ Не удалось отправить отчёт в управленческий чат. "
            "Проверьте, что бот добавлен в чат/канал и имеет право писать. "
            "Можно узнать chat_id командой /chatid из нужного чата."
        )

    await cb.answer("Готово.")
    # Сохраняем профиль, чистим остальное
    data_after = await state.get_data()
    profile_after = data_after.get("user_profile")
    await state.clear()
    if profile_after:
        await state.update_data(user_profile=profile_after)
    await cb.message.answer(
        "Можно начать новую диагностику:",
        reply_markup=main_menu_kb(has_draft=False, is_manager=_is_manager(cb.from_user.id))
    )

# ---------- Меню / История ----------
async def _render_my_reports(cb: CallbackQuery, page: int):
    items, total, pages = await history_list_user(cb.from_user.id, page)
    text_lines = [f"📂 Мои диагностики — страница {page}/{max(pages,1)}"]
    if not items:
        text_lines.append("Пока нет отчётов.")
    else:
        for it in items:
            text_lines.append(_format_report_line(it))
    await _send_or_edit(cb, "\n".join(text_lines), reply_markup=history_list_kb(items, "my", page, page > 1, page < pages))

@router.callback_query(F.data == "menu:home")
async def menu_home(cb: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    has_draft = bool(
        data.get("paused_draft")
        or data.get("questions")
        or data.get("current_response")
        or data.get("awaiting_note_for_last")
    )
    await _send_or_edit(
        cb,
        "Выберите режим:",
        reply_markup=main_menu_kb(has_draft=has_draft, is_manager=_is_manager(cb.from_user.id))
    )
    await cb.answer()

@router.callback_query(F.data == "menu:my_reports")
async def my_reports(cb: CallbackQuery):
    await _render_my_reports(cb, page=1)
    await cb.answer()

@router.callback_query(F.data.startswith("hist:list:my:page:"))
async def my_reports_page(cb: CallbackQuery):
    page = int(cb.data.split(":")[-1])
    await _render_my_reports(cb, page)
    await cb.answer()

@router.callback_query(F.data.startswith("hist:info:"))
async def hist_info(cb: CallbackQuery):
    _, _, rid, scope, page = cb.data.split(":")
    item = await history_get(rid)
    if not item:
        await cb.answer("Запись не найдена.", show_alert=True)
        return

    tech = item.get("technician", {}) or {}
    counts = item.get("counts", {}) or {}

    text = (
        f"📄 Отчёт № {item.get('report_id','-')}\n"
        f"Дата: {item.get('created_at','-')}\n"
        f"Авто: {item.get('vehicle',{}).get('plate','-')} | Пробег: {item.get('vehicle',{}).get('mileage','-')} км\n"
        f"Режим: {item.get('mode_human','-')}\n"
        f"К замене: {counts.get('replace_now',0)} | Контроль: {counts.get('attention',0)} | Ок: {counts.get('ok',0)}\n"
        f"Формат: {item.get('format','pdf').upper()}\n"
        f"Исполнитель: {tech.get('fio','-')} | {tech.get('shift','')} | @{tech.get('username','')} | ID: {tech.get('user_id','-')}"
    )
    await _send_or_edit(cb, text, reply_markup=history_detail_kb(rid, scope, int(page)))
    await cb.answer()

@router.callback_query(F.data.startswith("hist:dl:"))
async def hist_download(cb: CallbackQuery):
    rid = cb.data.split(":")[-1]
    item = await history_get(rid)
    if not item:
        await cb.answer("Отчёт не найден.", show_alert=True)
        return
    file_id = item.get("file_id")
    if not file_id:
        await cb.answer("Файл недоступен.", show_alert=True)
        return
    caption = f"Отчёт № {rid} — {item.get('vehicle',{}).get('plate','-')} ({item.get('mode_human','-')})"
    try:
        await cb.message.answer_document(file_id, caption=caption)
    except Exception:
        await cb.message.answer("Не удалось отправить файл (возможна недоступность file_id).")
    await cb.answer()

@router.callback_query(F.data.startswith("hist:back:"))
async def hist_back(cb: CallbackQuery, state: FSMContext):
    _, _, scope, page = cb.data.split(":")
    page = int(page)
    if scope == "my":
        await _render_my_reports(cb, page)
    else:
        await _render_all_reports(cb, state, page)
    await cb.answer()

# ---------- Каталог опросников ----------
@router.callback_query(F.data == "menu:catalog")
async def catalog_menu(cb: CallbackQuery):
    await _send_or_edit(cb, "Выберите режим для просмотра состава вопросов:", reply_markup=catalog_modes_kb())
    await cb.answer()

@router.callback_query(F.data.startswith("catalog:mode:"))
async def catalog_mode(cb: CallbackQuery):
    mode = cb.data.split(":")[2]
    qs = get_questions_by_mode(mode)
    total = len(qs)
    cats: dict[str, int] = {}
    for q in qs:
        cat = q.get("category", "Прочее")
        cats[cat] = cats.get(cat, 0) + 1

    lines = [f"Опросник: {MODE_HUMAN.get(mode, mode)}", f"Всего вопросов: {total}", "По категориям:"]
    for c, n in sorted(cats.items(), key=lambda x: x[0]):
        lines.append(f"• {c}: {n}")
    await _send_or_edit(cb, "\n".join(lines), reply_markup=catalog_mode_kb(mode))
    await cb.answer()

@router.callback_query(F.data.startswith("catalog:list:"))
async def catalog_list(cb: CallbackQuery):
    mode = cb.data.split(":")[2]
    qs = get_questions_by_mode(mode)
    lines = [f"Вопросы ({MODE_HUMAN.get(mode, mode)}):"]
    for i, q in enumerate(qs, 1):
        lines.append(f"{i}. {q['text']} ({q.get('category','')})")
    text = "\n".join(lines)
    if len(text) > 3500:
        await cb.message.answer(text)
        await cb.message.answer("Навигация:", reply_markup=catalog_list_back_kb(mode))
    else:
        await _send_or_edit(cb, text, reply_markup=catalog_list_back_kb(mode))
    await cb.answer()

# ---------- Менеджерский раздел (с проверкой прав) ----------
def _mgr_default_filters() -> dict:
    return {"modes": set(), "tech_uid": None, "date_from": None, "date_to": None,
            "plate_substr": None, "rid_substr": None, "order": "date_desc"}

def _mgr_filter_apply(items: list[dict], f: dict) -> list[dict]:
    def pass_item(it: dict) -> bool:
        if f.get("modes") and it.get("mode") not in f["modes"]:
            return False
        if f.get("tech_uid"):
            t = it.get("technician", {}) or {}
            if int(t.get("user_id") or 0) != int(f["tech_uid"]):
                return False
        ts = int(it.get("created_ts") or 0)
        if f.get("date_from"):
            try:
                from_ts = int(datetime.strptime(f["date_from"], "%Y-%m-%d").timestamp())
                if ts < from_ts:
                    return False
            except Exception:
                pass
        if f.get("date_to"):
            try:
                to_ts = int(datetime.strptime(f["date_to"], "%Y-%m-%d").timestamp()) + 86399
                if ts > to_ts:
                    return False
            except Exception:
                pass
        if f.get("plate_substr"):
            plate = (it.get("vehicle", {}) or {}).get("plate", "") or ""
            if f["plate_substr"].upper() not in plate.upper():
                return False
        if f.get("rid_substr"):
            rid = it.get("report_id","") or ""
            if f["rid_substr"].upper() not in rid.upper():
                return False
        return True

    arr = [x for x in items if pass_item(x)]
    order = f.get("order","date_desc")
    if order == "date_desc":
        arr.sort(key=lambda x: int(x.get("created_ts") or 0), reverse=True)
    elif order == "date_asc":
        arr.sort(key=lambda x: int(x.get("created_ts") or 0))
    elif order == "plate_asc":
        arr.sort(key=lambda x: ((x.get("vehicle",{}) or {}).get("plate","") or "").upper())
    return arr

async def _history_all_items_full(limit: int = 5000) -> list[dict]:
    r = await _get_history_redis()
    if r:
        try:
            total = await r.llen("history:all:reports")
            end = min(limit - 1, max(total - 1, 0))
            raw_ids = await r.lrange("history:all:reports", 0, end)
            ids = [i.decode() if isinstance(i, (bytes, bytearray)) else str(i) for i in raw_ids]
            items: list[dict] = []
            if ids:
                payloads = await r.mget([f"history:report:{i}" for i in ids])
                for p in payloads:
                    obj = _json_loads_bytes(p)
                    if obj:
                        items.append(obj)
            return items
        except Exception:
            pass
    # fallback
    ids = _MEM_ALL_LIST[:limit]
    return [(_MEM_REPORTS.get(i) or {}) for i in ids]

async def _mgr_tech_list(page: int = 1, page_size: int = 10):
    items = await _history_all_items_full(limit=1000)
    seen = {}
    for it in items:
        t = it.get("technician", {}) or {}
        uid = t.get("user_id")
        if not uid:
            continue
        key = int(uid)
        if key not in seen:
            seen[key] = {
                "user_id": key,
                "fio": t.get("fio", ""),
                "username": t.get("username", ""),
                "shift": t.get("shift", ""),
                "count": 1
            }
        else:
            seen[key]["count"] += 1
    arr = list(seen.values())
    arr.sort(key=lambda x: (-x["count"], x["fio"]))
    total = len(arr)
    start = max(page - 1, 0) * page_size
    end = start + page_size
    sl = arr[start:end]
    pages = (total + page_size - 1) // page_size if total else 1
    return sl, total, pages

async def _render_all_reports(cb: CallbackQuery, state: FSMContext, page: int):
    if not _is_manager(cb.from_user.id):
        await cb.answer("Нет прав.", show_alert=True)
        return
    data = await state.get_data()
    f = data.get("mgr_filters") or _mgr_default_filters()

    all_items = await _history_all_items_full(limit=5000)
    filtered = _mgr_filter_apply(all_items, f)

    page_size = HISTORY_PAGE_SIZE
    total = len(filtered)
    pages = max((total + page_size - 1) // page_size, 1)
    page = max(1, min(page, pages))
    start = (page - 1) * page_size
    items = filtered[start:start + page_size]

    lines = [f"📊 Все диагностики — страница {page}/{pages} (всего: {total})"]
    if not items:
        lines.append("По текущим фильтрам ничего не найдено.")
    else:
        for it in items:
            dt = it.get("created_at", "-")
            plate = (it.get("vehicle", {}) or {}).get("plate", "-")
            mode_h = it.get("mode_human", "-")
            c = it.get("counts", {}) or {}
            rid = it.get("report_id", "")
            lines.append(f"• {dt} | {plate} | {mode_h} | К замене: {c.get('replace_now',0)} / Контроль: {c.get('attention',0)} / Ок: {c.get('ok',0)} | ID: {rid}")

    await _send_or_edit(cb, "\n".join(lines), reply_markup=history_list_kb(items, "all", page, page > 1, page < pages))

@router.callback_query(F.data == "mgr:menu")
async def mgr_menu(cb: CallbackQuery):
    if not _is_manager(cb.from_user.id):
        await cb.answer("Нет прав.", show_alert=True)
        return
    await _send_or_edit(cb, "Менеджерский раздел — отчёты:", reply_markup=manager_menu_kb())
    await cb.answer()

@router.callback_query(F.data == "mgr:filters")
async def mgr_filters(cb: CallbackQuery, state: FSMContext):
    if not _is_manager(cb.from_user.id):
        await cb.answer("Нет прав.", show_alert=True)
        return
    data = await state.get_data()
    f = data.get("mgr_filters") or _mgr_default_filters()
    await state.update_data(mgr_filters=f)
    await _send_or_edit(cb, _filters_summary_text(f), reply_markup=manager_filters_kb(f))
    await cb.answer()

@router.callback_query(F.data == "mgr:filters:clear")
async def mgr_filters_clear(cb: CallbackQuery, state: FSMContext):
    if not _is_manager(cb.from_user.id):
        await cb.answer("Нет прав.", show_alert=True)
        return
    await state.update_data(mgr_filters=_mgr_default_filters())
    await _send_or_edit(cb, "Фильтры очищены.", reply_markup=manager_filters_kb(_mgr_default_filters()))
    await cb.answer()

@router.callback_query(F.data.startswith("mgr:filters:mode:"))
async def mgr_filters_mode(cb: CallbackQuery, state: FSMContext):
    if not _is_manager(cb.from_user.id):
        await cb.answer("Нет прав.", show_alert=True)
        return
    _, _, _, mode, action = cb.data.split(":")
    data = await state.get_data()
    f = data.get("mgr_filters") or _mgr_default_filters()
    modes = set(f.get("modes") or set())
    if action == "toggle":
        if mode in modes:
            modes.remove(mode)
        else:
            modes.add(mode)
    f["modes"] = modes
    await state.update_data(mgr_filters=f)
    await _send_or_edit(cb, _filters_summary_text(f), reply_markup=manager_filters_kb(f))
    await cb.answer()

@router.callback_query(F.data == "mgr:filters:tech:select")
async def mgr_filters_tech_select(cb: CallbackQuery):
    if not _is_manager(cb.from_user.id):
        await cb.answer("Нет прав.", show_alert=True)
        return
    page = 1
    items, total, pages = await _mgr_tech_list(page)
    text = f"Выберите механика ({page}/{max(pages,1)}):"
    await _send_or_edit(cb, text, reply_markup=manager_techs_kb(items, page, page > 1, page < pages))
    await cb.answer()

@router.callback_query(F.data.startswith("mgr:filters:tech:page:"))
async def mgr_filters_tech_page(cb: CallbackQuery):
    if not _is_manager(cb.from_user.id):
        await cb.answer("Нет прав.", show_alert=True)
        return
    page = int(cb.data.split(":")[-1])
    items, total, pages = await _mgr_tech_list(page)
    text = f"Выберите механика ({page}/{max(pages,1)}):"
    await _send_or_edit(cb, text, reply_markup=manager_techs_kb(items, page, page > 1, page < pages))
    await cb.answer()

@router.callback_query(F.data.startswith("mgr:filters:tech:set:"))
async def mgr_filters_tech_set(cb: CallbackQuery, state: FSMContext):
    if not _is_manager(cb.from_user.id):
        await cb.answer("Нет прав.", show_alert=True)
        return
    parts = cb.data.split(":")
    uid = int(parts[4])
    data = await state.get_data()
    f = data.get("mgr_filters") or _mgr_default_filters()
    f["tech_uid"] = uid
    await state.update_data(mgr_filters=f)
    await _send_or_edit(cb, _filters_summary_text(f), reply_markup=manager_filters_kb(f))
    await cb.answer("Выбран механик.")

@router.callback_query(F.data == "mgr:filters:tech:clear")
async def mgr_filters_tech_clear(cb: CallbackQuery, state: FSMContext):
    if not _is_manager(cb.from_user.id):
        await cb.answer("Нет прав.", show_alert=True)
        return
    data = await state.get_data()
    f = data.get("mgr_filters") or _mgr_default_filters()
    f["tech_uid"] = None
    await state.update_data(mgr_filters=f)
    await _send_or_edit(cb, _filters_summary_text(f), reply_markup=manager_filters_kb(f))
    await cb.answer("Механик сброшен.")

@router.callback_query(F.data == "mgr:filters:date_from")
async def mgr_filters_wait_from(cb: CallbackQuery, state: FSMContext):
    if not _is_manager(cb.from_user.id):
        await cb.answer("Нет прав.", show_alert=True)
        return
    await cb.message.answer("Введите дату С (YYYY-MM-DD):")
    await state.set_state(Manager.waiting_date_from)
    await cb.answer()

@router.message(Manager.waiting_date_from)
async def mgr_set_date_from(message: Message, state: FSMContext):
    s = (message.text or "").strip()
    try:
        datetime.strptime(s, "%Y-%m-%d")
    except Exception:
        await message.answer("Неверный формат. Пример: 2025-01-31")
        return
    data = await state.get_data()
    f = data.get("mgr_filters") or _mgr_default_filters()
    f["date_from"] = s
    await state.update_data(mgr_filters=f)
    await state.set_state()
    await message.answer("Дата С установлена.", reply_markup=manager_filters_kb(f))

@router.callback_query(F.data == "mgr:filters:date_to")
async def mgr_filters_wait_to(cb: CallbackQuery, state: FSMContext):
    if not _is_manager(cb.from_user.id):
        await cb.answer("Нет прав.", show_alert=True)
        return
    await cb.message.answer("Введите дату ПО (YYYY-MM-DD):")
    await state.set_state(Manager.waiting_date_to)
    await cb.answer()

@router.message(Manager.waiting_date_to)
async def mgr_set_date_to(message: Message, state: FSMContext):
    s = (message.text or "").strip()
    try:
        datetime.strptime(s, "%Y-%m-%d")
    except Exception:
        await message.answer("Неверный формат. Пример: 2025-01-31")
        return
    data = await state.get_data()
    f = data.get("mgr_filters") or _mgr_default_filters()
    f["date_to"] = s
    await state.update_data(mgr_filters=f)
    await state.set_state()
    await message.answer("Дата ПО установлена.", reply_markup=manager_filters_kb(f))

@router.callback_query(F.data == "mgr:filters:plate")
async def mgr_wait_plate(cb: CallbackQuery, state: FSMContext):
    if not _is_manager(cb.from_user.id):
        await cb.answer("Нет прав.", show_alert=True)
        return
    await cb.message.answer("Введите часть госномера (без пробелов):")
    await state.set_state(Manager.waiting_plate_substr)
    await cb.answer()

@router.message(Manager.waiting_plate_substr)
async def mgr_set_plate(message: Message, state: FSMContext):
    s = (message.text or "").strip()
    data = await state.get_data()
    f = data.get("mgr_filters") or _mgr_default_filters()
    f["plate_substr"] = s or None
    await state.update_data(mgr_filters=f)
    await state.set_state()
    await message.answer("Фильтр по номеру обновлён.", reply_markup=manager_filters_kb(f))

@router.callback_query(F.data == "mgr:filters:rid")
@router.callback_query(F.data == "mgr:search:rid")
async def mgr_wait_rid(cb: CallbackQuery, state: FSMContext):
    if not _is_manager(cb.from_user.id):
        await cb.answer("Нет прав.", show_alert=True)
        return
    await cb.message.answer("Введите часть/полный ID отчёта (например, DIAG-2025-):")
    await state.set_state(Manager.waiting_report_id)
    await cb.answer()

@router.message(Manager.waiting_report_id)
async def mgr_set_rid(message: Message, state: FSMContext):
    s = (message.text or "").strip()
    data = await state.get_data()
    f = data.get("mgr_filters") or _mgr_default_filters()
    f["rid_substr"] = s or None
    await state.update_data(mgr_filters=f)
    await state.set_state()
    await message.answer("Фильтр по ID обновлён.", reply_markup=manager_filters_kb(f))

@router.callback_query(F.data.startswith("mgr:filters:order:"))
async def mgr_set_order(cb: CallbackQuery, state: FSMContext):
    if not _is_manager(cb.from_user.id):
        await cb.answer("Нет прав.", show_alert=True)
        return
    order = cb.data.split(":")[-1]
    data = await state.get_data()
    f = data.get("mgr_filters") or _mgr_default_filters()
    f["order"] = order
    await state.update_data(mgr_filters=f)
    await _send_or_edit(cb, _filters_summary_text(f), reply_markup=manager_filters_kb(f))
    await cb.answer("Сортировка изменена.")

@router.callback_query(F.data.startswith("mgr:list:page:"))
async def mgr_list(cb: CallbackQuery, state: FSMContext):
    if not _is_manager(cb.from_user.id):
        await cb.answer("Нет прав.", show_alert=True)
        return
    page = int(cb.data.split(":")[-1])
    await _render_all_reports(cb, state, page)
    await cb.answer()