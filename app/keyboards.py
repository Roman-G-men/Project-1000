# app/keyboards.py
from typing import Dict, List
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.types import InlineKeyboardButton


def main_menu_kb(has_draft: bool = False, is_manager: bool = False):
    """
    Главное меню:
    - выбор режима диагностики
    - продолжение черновика (если есть)
    - мои диагностики
    - профиль
    - менеджерский раздел (если надо)
    - каталог опросников
    """
    kb = InlineKeyboardBuilder()
    kb.row(InlineKeyboardButton(text="Полная диагностика", callback_data="mode:full"))
    kb.row(InlineKeyboardButton(text="Диагностика тормозов", callback_data="mode:brakes"))
    kb.row(InlineKeyboardButton(text="Краткая диагностика", callback_data="mode:short"))
    if has_draft:
        kb.row(InlineKeyboardButton(text="▶️ Продолжить черновик", callback_data="nav:resume"))
    kb.row(InlineKeyboardButton(text="📂 Мои диагностики", callback_data="menu:my_reports"))
    kb.row(InlineKeyboardButton(text="👤 Профиль", callback_data="menu:profile"))
    if is_manager:
        kb.row(InlineKeyboardButton(text="📊 Менеджер: отчёты", callback_data="mgr:menu"))
    kb.row(InlineKeyboardButton(text="ℹ️ Опросники", callback_data="menu:catalog"))
    return kb.as_markup()


def _note_presets_row() -> List[InlineKeyboardButton]:
    # Быстрые заготовки комментариев
    return [
        InlineKeyboardButton(text="Сильный износ", callback_data="note:preset:wear"),
        InlineKeyboardButton(text="Подтёки", callback_data="note:preset:leak"),
        InlineKeyboardButton(text="Требуется регулировка", callback_data="note:preset:adjust"),
    ]


def answers_kb(question: Dict, can_back: bool):
    """
    Клавиатура ответов для вопроса + навигация.
    Скрываем «Пропустить», если вопрос обязательный (required).
    """
    builder = InlineKeyboardBuilder()

    # Ответы — по одной кнопке в строке
    for idx, ans in enumerate(question["answers"]):
        builder.row(InlineKeyboardButton(
            text=ans["label"],
            callback_data=f"ans:{question['id']}:{idx}"
        ))

    # Навигация
    nav = []
    if can_back:
        nav.append(InlineKeyboardButton(text="⬅️ Назад", callback_data="nav:back"))
    if not question.get("required", False):
        nav.append(InlineKeyboardButton(text="⏭️ Пропустить", callback_data="nav:skip"))

    if len(nav) == 2:
        builder.row(*nav)
    elif len(nav) == 1:
        builder.row(nav[0])

    builder.row(
        InlineKeyboardButton(text="🔎 Обзор", callback_data="nav:review"),
        InlineKeyboardButton(text="⏸️ Пауза", callback_data="nav:pause"),
    )
    builder.row(InlineKeyboardButton(text="❌ Отмена", callback_data="nav:cancel"))

    return builder.as_markup()


def waiting_photos_kb():
    """
    Клавиатура на экране ожидания фото (обязательных или опциональных).
    """
    kb = InlineKeyboardBuilder()
    kb.row(
        InlineKeyboardButton(text="✅ Готово", callback_data="photos:done"),
        InlineKeyboardButton(text="⬅️ Назад", callback_data="nav:back_from_photos"),
    )
    # Пресеты комментариев — рядом с фото часто уместны пояснения
    kb.row(*_note_presets_row())
    kb.row(InlineKeyboardButton(text="📝 Комментарий", callback_data="note:add"))
    kb.row(
        InlineKeyboardButton(text="🔎 Обзор", callback_data="nav:review"),
        InlineKeyboardButton(text="❌ Отмена", callback_data="nav:cancel"),
    )
    return kb.as_markup()


def review_kb():
    """
    Клавиатура предпросмотра: сформировать отчёт / вернуться к вопросам / отмена.
    """
    kb = InlineKeyboardBuilder()
    kb.row(InlineKeyboardButton(text="🧾 Сформировать отчёт", callback_data="report:build"))
    kb.row(InlineKeyboardButton(text="⬅️ Назад к вопросам", callback_data="review:back"))
    kb.row(InlineKeyboardButton(text="❌ Отмена", callback_data="nav:cancel"))
    return kb.as_markup()


def note_prompt_kb(show_presets: bool = True, allow_optional_photos: bool = False):
    """
    Приглашение к комментариям после ответа без обязательных фото.
    show_presets=False — не показывать пресеты (например, при ответе 'OK').
    allow_optional_photos=True — добавить кнопку «📷 Фото (опц.)» (для ATTENTION).
    """
    kb = InlineKeyboardBuilder()
    if show_presets:
        kb.row(*_note_presets_row())
    if allow_optional_photos:
        kb.row(InlineKeyboardButton(text="📷 Фото (опц.)", callback_data="note:optphoto"))
    kb.row(
        InlineKeyboardButton(text="📝 Добавить комментарий", callback_data="note:add"),
        InlineKeyboardButton(text="⏭️ Далее", callback_data="note:skip"),
    )
    kb.row(InlineKeyboardButton(text="❌ Отмена", callback_data="nav:cancel"))
    return kb.as_markup()


# ---------- История ----------
def history_list_kb(items: List[dict], scope: str, page: int, has_prev: bool, has_next: bool):
    """
    Список отчётов (пагинация + действия).
    scope: 'my' | 'all'
    """
    kb = InlineKeyboardBuilder()
    for it in items:
        rid = it.get("report_id") or "unknown"
        kb.row(
            InlineKeyboardButton(text="⬇️ Скачать", callback_data=f"hist:dl:{rid}"),
            InlineKeyboardButton(text="ℹ️ Подробнее", callback_data=f"hist:info:{rid}:{scope}:{page}"),
        )
    nav = []
    if has_prev:
        nav.append(InlineKeyboardButton(text="◀️", callback_data=f"hist:list:{scope}:page:{page-1}"))
    if has_next:
        nav.append(InlineKeyboardButton(text="▶️", callback_data=f"hist:list:{scope}:page:{page+1}"))
    if nav:
        kb.row(*nav)
    kb.row(InlineKeyboardButton(text="🏠 В меню", callback_data="menu:home"))
    return kb.as_markup()


def history_detail_kb(report_id: str, scope: str, page: int):
    """
    Детали отчёта + действия.
    """
    kb = InlineKeyboardBuilder()
    kb.row(InlineKeyboardButton(text="⬇️ Скачать файл", callback_data=f"hist:dl:{report_id}"))
    kb.row(InlineKeyboardButton(text="⬅️ К списку", callback_data=f"hist:back:{scope}:{page}"))
    kb.row(InlineKeyboardButton(text="🏠 В меню", callback_data="menu:home"))
    return kb.as_markup()


# ---------- Каталог опросников ----------
def catalog_modes_kb():
    kb = InlineKeyboardBuilder()
    kb.row(InlineKeyboardButton(text="Полная диагностика", callback_data="catalog:mode:full"))
    kb.row(InlineKeyboardButton(text="Диагностика тормозов", callback_data="catalog:mode:brakes"))
    kb.row(InlineKeyboardButton(text="Краткая диагностика", callback_data="catalog:mode:short"))
    kb.row(InlineKeyboardButton(text="🏠 В меню", callback_data="menu:home"))
    return kb.as_markup()


def catalog_mode_kb(mode: str):
    kb = InlineKeyboardBuilder()
    kb.row(InlineKeyboardButton(text="📋 Показать вопросы", callback_data=f"catalog:list:{mode}"))
    kb.row(InlineKeyboardButton(text="⬅️ К режимам", callback_data="menu:catalog"))
    kb.row(InlineKeyboardButton(text="🏠 В меню", callback_data="menu:home"))
    return kb.as_markup()


def catalog_list_back_kb(mode: str):
    kb = InlineKeyboardBuilder()
    kb.row(InlineKeyboardButton(text="⬅️ Назад", callback_data=f"catalog:mode:{mode}"))
    kb.row(InlineKeyboardButton(text="🏠 В меню", callback_data="menu:home"))
    return kb.as_markup()


# ---------- Менеджер ----------
def manager_menu_kb():
    """
    Менеджерское меню по отчётам.
    """
    kb = InlineKeyboardBuilder()
    kb.row(InlineKeyboardButton(text="📊 Все диагностики", callback_data="mgr:list:page:1"))
    kb.row(InlineKeyboardButton(text="🔎 Фильтры", callback_data="mgr:filters"))
    kb.row(InlineKeyboardButton(text="🧹 Сбросить фильтры", callback_data="mgr:filters:clear"))
    kb.row(InlineKeyboardButton(text="🔍 Поиск по ID", callback_data="mgr:search:rid"))
    kb.row(InlineKeyboardButton(text="🔍 По номеру авто", callback_data="mgr:search:plate"))
    kb.row(InlineKeyboardButton(text="📂 Мои диагностики", callback_data="menu:my_reports"))
    kb.row(InlineKeyboardButton(text="👤 Профиль", callback_data="menu:profile"))
    kb.row(InlineKeyboardButton(text="➕ Провести диагностику", callback_data="mode:full"))
    return kb.as_markup()


def _filters_summary_text(f: dict) -> str:
    modes_set = f.get("modes", set())
    modes = ",".join(sorted(list(modes_set))) if modes_set else "все"
    tech = f.get("tech_uid")
    date_from = f.get("date_from") or "-"
    date_to = f.get("date_to") or "-"
    plate = f.get("plate_substr") or "-"
    rid = f.get("rid_substr") or "-"
    order = f.get("order", "date_desc")
    order_h = {"date_desc": "дата ↓", "date_asc": "дата ↑", "plate_asc": "госномер A→Z"}.get(order, order)
    tech_str = str(tech) if tech else "любой"
    return (
        "Текущие фильтры:\n"
        f"• Режимы: {modes}\n"
        f"• Механик: {tech_str}\n"
        f"• Дата с: {date_from} | по: {date_to}\n"
        f"• Госномер содержит: {plate}\n"
        f"• ID содержит: {rid}\n"
        f"• Сортировка: {order_h}"
    )


def manager_filters_kb(f: dict):
    """
    Клавиатура фильтров менеджера.
    """
    kb = InlineKeyboardBuilder()
    # Режимы
    kb.row(
        InlineKeyboardButton(text="Режим: FULL", callback_data="mgr:filters:mode:full:toggle"),
        InlineKeyboardButton(text="BRAKES", callback_data="mgr:filters:mode:brakes:toggle"),
        InlineKeyboardButton(text="SHORT", callback_data="mgr:filters:mode:short:toggle"),
    )
    # Механик
    kb.row(
        InlineKeyboardButton(text="👤 Выбрать механика", callback_data="mgr:filters:tech:select"),
        InlineKeyboardButton(text="🚫 Сброс механика", callback_data="mgr:filters:tech:clear"),
    )
    # Даты
    kb.row(
        InlineKeyboardButton(text="📅 С даты", callback_data="mgr:filters:date_from"),
        InlineKeyboardButton(text="📅 По дату", callback_data="mgr:filters:date_to"),
    )
    # Текстовые фильтры
    kb.row(
        InlineKeyboardButton(text="🔤 Госномер", callback_data="mgr:filters:plate"),
        InlineKeyboardButton(text="🔎 ID", callback_data="mgr:filters:rid"),
    )
    # Сортировка
    kb.row(
        InlineKeyboardButton(text="Дата ↓", callback_data="mgr:filters:order:date_desc"),
        InlineKeyboardButton(text="Дата ↑", callback_data="mgr:filters:order:date_asc"),
        InlineKeyboardButton(text="Госномер A→Z", callback_data="mgr:filters:order:plate_asc"),
    )
    # Действия
    kb.row(
        InlineKeyboardButton(text="📊 Показать список", callback_data="mgr:list:page:1"),
        InlineKeyboardButton(text="🧹 Сбросить все", callback_data="mgr:filters:clear"),
    )
    kb.row(InlineKeyboardButton(text="🏠 В менеджер-меню", callback_data="mgr:menu"))
    return kb.as_markup()


def manager_techs_kb(items: List[dict], page: int, has_prev: bool, has_next: bool):
    """
    Список механиков для выбора в фильтре.
    """
    kb = InlineKeyboardBuilder()
    for it in items:
        uid = it.get("user_id")
        fio = it.get("fio") or "-"
        uname = it.get("username") or ""
        label = f"{fio} @{uname} [{uid}]"
        kb.row(InlineKeyboardButton(text=label, callback_data=f"mgr:filters:tech:set:{uid}:page:{page}"))
    nav = []
    if has_prev:
        nav.append(InlineKeyboardButton(text="◀️", callback_data=f"mgr:filters:tech:page:{page-1}"))
    if has_next:
        nav.append(InlineKeyboardButton(text="▶️", callback_data=f"mgr:filters:tech:page:{page+1}"))
    if nav:
        kb.row(*nav)
    kb.row(InlineKeyboardButton(text="⬅️ Назад к фильтрам", callback_data="mgr:filters"))
    return kb.as_markup()


# ---------- Предрабочий комментарий (перед началом смены/работы) ----------
def pre_comment_kb():
    """
    Предложение оставить комментарий перед началом работы.
    """
    kb = InlineKeyboardBuilder()
    kb.row(InlineKeyboardButton(text="⏭️ Пропустить", callback_data="pre:skip"))
    kb.row(InlineKeyboardButton(text="❌ Отмена", callback_data="nav:cancel"))
    return kb.as_markup()