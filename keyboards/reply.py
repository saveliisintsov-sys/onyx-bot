from aiogram import types
from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

def get_webapp_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    # Сюда мы потом вставим реальную ссылку на твой WebApp-сайт
    builder.row(
        types.InlineKeyboardButton(
            text="🎮 ИГРАТЬ (Колесо & Стирашка)", 
            web_app=types.WebAppInfo(url="https://soft-places-learn.loca.lt")
        )
    )
    return builder.as_markup()