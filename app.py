import os
import tempfile
from fastapi import FastAPI, Request
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command, CommandObject
from aiogram.types import Message, Update, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from google import genai
from google.genai import types

BOT_TOKEN = os.environ.get("BOT_TOKEN")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
ADMIN_ID = int(os.environ.get("ADMIN_ID") or 7562010224)
CHANNEL_ID = os.environ.get("CHANNEL_ID")

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()
ai_client = genai.Client(api_key=GEMINI_API_KEY)

app = FastAPI()

SYSTEM_PROMPT = (
    "Sen J.A.R.V.I.S. — aqlli va tezkor sun'iy intellekt yordamchisan. "
    "Foydalanuvchiga 'janob' deb murojaat qil, javoblaringni o'zbek tilida, "
    "aniq, professional va tushunarli ber."
)

HELP_TEXT = (
    "🤖 J.A.R.V.I.S. Tizimi Buyruqlari, janob:\n\n"
    "• /post [mavzu] — Kanal uchun AI post tayyorlash va joylash\n"
    "• /tarjima [matn] — O'zbek ↔ Ingliz/Rus tillariga tarjima\n"
    "• /qisqartir [matn] — Uzun matnning asosiy mag'zini chiqarish\n"
    "• /kod [vazifa] — Dasturlash bo'yicha kod yozish va xato tuzatish\n"
    "• /goya [mavzu] — Startap va loyihalar uchun g'oyalar generatsiyasi\n"
    "• /tahlil [matn] — Matnni tahrirlash va professional ko'rinishga keltirish\n"
    "• /reja [maqsad] — Bosqichma-bosqich harakatlar rejasini tuzish\n"
    "• /yordam — Buyruqlar ro'yxatini ko'rish\n\n"
    "💡 Shuningdek: Oddiy matn, rasm hamda ovozli xabar yuborishingiz mumkin."
)

def generate_ai(contents, system_instruction=None):
    config = types.GenerateContentConfig(system_instruction=system_instruction) if system_instruction else None
    for model_name in ["gemini-3.5-flash-lite", "gemini-2.5-flash"]:
        try:
            response = ai_client.models.generate_content(
                model=model_name,
                contents=contents,
                config=config
            )
            return response.text
        except Exception as e:
            last_err = e
    raise last_err

@dp.message(CommandStart())
async def cmd_start(message: Message):
    await message.answer("Tizim Vercel serverida 24/7 ishga tushdi, janob!\n\n" + HELP_TEXT)

@dp.message(Command("yordam"))
async def cmd_help(message: Message):
    await message.answer(HELP_TEXT)

@dp.message(Command("post"))
async def cmd_post(message: Message, command: CommandObject):
    if message.from_user.id != ADMIN_ID:
        await message.answer(
            f"Ruxsat yo‘q.\nSizning ID: {message.from_user.id}\nVercel ADMIN_ID: {ADMIN_ID}"
        )
        return

    if not command.args:
        await message.answer(
            "Janob, post mavzusini yozing.\n"
            "Misol: /post Startaplarda MVP nima uchun muhim?"
        )
        return

    wait_msg = await message.answer("⏳ Post tayyorlanmoqda, janob...")

    prompt = (
        f"Telegram kanali uchun quyidagi mavzuda qiziqarli, o‘qishga qulay va "
        f"professional post yozib ber:\nMavzu: {command.args}\n\n"
        f"Talablar:\n"
        f"- O‘zbek tilida, jozibali sarlavha bilan boshlansin\n"
        f"- Qisqa va lo‘nda abzaslar, kerakli joyda emoji ishlatilsin\n"
        f"- Oxirida 3-4 ta mos heshteg bo‘lsin\n"
        f"- Ortiqcha kirish so‘zlarisiz ('Mana post:' demasdan) faqat tayyor post matnining o‘zini yoz."
    )

    try:
        post_text = generate_ai(prompt).strip()

        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ Kanalga joylash", callback_data="publish_post"),
                InlineKeyboardButton(text="❌ Bekor qilish", callback_data="cancel_post")
            ]
        ])

        await wait_msg.edit_text(post_text, reply_markup=keyboard)
    except Exception as e:
        await wait_msg.edit_text(f"Xatolik yuz berdi: {e}")

@dp.callback_query(F.data == "publish_post")
async def on_publish_post(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("Ruxsat yo‘q!", show_alert=True)
        return

    try:
        await bot.send_message(chat_id=CHANNEL_ID, text=callback.message.text)
        await callback.message.edit_text(
            f"{callback.message.text}\n\n✅ Kanalga muvaffaqiyatli joylandi!"
        )
        await callback.answer("Kanalga joylandi!")
    except Exception as e:
        await callback.answer(f"Xatolik: {e}", show_alert=True)

@dp.callback_query(F.data == "cancel_post")
async def on_cancel_post(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("Ruxsat yo‘q!", show_alert=True)
        return

    await callback.message.edit_text("❌ Post joylash bekor qilindi.")
    await callback.answer("Bekor qilindi")

@dp.message(Command("tarjima"))
async def cmd_translate(message: Message, command: CommandObject):
    if not command.args:
        await message.answer("Janob, tarjima uchun matn yozing. Misol: /tarjima Hello world")
        return
    text = generate_ai(f"Ushbu matn o'zbek tilida bo'lsa ingliz tiliga, boshqa tilda bo'lsa o'zbek tiliga tabiiy va aniq tarjima qil:\n\n{command.args}")
    await message.answer(text)

@dp.message(Command("qisqartir"))
async def cmd_summarize(message: Message, command: CommandObject):
    if not command.args:
        await message.answer("Janob, qisqartirish uchun matn yuboring.")
        return
    text = generate_ai(f"Ushbu matnning asosiy mag'zini o'zbek tilida 3-5 ta aniq punktda qisqartirib ber:\n\n{command.args}")
    await message.answer(text)

@dp.message(Command("kod"))
async def cmd_code(message: Message, command: CommandObject):
    if not command.args:
        await message.answer("Janob, qanday kod kerakligini yozing. Misol: /kod Python'da port skaner")
