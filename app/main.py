import asyncio
import logging
import os

from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.fsm.storage.redis import RedisStorage, DefaultKeyBuilder
from redis.asyncio import Redis

from app.config import BOT_TOKEN
from app.handlers.start import router as start_router
from app.handlers.diagnostic import router as diagnostic_router

logging.basicConfig(level=logging.INFO)

async def main():
    bot = Bot(BOT_TOKEN, parse_mode="HTML")

    # Пытаемся подключить Redis. Если не получилось — работаем на MemoryStorage.
    redis = None
    storage = None
    dsn = os.getenv("REDIS_DSN", "").strip()

    if dsn:
        try:
            redis = Redis.from_url(dsn)
            await redis.ping()
            storage = RedisStorage(redis=redis, key_builder=DefaultKeyBuilder(with_bot_id=True))
            logging.info("FSM storage: RedisStorage (%s)", dsn)
        except Exception as e:
            logging.warning("Redis недоступен (%s). Переключаемся на MemoryStorage.", e)
            if redis:
                try:
                    await redis.close()
                except Exception:
                    pass
            storage = MemoryStorage()
    else:
        logging.info("REDIS_DSN не задан. Используем MemoryStorage.")
        storage = MemoryStorage()

    dp = Dispatcher(storage=storage)
    dp.include_router(start_router)
    dp.include_router(diagnostic_router)

    try:
        await dp.start_polling(bot)
    finally:
        if redis:
            try:
                await redis.close()
            except Exception:
                pass

if __name__ == "__main__":
    asyncio.run(main())