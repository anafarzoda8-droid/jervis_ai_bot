import os
import json
import asyncio
import tempfile
import requests
from datetime import datetime, timezone, timedelta
from fastapi import FastAPI, Request, HTTPException
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command, CommandObject
from aiogram.types import Message, Update, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from google import genai
from google.genai import types, errors
from openai import AsyncOpenAI 
from openai import AsyncOpenAI

app = FastAPI()

BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
from openai import AsyncOpenAI
OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY", "")
ai_client = AsyncOpenAI(api_key=OPENAI_API_KEY) if OPENAI_API_KEY else None

ADMIN_ID = int(os.environ.get("ADMIN_ID") or os.environ.get("Admin_Id") or 7562010224)
CHANNEL_ID = os.environ.get("CHANNEL_ID", "")
WEBHOOK_SECRET = os.environ.get("WEBHOOK_SECRET", "")

KV_URL = os.environ.get("KV_REST_API_URL", "")
KV_TOKEN = os.environ.get("KV_REST_API_TOKEN", "")

AI_MODELS = ["gemini-3.5-flash-lite", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]

UZ_TZ = timezone(timedelta(hours=5))

bot = Bot(token=BOT_TOKEN) if BOT_TOKEN else None
dp = Dispatcher()
ai_client = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None

SYSTEM_PROMPT = (
    "Sen J.A.R.V.I.S. — aqlli va tezkor sun'iy intellekt yordamchisan. "
    "Foydalanuvchiga 'bro' deb murojaat qil, javoblaringni o'zbek tilida, "
    "samimiy, aniq, lo'nda va tushunarli ber."
)

HELP_TEXT = (
    "🤖 J.A.R.V.I.S. Tizimi Buyruqlari, bro:\n\n"
    "📅 Dars jadvali va Eslatmalar:\n"
    "• /jadval — Bugungi va haftalik dars jadvalini ko'rish\n"
    "• /jadval_qosh [kun | darslar] — Kunlik dars jadvalini saqlash\n"
    "• /eslatma [vaqt matn] — Tadbir yoki vazifaga eslatma qo'yish\n"
    "• /eslatmalar — Faol eslatmalar ro'yxati\n"
    "• /eslatma_ochir [raqam] — Eslatmani o'chirish\n\n"
    "⚡ AI va Kanal vositalari:\n"
    "• /post [mavzu] — Kanal uchun AI post tayyorlash va joylash\n"
    "• /tarjima [matn] — O'zbek ↔ Ingliz/Rus tillariga tarjima\n"
    "• /qisqartir [matn] — Uzun matnning asosiy mag'zini chiqarish\n"
    "• /kod [vazifa] — Dasturlash bo'yicha kod yozish va xato tuzatish\n"
    "• /goya [mavzu] — Startap va loyihalar uchun g'oyalar generatsiyasi\n"
    "• /tahlil [matn] — Matnni tahrirlash va professional ko'rinishga keltirish\n"
    "• /reja [maqsad] — Bosqichma-bosqich harakatlar rejasini tuzish\n"
    "• /yordam — Buyruqlar ro'yxatini ko'rish"
)

DAYS_UZ = {
    0: "Dushanba",
    1: "Seshanba",
    2: "Chorshanba",
    3: "Payshanba",
    4: "Juma",
    5: "Shanba",
    6: "Yakshanba"
}


def kv_get(key, default):
    if not KV_URL or not KV_TOKEN:
        return default
    try:
        r = requests.get(
            f"{KV_URL}/get/{key}",
            headers={"Authorization": f"Bearer {KV_TOKEN}"},
            timeout=4
        )
        res = r.json().get("result")
        if res is None:
            return default
        return json.loads(res) if isinstance(res, str) else res
    except Exception:
        return default


def kv_set(key, value):
    if not KV_URL or not KV_TOKEN:
        return False
    try:
        r = requests.post(
            f"{KV_URL}",
            headers={"Authorization": f"Bearer {KV_TOKEN}"},
            json=["SET", key, json.dumps(value)],
            timeout=4
        )
        return r.status_code == 200
    except Exception:
        return False


async def generate_ai(contents, system_instruction=None):
    config = types.GenerateContentConfig(
        system_instruction=system_instruction,
        thinking_config=types.ThinkingConfig(thinking_level="minimal")
    )
    # band bo'lsa qayta urinadi, keyin zaxira modelga o'tadi
    for attempt, model in enumerate(AI_MODELS):
        try:
            response = await ai_client.aio.models.generate_content(
                model=model,
                contents=contents,
                config=config
            )
            break
        except errors.APIError as e:
            if e.code not in (429, 500, 503, 504):
                raise
            if attempt == len(AI_MODELS) - 1:
                raise RuntimeError("AI serveri hozir band, bro. 1-2 daqiqadan keyin qayta urinib ko'r.") from e
            await asyncio.sleep(1.5)

    if not response.text:
        raise ValueError("AI bo'sh javob qaytardi, qayta urinib ko'r")
    return response.text


async def send_long(message: Message, text: str):
    # Telegram bitta xabarda 4096 belgidan ortig'ini qabul qilmaydi
    for i in range(0, len(text), 4000):
        await message.answer(text[i:i + 4000])


@dp.message(CommandStart())
async def cmd_start(message: Message):
    await message.answer("Tizim Vercel serverida 24/7 ishga tushdi, bro!\n\n" + HELP_TEXT)


@dp.message(Command("yordam"))
async def cmd_help(message: Message):
    await message.answer(HELP_TEXT)


@dp.message(Command("jadval_qosh"))
async def cmd_add_schedule(message: Message, command: CommandObject):
    if message.from_user.id != ADMIN_ID:
        return
    if not command.args or "|" not in command.args:
        await message.answer(
            "Bro, format quyidagicha bo'lishi kerak:\n"
            "/jadval_qosh Dushanba | 09:00 - IT Systems, 11:00 - Programming"
        )
        return

    day_raw, lessons_raw = [x.strip() for x in command.args.split("|", 1)]
    day_key = day_raw.capitalize()
    if day_key not in DAYS_UZ.values():
        await message.answer("Kun nomini to'g'ri yoz, bro: Dushanba, Seshanba, Chorshanba, Payshanba, Juma, Shanba, Yakshanba")
        return

    schedule = kv_get("jarvis_schedule", {})
    schedule[day_key] = lessons_raw
    ok = kv_set("jarvis_schedule", schedule)
    if ok:
        await message.answer(f"✅ {day_key} kuni dars jadvali saqlandi, bro:\n{lessons_raw}")
    else:
        await message.answer("❌ Bazaga saqlashda xatolik yuz berdi, bro. Vercel Environment Variables ni tekshir.")


@dp.message(Command("jadval"))
async def cmd_show_schedule(message: Message):
    schedule = kv_get("jarvis_schedule", {})
    if not schedule:
        await message.answer(
            "Hozircha dars jadvali kiritilmagan, bro.\n"
            "Qo'shish uchun: /jadval_qosh Dushanba | 09:00 - IT Systems, 11:00 - Programming"
        )
        return

    now_uz = datetime.now(UZ_TZ)
    today_name = DAYS_UZ[now_uz.weekday()]
    today_lessons = schedule.get(today_name, "Bugun dars yo'q")

    lines = [f"📅 BUGUN ({today_name}):\n{today_lessons}\n", "📚 HAFTALIK JADVAL:"]
    for idx in range(7):
        d = DAYS_UZ[idx]
        if d in schedule:
            lines.append(f"• {d}: {schedule[d]}")

    await message.answer("\n".join(lines))


@dp.message(Command("eslatma"))
async def cmd_add_reminder(message: Message, command: CommandObject):
    if message.from_user.id != ADMIN_ID:
        return
    if not command.args:
        await message.answer(
            "Bro, eslatma vaqti va matnini yoz:\n"
            "• Bugun uchun: /eslatma 18:30 Speaking Club tayyorgarlik\n"
            "• Boshqa sana uchun: /eslatma 20.12 14:00 Startup Demo Day"
        )
        return

    now_uz = datetime.now(UZ_TZ)
    parts = command.args.strip().split()
    try:
        if len(parts) >= 3 and "." in parts[0] and ":" in parts[1]:
            dt_str = f"{parts[0]}.{now_uz.year} {parts[1]}"
            target_dt = datetime.strptime(dt_str, "%d.%m.%Y %H:%M").replace(tzinfo=UZ_TZ)
            if target_dt <= now_uz:
                # sana o'tib ketgan bo'lsa, keyingi yilga o'tkazamiz
                target_dt = target_dt.replace(year=target_dt.year + 1)
            text = " ".join(parts[2:])
        elif len(parts) >= 2 and ":" in parts[0]:
            t_obj = datetime.strptime(parts[0], "%H:%M")
            target_dt = now_uz.replace(hour=t_obj.hour, minute=t_obj.minute, second=0, microsecond=0)
            if target_dt <= now_uz:
                target_dt += timedelta(days=1)
            text = " ".join(parts[1:])
        else:
            raise ValueError("Format xato")
    except Exception:
        await message.answer(
            "Vaqtni to'g'ri formatda yoz, bro:\n"
            "Misol: /eslatma 18:30 Speaking Club yoki /eslatma 20.12 14:00 Demo Day"
        )
        return

    reminders = kv_get("jarvis_reminders", [])
    reminders.append({
        "time": target_dt.strftime("%Y-%m-%d %H:%M"),
        "text": text,
        "sent": False
    })
    ok = kv_set("jarvis_reminders", reminders)
    if ok:
        await message.answer(f"⏰ Eslatma o'rnatildi, bro:\n🕒 {target_dt.strftime('%d.%m.%Y %H:%M')}\n📝 {text}")
    else:
        await message.answer("❌ Bazaga yozilmadi, bro! KV_REST_API_URL yoki KV_REST_API_TOKEN topilmadi.")


@dp.message(Command("eslatmalar"))
async def cmd_list_reminders(message: Message):
    reminders = [r for r in kv_get("jarvis_reminders", []) if not r.get("sent")]
    if not reminders:
        await message.answer("Hozircha faol eslatmalar yo'q, bro.")
        return

    lines = ["⏰ FAOL ESLATMALAR VA TADBIRLAR:\n"]
    for i, r in enumerate(reminders, 1):
        lines.append(f"{i}. [{r['time']}] — {r['text']}")
    await message.answer("\n".join(lines))


@dp.message(Command("eslatma_ochir"))
async def cmd_delete_reminder(message: Message, command: CommandObject):
    if message.from_user.id != ADMIN_ID:
        return
    reminders = [r for r in kv_get("jarvis_reminders", []) if not r.get("sent")]
    if not command.args or not command.args.isdigit():
        await message.answer("O'chirish uchun raqamni yoz, bro: /eslatma_ochir 1")
        return
    idx = int(command.args) - 1
    if idx < 0 or idx >= len(reminders):
        await message.answer("Bunday raqamli eslatma topilmadi, bro.")
        return
    removed = reminders.pop(idx)
    kv_set("jarvis_reminders", reminders)
    await message.answer(f"🗑 O'chirildi, bro: {removed['text']}")


@dp.message(Command("post"))
async def cmd_post(message: Message, command: CommandObject):
    if message.from_user.id != ADMIN_ID:
        await message.answer(f"Ruxsat yo‘q. Sizning ID: {message.from_user.id}")
        return

    if not command.args:
        await message.answer("Bro, post mavzusini yoz.\nMisol: /post Startaplarda MVP nima uchun muhim?")
        return

    wait_msg = await message.answer("⏳ Post tayyorlanmoqda, bro...")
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
        post_text = (await generate_ai(prompt)).strip()[:4000]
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
        await callback.message.edit_text(f"{callback.message.text}\n\n✅ Kanalga muvaffaqiyatli joylandi, bro!")
        await callback.answer("Kanalga joylandi!")
    except Exception as e:
        await callback.answer(f"Xatolik: {e}", show_alert=True)


@dp.callback_query(F.data == "cancel_post")
async def on_cancel_post(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("Ruxsat yo‘q!", show_alert=True)
        return
    await callback.message.edit_text("❌ Post joylash bekor qilindi, bro.")
    await callback.answer("Bekor qilindi")


@dp.message(Command("tarjima"))
async def cmd_translate(message: Message, command: CommandObject):
    if not command.args:
        await message.answer("Bro, tarjima uchun matn yoz. Misol: /tarjima Hello world")
        return
    try:
        text = await generate_ai(f"Ushbu matn o'zbek tilida bo'lsa ingliz tiliga, boshqa tilda bo'lsa o'zbek tiliga tabiiy va aniq tarjima qil:\n\n{command.args}")
        await send_long(message, text)
    except Exception as e:
        await message.answer(f"Xatolik yuz berdi: {e}")


@dp.message(Command("qisqartir"))
async def cmd_summarize(message: Message, command: CommandObject):
    if not command.args:
        await message.answer("Bro, qisqartirish uchun matn yubor.")
        return
    try:
        text = await generate_ai(f"Ushbu matnning asosiy mag'zini o'zbek tilida 3-5 ta aniq punktda qisqartirib ber:\n\n{command.args}")
        await send_long(message, text)
    except Exception as e:
        await message.answer(f"Xatolik yuz berdi: {e}")


@dp.message(Command("kod"))
async def cmd_code(message: Message, command: CommandObject):
    if not command.args:
        await message.answer("Bro, qanday kod kerakligini yoz. Misol: /kod Python'da port skaner")
        return
    try:
        text = await generate_ai(f"Senior dasturchi sifatida quyidagi vazifa uchun toza, optimallashgan kod yoz va o'zbek tilida qisqacha tushuntir:\n\n{command.args}", SYSTEM_PROMPT)
        await send_long(message, text)
    except Exception as e:
        await message.answer(f"Xatolik yuz berdi: {e}")


@dp.message(Command("goya"))
async def cmd_idea(message: Message, command: CommandObject):
    if not command.args:
        await message.answer("Bro, qaysi soha bo'yicha g'oya kerak? Misol: /goya AI startap")
        return
    try:
        text = await generate_ai(f"Quyidagi mavzu bo'yicha 5 ta kreativ, amalga oshirish mumkin bo'lgan va zamonaviy g'oya taklif qil (har biriga MVP yechimini ham yoz):\n\n{command.args}", SYSTEM_PROMPT)
        await send_long(message, text)
    except Exception as e:
        await message.answer(f"Xatolik yuz berdi: {e}")


@dp.message(Command("tahlil"))
async def cmd_polish(message: Message, command: CommandObject):
    if not command.args:
        await message.answer("Bro, tahrirlash uchun matn yubor.")
        return
    try:
        text = await generate_ai(f"Ushbu matndagi imlo va uslubiy xatolarni tuzatib, uni yanada ta'sirli va professional ko'rinishga keltir:\n\n{command.args}", SYSTEM_PROMPT)
        await send_long(message, text)
    except Exception as e:
        await message.answer(f"Xatolik yuz berdi: {e}")


@dp.message(Command("reja"))
async def cmd_plan(message: Message, command: CommandObject):
    if not command.args:
        await message.answer("Bro, maqsadni yoz. Misol: /reja 1 oyda cybersecurity asoslarini o'rganish")
        return
    try:
        text = await generate_ai(f"Quyidagi maqsadga erishish uchun aniq, bosqichma-bosqich harakatlar rejasini tuzib ber:\n\n{command.args}", SYSTEM_PROMPT)
        await send_long(message, text)
    except Exception as e:
        await message.answer(f"Xatolik yuz berdi: {e}")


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
        text = await generate_ai([types.Part.from_bytes(data=img_bytes, mime_type="image/jpeg"), prompt], SYSTEM_PROMPT)
        await send_long(message, text)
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
        text = await generate_ai([types.Part.from_bytes(data=audio_bytes, mime_type="audio/ogg"), "Ushbu ovozli xabarni tingla va o'zbek tilida javob ber."], SYSTEM_PROMPT)
        await send_long(message, text)
    except Exception as e:
        await message.answer(f"Ovozni o'qishda xatolik: {e}")
    finally:
        if os.path.exists(voice_path):
            os.remove(voice_path)


@dp.message(F.text)
async def handle_text(message: Message):
    try:
        text = await generate_ai(message.text, SYSTEM_PROMPT)
        await send_long(message, text)
    except Exception as e:
        await message.answer(f"Xatolik yuz berdi: {e}")
async def generate_ai(contents, system_instruction=None):
    messages = []
    if system_instruction:
        messages.append({"role": "system", "content": system_instruction})
    
    # Agar oddiy matn bo'lsa
    if isinstance(contents, str):
        messages.append({"role": "user", "content": contents})
    else:
        messages.append({"role": "user", "content": str(contents)})

    response = await ai_client.chat.completions.create(
        model="gpt-4o-mini",
        messages=messages,
    )
    return response.choices[0].message.content


@app.get("/cron")
async def check_cron():
    now_uz = datetime.now(UZ_TZ)
    today_str = now_uz.strftime("%Y-%m-%d")
    sent_count = 0

    if now_uz.hour == 7:
        last_sched_date = kv_get("jarvis_last_sched_date", "")
        if last_sched_date != today_str:
            schedule = kv_get("jarvis_schedule", {})
            day_name = DAYS_UZ[now_uz.weekday()]
            if day_name in schedule:
                await bot.send_message(
                    chat_id=ADMIN_ID,
                    text=f"🌅 Xayrli tong, bro!\n📅 Bugungi ({day_name}) dars jadvalingiz:\n\n{schedule[day_name]}"
                )
                kv_set("jarvis_last_sched_date", today_str)
                sent_count += 1

    reminders = kv_get("jarvis_reminders", [])
    updated = False
    active_reminders = []
    for r in reminders:
        if r.get("sent"):
            continue
        target_dt = datetime.strptime(r["time"], "%Y-%m-%d %H:%M").replace(tzinfo=UZ_TZ)
        if now_uz >= target_dt:
            await bot.send_message(
                chat_id=ADMIN_ID,
                text=f"🔔 ESLATMA, BRO!\n\n📌 {r['text']}\n🕒 Belgilangan vaqt: {r['time']}"
            )
            updated = True
            sent_count += 1
        else:
            active_reminders.append(r)

    if updated:
        kv_set("jarvis_reminders", active_reminders)

    return {
        "ok": True,
        "kv_connected": bool(KV_URL and KV_TOKEN),
        "checked_at": now_uz.strftime("%Y-%m-%d %H:%M"),
        "sent": sent_count
    }


@app.post("/")
async def telegram_webhook(request: Request):
    if WEBHOOK_SECRET and request.headers.get("X-Telegram-Bot-Api-Secret-Token") != WEBHOOK_SECRET:
        raise HTTPException(status_code=403)
    data = await request.json()
    update = Update.model_validate(data, context={"bot": bot})
    await dp.feed_update(bot, update)
    return {"ok": True}


@app.get("/")
async def home():
    return {
        "status": "J.A.R.V.I.S. Vercel serverida ishlamoqda",
        "kv_connected": bool(KV_URL and KV_TOKEN)
    }
