from aiogram import Router, types
from aiogram.filters import CommandStart, CommandObject
from keyboards.reply import get_webapp_keyboard
import database as db

router = Router()

@router.message(CommandStart())
async def cmd_start(message: types.Message, command: CommandObject):
    user_id = message.from_user.id
    username = message.from_user.username
    
    # Извлекаем ID реферала, если он есть
    args = command.args
    referred_by = int(args) if args and args.isdigit() else None
    
    # Добавляем в базу данных
    db.add_user(user_id, username, referred_by)
    
    await message.answer(
        f"🔥 Добро пожаловать в NFT Scratch & Wheel Bot!\n\n"
        f"Крути Колесо Удачи и стирай Скретч-карты, выбивай редкие Telegram-подарки и NFT Stars! 🎁\n\n"
        f"👇 Нажимай кнопку ниже, чтобы запустить игру:",
        reply_markup=get_webapp_keyboard()
    )