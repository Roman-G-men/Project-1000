from aiogram import Bot
from aiogram.types import BufferedInputFile

async def notify_management_robust(
    bot: Bot,
    manager_chat_id: int,
    summary_text: str,
    src_chat_id: int | None = None,
    src_message_id: int | None = None,
    file_id: str | None = None,
    file_bytes: bytes | None = None,
    filename: str | None = None,
) -> bool:
    """
    Последовательно пытаемся доставить отчёт в управленческий чат:
    1) Сводка (send_message)
    2) Копия исходного сообщения (copy_message)
    3) Документ по file_id (send_document)
    4) Документ из bytes (send_document + BufferedInputFile)
    Возвращаем True, если удалось доставить документ или хотя бы сводку.
    """
    if not manager_chat_id:
        return False

    delivered_anything = False

    try:
        await bot.send_message(manager_chat_id, summary_text)
        delivered_anything = True
    except Exception:
        pass

    if src_chat_id and src_message_id:
        try:
            await bot.copy_message(
                chat_id=manager_chat_id,
                from_chat_id=src_chat_id,
                message_id=src_message_id
            )
            return True
        except Exception:
            pass

    if file_id:
        try:
            await bot.send_document(manager_chat_id, file_id)
            return True
        except Exception:
            pass

    if file_bytes and filename:
        try:
            await bot.send_document(
                manager_chat_id,
                BufferedInputFile(file_bytes, filename=filename)
            )
            return True
        except Exception:
            pass

    return delivered_anything