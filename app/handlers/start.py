# app/handlers/start.py
from aiogram import Router
from aiogram.types import Message, CallbackQuery
from aiogram.filters import CommandStart, Command, StateFilter
from aiogram.fsm.context import FSMContext

from app.keyboards import main_menu_kb, manager_menu_kb, pre_comment_kb
from app.states import Auth, Diagnostic
from app.config import ALLOWED_USER_IDS, MANAGER_USER_IDS

router = Router()

def _is_allowed(user_id: int) -> bool:
    return not ALLOWED_USER_IDS or (user_id in ALLOWED_USER_IDS)

def _is_manager(user_id: int) -> bool:
    return bool(MANAGER_USER_IDS) and (user_id in MANAGER_USER_IDS)

@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext):
    user_id = message.from_user.id
    if not _is_allowed(user_id):
        await message.answer(
            "Доступ к боту ограничен.\n"
            f"Ваш user_id: <code>{user_id}</code>\n"
            "Передайте его администратору для внесения в список."
        )
        return

    data = await state.get_data()
    has_draft = bool(
        data.get("paused_draft")
        or data.get("questions")
        or data.get("current_response")
        or data.get("awaiting_note_for_last")
    )

    if _is_manager(user_id):
        await message.answer("Менеджерский раздел. Управление отчётами:", reply_markup=manager_menu_kb())
    else:
        await message.answer("Привет! Выберите режим:", reply_markup=main_menu_kb(has_draft=has_draft, is_manager=False))

# --- Сбор профиля при старте диагностики ---
@router.message(StateFilter(Auth.collecting_name))
async def auth_collect_name(message: Message, state: FSMContext):
    fio = (message.text or "").strip()
    if not fio:
        await message.answer("Введите ФИО текстом.")
        return
    data = await state.get_data()
    profile = data.get("user_profile", {})
    profile["fio"] = fio
    await state.update_data(user_profile=profile)
    await state.set_state(Auth.collecting_shift)
    await message.answer("Укажите вашу смену (например: 1-я / 2-я / дневная):")

@router.message(StateFilter(Auth.collecting_shift))
async def auth_collect_shift(message: Message, state: FSMContext):
    shift = (message.text or "").strip()
    if not shift:
        await message.answer("Введите смену текстом (например: 1-я / 2-я / дневная).")
        return
    data = await state.get_data()
    profile = data.get("user_profile", {})
    profile["shift"] = shift
    await state.update_data(user_profile=profile)
    await state.set_state(Auth.collecting_pre_comment)
    await message.answer(
        "Добавить комментарий перед началом работы? "
        "Отправьте текст одним сообщением или нажмите «Пропустить».",
        reply_markup=pre_comment_kb()
    )

@router.callback_query(StateFilter(Auth.collecting_pre_comment))
async def pre_comment_skip(cb: CallbackQuery, state: FSMContext):
    if cb.data != "pre:skip":
        await cb.answer()
        return
    data = await state.get_data()
    pending_mode = data.get("pending_mode")
    await state.update_data(prework_comment=None)  # пустой комментарий
    if pending_mode:
        # Переход к сбору номера
        await state.update_data(mode=pending_mode, pending_mode=None)
        await state.set_state(Diagnostic.collecting_plate)
        await cb.message.answer("Введите госномер или VIN автомобиля:")
    else:
        # Вернёмся в меню (механик)
        await state.set_state()
        await cb.message.answer("Готово. Вернитесь в меню командой /start.")
    await cb.answer("Пропущено.")

@router.message(StateFilter(Auth.collecting_pre_comment))
async def pre_comment_receive(message: Message, state: FSMContext):
    text = (message.text or "").strip()
    data = await state.get_data()
    pending_mode = data.get("pending_mode")
    await state.update_data(prework_comment=text or None)
    if pending_mode:
        await state.update_data(mode=pending_mode, pending_mode=None)
        await state.set_state(Diagnostic.collecting_plate)
        await message.answer("Комментарий сохранён. Введите госномер или VIN автомобиля:")
    else:
        await state.set_state()
        await message.answer("Комментарий сохранён. Вернитесь в меню командой /start.")

@router.message(Command("help"))
async def cmd_help(message: Message):
    await message.answer(
        "Команды:\n"
        "/start — меню\n"
        "/format pdf|xlsx|csv — выбрать формат отчёта\n"
        "/cancel — отмена текущей диагностики\n"
        "/resume — продолжить черновик\n"
        "/chatid — узнать user_id и chat_id"
    )

@router.message(Command("resume"))
async def cmd_resume(message: Message):
    await message.answer("Нажмите кнопку «▶️ Продолжить черновик» в меню (если она есть).")

@router.message(Command("chatid"))
async def cmd_chatid(message: Message):
    await message.answer(
        f"user_id: <code>{message.from_user.id}</code>\n"
        f"chat_id: <code>{message.chat.id}</code>"
    )

@router.message(Command("format"))
async def cmd_format(message: Message, state: FSMContext):
    parts = (message.text or "").strip().split()
    if len(parts) < 2:
        await message.answer("Использование: /format pdf|xlsx|csv")
        return
    fmt = parts[1].lower()
    if fmt not in {"pdf", "xlsx", "csv"}:
        await message.answer("Недопустимый формат. Доступно: pdf, xlsx, csv")
        return
    data = await state.get_data()
    profile = data.get("user_profile", {})
    profile["report_format"] = fmt
    await state.update_data(user_profile=profile)
    await message.answer(f"Формат отчёта установлен: {fmt.upper()}")