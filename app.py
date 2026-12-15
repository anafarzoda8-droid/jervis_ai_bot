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
ADMIN_ID = int(os.environ.get("ADMIN_ID", "0"))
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
    "🤖 *J.A.R.V.I.S. Tizimi Buyruqlari, janob:*\n\n"
    "• `/post [mavzu]` — Kanal uchun AI post tayyorlash va joylash\n"
    "• `/tarjima [matn]` — O'zbek ↔ Ingliz/Rus tillariga tarjima\n"
    "• `/qisqartir [matn]` — Uzun matnning asosiy mag'zini chiqarish\n"
    "• `/kod [vazifa]` — Dasturlash bo'yicha kod yozish va xato tuzatish\n"
    "• `/goya [mavzu]` — Startap va loyihalar uchun g'oyalar generatsiyasi\n"
    "• `/tahlil [matn]` — Matnni tahrirlash va professional ko'rinishga keltirish\n"
    "• `/reja [maqsad]` — Bosqichma-bosqich harakatlar rejasini tuzish\n"
    "• `/yordam` — Buyruqlar ro'yxatini ko'rish\n\n"
    "💡 *Shuningdek:* Oddiy matn, rasm (caption bilan yoki usiz) hamda ovozli xabar (voice) yuborishingiz mumkin."
)

@dp.message(CommandStart())
async def cmd_start(message: Message):
    await message.answer(
        "Tizim Vercel serverida 24/7 ishga tushdi, janob!\n\n" + HELP_TEXT,
        parse_mode="Markdown"
    )

@dp.message(Command("yordam"))
async def cmd_help(message: Message):
    await message.answer(HELP_TEXT, parse_mode="Markdown")

@dp.message(Command("post"))
async def cmd_post(message: Message, command: CommandObject):
    if message.from_user.id != ADMIN_ID:
        await message.answer(
            f"Ruxsat yo‘q.\nSizning ID: `{message.from_user.id}`\nVercel ADMIN_ID: `{ADMIN_ID}`",
            parse_mode="Markdown"
        )
        return


    if not command.args:
        await message.answer(
            "Janob, post mavzusini yozing.\n"
            "Misol: `/post Startaplarda MVP nima uchun muhim?`",
            parse_mode="Markdown"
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
        response = ai_client.models.generate_content(
            model="gemini-3.5-flash-lite",
            contents=prompt
        )
        post_text = response.text.strip()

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
            f"{callback.message.text}\n\n✅ *Kanalga muvaffaqiyatli joylandi!*",
            parse_mode="Markdown"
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
        await message.answer("Janob, tarjima uchun matn yozing. Misol: `/tarjima Hello world`", parse_mode="Markdown")
        return
    response = ai_client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=f"Ushbu matn o'zbek tilida bo'lsa ingliz tiliga, boshqa tilda bo'lsa o'zbek tiliga tabiiy va aniq tarjima qil:\n\n{command.args}"
    )
    await message.answer(response.text)

@dp.message(Command("qisqartir"))
async def cmd_summarize(message: Message, command: CommandObject):
    if not command.args:
        await message.answer("Janob, qisqartirish uchun matn yuboring.", parse_mode="Markdown")
        return
    response = ai_client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=f"Ushbu matnning asosiy mag'zini o'zbek tilida 3-5 ta aniq punktda qisqartirib ber:\n\n{command.args}"
    )
    await message.answer(response.text)

@dp.message(Command("kod"))
async def cmd_code(message: Message, command: CommandObject):
    if not command.args:
        await message.answer("Janob, qanday kod kerakligini yozing. Misol: `/kod Python'da port skaner`", parse_mode="Markdown")
        return
    response = ai_client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=f"Senior dasturchi sifatida quyidagi vazifa uchun toza, optimallashgan kod yoz va o'zbek tilida qisqacha tushuntir:\n\n{command.args}",
        config=types.GenerateContentConfig(system_instruction=SYSTEM_PROMPT)
    )
    await message.answer(response.text)

@dp.message(Command("goya"))
async def cmd_idea(message: Message, command: CommandObject):
    if not command.args:
        await message.answer("Janob, qaysi soha bo'yicha g'oya kerak? Misol: `/goya AI startap`", parse_mode="Markdown")
        return
    response = ai_client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=f"Quyidagi mavzu bo'yicha 5 ta kreativ, amalga oshirish mumkin bo'lgan va zamonaviy g'oya taklif qil (har biriga MVP yechimini ham yoz):\n\n{command.args}",
        config=types.GenerateContentConfig(system_instruction=SYSTEM_PROMPT)
    )
    await message.answer(response.text)

@dp.message(Command("tahlil"))
async def cmd_polish(message: Message, command: CommandObject):
    if not command.args:
        await message.answer("Janob, tahrirlash uchun matn yuboring.", parse_mode="Markdown")
        return
    response = ai_client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=f"Ushbu matndagi imlo va uslubiy xatolarni tuzatib, uni yanada ta'sirli va professional ko'rinishga keltir:\n\n{command.args}",
        config=types.GenerateContentConfig(system_instruction=SYSTEM_PROMPT)
    )
    await message.answer(response.text)

@dp.message(Command("reja"))
async def cmd_plan(message: Message, command: CommandObject):
    if not command.args:
        await message.answer("Janob, maqsadni yozing. Misol: `/reja 1 oyda cybersecurity asoslarini o'rganish`", parse_mode="Markdown")
        return
    response = ai_client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=f"Quyidagi maqsadga erishish uchun aniq, bosqichma-bosqich harakatlar rejasini tuzib ber:\n\n{command.args}",
        config=types.GenerateContentConfig(system_instruction=SYSTEM_PROMPT)
    )
    await message.answer(response.text)

@dp.message(F.photo)
async def handle_photo(message: Message):
    photo_path = os.path.join(tempfile.gettempdir(), f"photo_{message.from_user.id}.jpg")
    try:
        photo = message.photo[-1]
        file = await bot.get_file(photo.file_id)
        await bot.download_file(file.file_path, photo_path)

        with open(photo_path, "rb") as f:
            img_bytes = f.read()

        prompt = message.caption if message.caption else "Ushbu rasmda nima tasvirlanganini o'zbek tilida batafsil tushuntirib ber."
        response = ai_client.models.generate_content(
            model="gemini-3.5-flash-lite",
            contents=[
                types.Part.from_bytes(data=img_bytes, mime_type="image/jpeg"),
                prompt
            ],
            config=types.GenerateContentConfig(system_instruction=SYSTEM_PROMPT)
        )
        await message.answer(response.text)
    except Exception as e:
        await message.answer(f"Rasmni o'qishda xatolik: {e}")
    finally:
        if os.path.exists(photo_path):
            os.remove(photo_path)

@dp.message(F.voice)
async def handle_voice(message: Message):
    voice_path = os.path.join(tempfile.gettempdir(), f"voice_{message.from_user.id}.ogg")
    try:
        file = await bot.get_file(message.voice.file_id)
        await bot.download_file(file.file_path, voice_path)

        with open(voice_path, "rb") as f:
            audio_bytes = f.read()

        response = ai_client.models.generate_content(
            model="gemini-3.5-flash-lite",
            contents=[
                types.Part.from_bytes(data=audio_bytes, mime_type="audio/ogg"),
                "Ushbu ovozli xabarni tingla va o'zbek tilida javob ber."
            ],
            config=types.GenerateContentConfig(system_instruction=SYSTEM_PROMPT)
        )
        await message.answer(response.text)
    except Exception as e:
        await message.answer(f"Ovozni o'qishda xatolik: {e}")
    finally:
        if os.path.exists(voice_path):
            os.remove(voice_path)

@dp.message(F.text)
async def handle_text(message: Message):
    try:
        response = ai_client.models.generate_content(
            model="gemini-3.5-flash-lite",
            contents=message.text,
            config=types.GenerateContentConfig(system_instruction=SYSTEM_PROMPT)
        )
        await message.answer(response.text)
    except Exception as e:
        await message.answer(f"Xatolik yuz berdi: {e}")

@app.post("/")
async def telegram_webhook(request: Request):
    data = await request.json()
    update = Update.model_validate(data, context={"bot": bot})
    await dp.feed_update(bot, update)
    return {"ok": True}

@app.get("/")
async def home():
    return {"status": "J.A.R.V.I.S. Vercel serverida ishlamoqda"}


