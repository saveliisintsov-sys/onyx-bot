# -*- coding: utf-8 -*-
import asyncio
import logging
import uvicorn
from aiogram import Bot, Dispatcher
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from handlers.common import router as common_router

app = FastAPI(title="Onyx Mini App Backend")

BOT_TOKEN = "8641214239:AAGybmGPN3i7lHY6uJwx8_MUNhKvZ-_9MDM"
bot = Bot(token=BOT_TOKEN)

dp = Dispatcher()

# Раздаём фронтенд из папки webapp
app.mount("/", StaticFiles(directory="webapp", html=True), name="static")


@app.on_event("startup")
async def on_startup():
    logging.basicConfig(level=logging.INFO)
    print("🤖 Бот запущен в фоновом режиме!")
    asyncio.create_task(dp.start_polling(bot))


if __name__ == "__main__":
    pass