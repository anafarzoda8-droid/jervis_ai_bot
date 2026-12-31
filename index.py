import os
import re
import hmac
import json
import hashlib
import tempfile
import requests
from datetime import datetime, timezone, timedelta
from fastapi import FastAPI, HTTPException, Request
from aiogram import Bot, Dispatcher, F
from aiogram.dispatcher.flags import get_flag
from aiogram.filters import CommandStart, Command, CommandObject
from aiogram.types import Message, Update, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from google import genai
from google.genai import types

app = FastAPI()

BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
GEMINI_API_KEY = (os.environ.get("GEMINI_API_KEY") or os.environ.get("gmne_ai") or "").strip()
ADMIN_ID = int(os.environ.get("ADMIN_ID") or os.environ.get("Admin_Id") or 7562010224)
CHANNEL_ID = os.environ.get("CHANNEL_ID", "")

KV_URL = os.environ.get("KV_REST_API_URL", "")
KV_TOKEN = os.environ.get("KV_REST_API_TOKEN", "")

# Begonalar uchun kunlik AI so'rovlar soni (0 bo'lsa, AI faqat adminga ochiq)
DAILY_LIMIT = int(os.environ.get("DAILY_LIMIT") or 10)
# O'rnatilsa, /cron faqat shu kalit bilan ishlaydi: /cron?key=... yoki "Authorization: Bearer ..."
CRON_SECRET = os.environ.get("CRON_SECRET", "")
# Telegram har so'rovda qaytaradigan kalit. Bot tokenidan olinadi, alohida sozlash shart emas
WEBHOOK_SECRET = hmac.new(BOT_TOKEN.encode(), b"jarvis-webhook", hashlib.sha256).hexdigest()

# Suhbat xotirasi: oxirgi nechta savol-javob va necha soniya saqlanadi
HISTORY_TURNS = 10
HISTORY_TTL = 7 * 24 * 3600
HISTORY_MAX_CHARS = 4000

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
    "• Yoki oddiy yoz/ayt: ertaga soat 5 da Speaking Club borligini eslat\n"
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
    "• /tozala — Suhbat xotirasini tozalash\n"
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


def kv_set(key, value, ttl=None):
    if not KV_URL or not KV_TOKEN:
        return False
    try:
        r = requests.post(
            f"{KV_URL}",
            headers={"Authorization": f"Bearer {KV_TOKEN}"},
            json=["SET", key, json.dumps(value)] + (["EX", ttl] if ttl else []),
            timeout=4
        )
        return r.status_code == 200
    except Exception:
        return False


def kv_incr(key, ttl):
    """Hisoblagichni bittaga oshiradi. Baza ishlamasa None qaytaradi."""
    if not KV_URL or not KV_TOKEN:
        return None
    try:
        r = requests.post(
            f"{KV_URL}/multi-exec",
            headers={"Authorization": f"Bearer {KV_TOKEN}"},
            json=[["INCR", key], ["EXPIRE", key, ttl]],
            timeout=4
        )
        r.raise_for_status()
        return int(r.json()[0]["result"])
    except Exception:
        return None


def same_secret(given, expected):
    return hmac.compare_digest((given or "").encode(), expected.encode())


@dp.message.middleware()
async def limit_ai_usage(handler, event: Message, data):
    """Admin bo'lmaganlarning AI so'rovlarini kuniga DAILY_LIMIT tagacha cheklaydi."""
    command = data.get("command")
    uses_ai = get_flag(data, "ai") and (command is None or command.args)
    if not uses_ai or (event.from_user and event.from_user.id == ADMIN_ID):
        return await handler(event, data)
    if DAILY_LIMIT <= 0 or not event.from_user:
        await event.answer("Bu bot shaxsiy, AI faqat egasiga ochiq.")
        return
    today = datetime.now(UZ_TZ).strftime("%Y-%m-%d")
    used = kv_incr(f"jarvis_ai_{event.from_user.id}_{today}", 172800)
    if used is None:
        await event.answer("AI hozircha vaqtincha ishlamayapti, keyinroq urinib ko'r.")
        return
    if used > DAILY_LIMIT:
        await event.answer(f"Bugungi limit tugadi ({DAILY_LIMIT} ta so'rov). Ertaga yana yozishing mumkin.")
        return
    return await handler(event, data)


def split_text(text, limit=4096):
    """Matnni Telegram limitiga (UTF-16 birliklarida) mos bo'laklarga, iloji bo'lsa qator oxiridan bo'ladi."""
    parts = []
    text = text.strip()
    while text:
        size = end = 0
        for ch in text:
            size += 2 if ord(ch) > 0xFFFF else 1
            if size > limit:
                break
            end += 1
        if end < len(text):
            for sep in ("\n", " "):
                pos = text.rfind(sep, 0, end + 1)
                if pos > end // 2:
                    end = pos
                    break
        if text[:end].strip():
            parts.append(text[:end].rstrip())
        # Kod surilib ketmasligi uchun faqat bo'lingan joydagi bitta belgi olib tashlanadi
        text = text[end + 1:] if text[end:end + 1] in ("\n", " ") else text[end:]
    return parts


async def answer_long(message: Message, text):
    for part in split_text(text or "") or ["AI bo'sh javob qaytardi, bro. Savolni boshqacharoq yozib ko'r."]:
        await message.answer(part)


REMINDER_RE = re.compile(
    r"^(?:(\d{1,2})\.(\d{1,2})(?:\.(\d{4}))?\.?\s+)?(\d{1,2}):(\d{2})\s+(.+)$",
    re.DOTALL
)
DATED_REMINDER_RE = re.compile(r"^\d{1,2}\.\d{1,2}(?:\.\d{4})?\.?\s+\d{1,2}:\d{2}\s+\S")


def parse_reminder(raw, now):
    """'18:30 matn', '23.12 13:00 matn', '23.12. 13:00 matn' yoki '23.12.2026 13:00 matn'."""
    m = REMINDER_RE.match(raw.strip())
    if not m:
        raise ValueError("Format xato")
    day, month, year, hour, minute, text = m.groups()
    if day is None:
        target = now.replace(hour=int(hour), minute=int(minute), second=0, microsecond=0)
        if target <= now:
            target += timedelta(days=1)
    else:
        target = datetime(int(year or now.year), int(month), int(day), int(hour), int(minute), tzinfo=now.tzinfo)
        # Yil yozilmagan va sana o'tib ketgan bo'lsa, keyingi yil nazarda tutiladi
        if year is None and target <= now:
            target = target.replace(year=now.year + 1)
    return target, text.strip()


async def generate_response(contents, system_instruction=None, tools=None):
    if ai_client is None:
        raise RuntimeError("GEMINI_API_KEY topilmadi. Uni Vercel Environment Variables ga qo'shib, qayta deploy qil.")
    config = types.GenerateContentConfig(system_instruction=system_instruction, tools=tools)
    return await ai_client.aio.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=contents,
        config=config
    )


async def generate_ai(contents, system_instruction=None):
    return (await generate_response(contents, system_instruction)).text


REMINDER_TOOL = types.Tool(function_declarations=[types.FunctionDeclaration(
    name="set_reminder",
    description="Foydalanuvchi biror narsani ma'lum vaqtda eslatishni so'raganda eslatma saqlaydi.",
    parameters=types.Schema(
        type=types.Type.OBJECT,
        properties={
            "when": types.Schema(
                type=types.Type.STRING,
                description="Eslatish vaqti, Toshkent vaqti bilan, qat'iy YYYY-MM-DD HH:MM formatida"
            ),
            "text": types.Schema(type=types.Type.STRING, description="Nimani eslatish kerakligi, qisqa, o'zbek tilida")
        },
        required=["when", "text"]
    )
)])
# Xotirada bajarilgan eslatma shu belgi bilan turadi
REMINDER_MARK = "[set_reminder bajarildi:"


def chat_prompt(is_admin, now):
    if not is_admin:
        return SYSTEM_PROMPT + " Sen eslatma o'rnata olmaysan, so'rashsa shuni ochiq ayt."
    return SYSTEM_PROMPT + (
        f"\n\nHozir Toshkent vaqti bilan {now:%Y-%m-%d %H:%M}, {DAYS_UZ[now.weekday()]}.\n"
        "Eslatmalar qoidasi:\n"
        "- Foydalanuvchi biror narsani eslatishni so'rasa, set_reminder funksiyasini chaqir. "
        "Bir nechta eslatma so'ralsa, har biri uchun alohida chaqir.\n"
        "- Eslatishni so'ramasdan shunchaki reja yoki voqea haqida gapirsa, chaqirma.\n"
        "- 'ertaga', 'indinga', 'juma kuni', '20 daqiqadan keyin' kabi iboralarni hozirgi vaqtdan hisobla.\n"
        "- Kun aytilmasa, shu soatning eng yaqin kelajakdagi vaqtini ol.\n"
        "- Soat 1 dan 6 gacha aytilib, 'tong', 'ertalab' yoki 'tunda' deyilmagan bo'lsa, tushdan keyingi vaqt deb tushun "
        "(soat 5 = 17:00).\n"
        "- Vaqt umuman aytilmagan bo'lsa, taxmin qilma, soat nechada eslatishni so'ra.\n"
        f"- Funksiyani chaqirmasdan eslatma o'rnatildi dema va '{REMINDER_MARK}' yozuvini o'zing yozma."
    )


def store_reminder(target_dt, text):
    reminders = kv_get("jarvis_reminders", [])
    reminders.append({
        "time": target_dt.strftime("%Y-%m-%d %H:%M"),
        "text": text,
        "sent": False
    })
    if kv_set("jarvis_reminders", reminders):
        return True, f"⏰ Eslatma o'rnatildi, bro:\n🕒 {target_dt.strftime('%d.%m.%Y %H:%M')} ({DAYS_UZ[target_dt.weekday()]})\n📝 {text}"
    return False, "❌ Bazaga yozilmadi, bro! KV_REST_API_URL yoki KV_REST_API_TOKEN topilmadi."


def run_reminder_call(args, now):
    """set_reminder chaqiruvini tekshirib bajaradi: (foydalanuvchiga javob, xotiraga yozuv)."""
    text = str(args.get("text") or "").strip()
    try:
        target = datetime.strptime(str(args.get("when")).strip().replace("T", " ")[:16], "%Y-%m-%d %H:%M")
        target = target.replace(tzinfo=now.tzinfo)
    except ValueError:
        target = None
    if target is None or not text:
        reply = "Vaqtini tushunmadim, bro. Kun va soatini aniqroq yoz, masalan: ertaga 17:00 da Speaking Club borligini eslat."
        return reply, reply
    if target <= now:
        reply = f"Bu vaqt o'tib ketgan, bro: {target.strftime('%d.%m.%Y %H:%M')}. Qachon eslatay?"
        return reply, reply
    ok, reply = store_reminder(target, text)
    return reply, f"{REMINDER_MARK} {target.strftime('%Y-%m-%d %H:%M')} — {text}]" if ok else reply


def history_key(message: Message):
    return f"jarvis_chat_{message.chat.id}_{message.from_user.id}"


async def chat_ai(message: Message, parts, user_text):
    """Oldingi suhbatni hisobga olib javob beradi. Xotirada rasm yoki ovoz o'rniga user_text saqlanadi."""
    key = history_key(message)
    history = kv_get(key, [])
    contents = [
        types.Content(role=h["role"], parts=[types.Part.from_text(text=h["text"])])
        for h in history
    ]
    contents.append(types.Content(role="user", parts=parts))
    now = datetime.now(UZ_TZ)
    is_admin = message.from_user.id == ADMIN_ID
    response = await generate_response(contents, chat_prompt(is_admin, now), [REMINDER_TOOL] if is_admin else None)
    calls = [c for c in (response.function_calls or []) if c.name == "set_reminder"] if is_admin else []
    if calls:
        results = [run_reminder_call(c.args or {}, now) for c in calls]
        await answer_long(message, "\n\n".join(r[0] for r in results))
        text = "\n".join(r[1] for r in results)
    else:
        text = response.text
        if text and REMINDER_MARK in text:
            # Model funksiyani chaqirmay, bajarilgandek yozgan: yolg'on tasdiq bermaymiz
            text = "Eslatma saqlanmadi, bro. Qaytadan yozib yubor yoki /eslatma 18:30 matn ko'rinishida qo'y."
        await answer_long(message, text)
    if text and text.strip():
        history += [
            {"role": "user", "text": user_text[:HISTORY_MAX_CHARS]},
            {"role": "model", "text": text[:HISTORY_MAX_CHARS]}
        ]
        kv_set(key, history[-2 * HISTORY_TURNS:], HISTORY_TTL)


@dp.message(CommandStart())
async def cmd_start(message: Message):
    await message.answer("Tizim Vercel serverida Gemini bilan 24/7 ishga tushdi, bro!\n\n" + HELP_TEXT)


@dp.message(Command("yordam"))
async def cmd_help(message: Message):
    await message.answer(HELP_TEXT)


@dp.message(Command("tozala"))
async def cmd_clear_history(message: Message):
    if kv_set(history_key(message), [], HISTORY_TTL):
        await message.answer("🧹 Suhbat xotirasi tozalandi, bro. Yangidan boshlaymiz!")
    else:
        await message.answer("❌ Xotirani tozalab bo'lmadi, bro. Birozdan keyin qayta urinib ko'r.")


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
    if message.from_user.id != ADMIN_ID:
        return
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
            "• Boshqa sana uchun: /eslatma 19.12 13:00 Startup Demo Day"
        )
        return

    await save_reminder(message, command.args)


async def save_reminder(message: Message, raw: str):
    try:
        target_dt, text = parse_reminder(raw, datetime.now(UZ_TZ))
    except ValueError:
        await message.answer(
            "Vaqtni to'g'ri formatda yoz, bro:\n"
            "Misol: /eslatma 18:30 Speaking Club yoki /eslatma 19.12 13:00 Demo Day"
        )
        return

    await message.answer(store_reminder(target_dt, text)[1])


@dp.message(Command("eslatmalar"))
async def cmd_list_reminders(message: Message):
    if message.from_user.id != ADMIN_ID:
        return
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
        f"Telegram kanali uchun quyidagi mavzuda qisqa, qiziqarli va "
        f"professional post yozib ber:\nMavzu: {command.args}\n\n"
        f"Talablar:\n"
        f"- O‘zbek tilida, jozibali sarlavha bilan boshlansin\n"
        f"- Maksimum 1200 belgi bo'lsin, qisqa abzaslar va emoji ishlatilsin\n"
        f"- Oxirida 3-4 ta mos heshteg bo‘lsin\n"
        f"- Ortiqcha kirish so‘zlarisiz faqat tayyor post matnining o‘zini yoz."
    )

    try:
        post_text = (await generate_ai(prompt)).strip()[:3800]
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ Kanalga joylash", callback_data="publish_post"),
                InlineKeyboardButton(text="❌ Bekor qilish", callback_data="cancel_post")
            ]
        ])
        await wait_msg.edit_text(post_text, reply_markup=keyboard)
    except Exception as e:
        await wait_msg.edit_text(f"Xatolik yuz berdi, bro: {e}")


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


@dp.message(Command("tarjima"), flags={"ai": True})
async def cmd_translate(message: Message, command: CommandObject):
    if not command.args:
        await message.answer("Bro, tarjima uchun matn yoz. Misol: /tarjima Hello world")
        return
    try:
        text = await generate_ai(f"Ushbu matn o'zbek tilida bo'lsa ingliz tiliga, boshqa tilda bo'lsa o'zbek tiliga tabiiy va aniq tarjima qil:\n\n{command.args}")
        await answer_long(message, text)
    except Exception as e:
        await message.answer(f"Xatolik yuz berdi: {e}")


@dp.message(Command("qisqartir"), flags={"ai": True})
async def cmd_summarize(message: Message, command: CommandObject):
    if not command.args:
        await message.answer("Bro, qisqartirish uchun matn yubor.")
        return
    try:
        text = await generate_ai(f"Ushbu matnning asosiy mag'zini o'zbek tilida 3-5 ta aniq punktda qisqartirib ber:\n\n{command.args}")
        await answer_long(message, text)
    except Exception as e:
        await message.answer(f"Xatolik yuz berdi: {e}")


@dp.message(Command("kod"), flags={"ai": True})
async def cmd_code(message: Message, command: CommandObject):
    if not command.args:
        await message.answer("Bro, qanday kod kerakligini yoz. Misol: /kod Python'da port skaner")
        return
    try:
        text = await generate_ai(f"Senior dasturchi sifatida quyidagi vazifa uchun toza, optimallashgan kod yoz va o'zbek tilida qisqacha tushuntir:\n\n{command.args}", SYSTEM_PROMPT)
        await answer_long(message, text)
    except Exception as e:
        await message.answer(f"Xatolik yuz berdi: {e}")


@dp.message(Command("goya"), flags={"ai": True})
async def cmd_idea(message: Message, command: CommandObject):
    if not command.args:
        await message.answer("Bro, qaysi soha bo'yicha g'oya kerak? Misol: /goya AI startap")
        return
    try:
        text = await generate_ai(f"Quyidagi mavzu bo'yicha 5 ta kreativ, amalga oshirish mumkin bo'lgan va zamonaviy g'oya taklif qil (har biriga MVP yechimini ham yoz):\n\n{command.args}", SYSTEM_PROMPT)
        await answer_long(message, text)
    except Exception as e:
        await message.answer(f"Xatolik yuz berdi: {e}")


@dp.message(Command("tahlil"), flags={"ai": True})
async def cmd_polish(message: Message, command: CommandObject):
    if not command.args:
        await message.answer("Bro, tahrirlash uchun matn yubor.")
        return
    try:
        text = await generate_ai(f"Ushbu matndagi imlo va uslubiy xatolarni tuzatib, uni yanada ta'sirli va professional ko'rinishga keltir:\n\n{command.args}", SYSTEM_PROMPT)
        await answer_long(message, text)
    except Exception as e:
        await message.answer(f"Xatolik yuz berdi: {e}")


@dp.message(Command("reja"), flags={"ai": True})
async def cmd_plan(message: Message, command: CommandObject):
    if not command.args:
        await message.answer("Bro, maqsadni yoz. Misol: /reja 1 oyda cybersecurity asoslarini o'rganish")
        return
    try:
        text = await generate_ai(f"Quyidagi maqsadga erishish uchun aniq, bosqichma-bosqich harakatlar rejasini tuzib ber:\n\n{command.args}", SYSTEM_PROMPT)
        await answer_long(message, text)
    except Exception as e:
        await message.answer(f"Xatolik yuz berdi: {e}")


@dp.message(F.photo, flags={"ai": True})
async def handle_photo(message: Message):
    photo_path = os.path.join(tempfile.gettempdir(), f"photo_{message.from_user.id}.jpg")
    try:
        photo = message.photo[-1]
        file = await bot.get_file(photo.file_id)
        await bot.download_file(file.file_path, photo_path)
        with open(photo_path, "rb") as f:
            img_bytes = f.read()
        prompt = message.caption if message.caption else "Ushbu rasmda nima tasvirlanganini o'zbek tilida batafsil tushuntirib ber."
        await chat_ai(
            message,
            [types.Part.from_bytes(data=img_bytes, mime_type="image/jpeg"), types.Part.from_text(text=prompt)],
            f"[Rasm yuborildi] {prompt}"
        )
    except Exception as e:
        await message.answer(f"Rasmni o'qishda xatolik: {e}")
    finally:
        if os.path.exists(photo_path):
            os.remove(photo_path)


@dp.message(F.voice, flags={"ai": True})
async def handle_voice(message: Message):
    voice_path = os.path.join(tempfile.gettempdir(), f"voice_{message.from_user.id}.ogg")
    try:
        file = await bot.get_file(message.voice.file_id)
        await bot.download_file(file.file_path, voice_path)
        with open(voice_path, "rb") as f:
            audio_bytes = f.read()
        await chat_ai(
            message,
            [
                types.Part.from_bytes(data=audio_bytes, mime_type="audio/ogg"),
                types.Part.from_text(text="Ushbu ovozli xabarni tingla va o'zbek tilida javob ber.")
            ],
            "[Ovozli xabar yuborildi]"
        )
    except Exception as e:
        await message.answer(f"Ovozni o'qishda xatolik: {e}")
    finally:
        if os.path.exists(voice_path):
            os.remove(voice_path)


@dp.message(F.text, flags={"ai": True})
async def handle_text(message: Message):
    # "/eslatma" yozilmasa ham "23.12 13:00 matn" eslatma deb olinadi
    if message.from_user.id == ADMIN_ID and DATED_REMINDER_RE.match(message.text.strip()):
        await save_reminder(message, message.text)
        return
    try:
        await chat_ai(message, [types.Part.from_text(text=message.text)], message.text)
    except Exception as e:
        await message.answer(f"Xatolik yuz berdi: {e}")


@app.get("/cron")
async def check_cron(request: Request, key: str = ""):
    if CRON_SECRET:
        bearer = request.headers.get("authorization", "").removeprefix("Bearer ")
        if not (same_secret(key, CRON_SECRET) or same_secret(bearer, CRON_SECRET)):
            raise HTTPException(status_code=403)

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
    if not bot or not same_secret(request.headers.get("x-telegram-bot-api-secret-token"), WEBHOOK_SECRET):
        raise HTTPException(status_code=403)
    data = await request.json()
    update = Update.model_validate(data, context={"bot": bot})
    await dp.feed_update(bot, update)
    return {"ok": True}


@app.get("/setup")
async def setup_webhook():
    """Joriy webhook manziliga maxfiy kalitni ulaydi. Manzilni o'zgartirmaydi, qayta ochish zararsiz."""
    if not bot:
        raise HTTPException(status_code=503, detail="BOT_TOKEN topilmadi")
    info = await bot.get_webhook_info()
    if not info.url:
        raise HTTPException(status_code=409, detail="Webhook o'rnatilmagan")
    return {"ok": await bot.set_webhook(info.url, secret_token=WEBHOOK_SECRET)}


@app.get("/")
async def home():
    return {
        "status": "J.A.R.V.I.S. (Gemini) Vercel serverida ishlamoqda",
        "kv_connected": bool(KV_URL and KV_TOKEN)
    }
