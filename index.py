import os
import re
import hmac
import json
import secrets
import calendar
import hashlib
import tempfile
import requests
from datetime import datetime, timezone, timedelta
from fastapi import FastAPI, HTTPException, Request
from aiogram import Bot, Dispatcher, F
from aiogram.dispatcher.flags import get_flag
from aiogram.filters import CommandStart, Command, CommandObject, ExceptionTypeFilter
from aiogram.types import (
    BotCommand, BotCommandScopeChat, BufferedInputFile, CallbackQuery, ErrorEvent, InlineKeyboardButton, InlineKeyboardMarkup, Message, Update
)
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

# Telegram'dagi "/" menyusi va /yordam shu ro'yxatlardan tuziladi
ADMIN_COMMANDS = [
    ("bugun", "Bugungi kun: darslar, eslatmalar, ob-havo"),
    ("eslatma", "Eslatma qo'yish"),
    ("eslatmalar", "Faol eslatmalar"),
    ("eslatma_ochir", "Eslatmani o'chirish"),
    ("vazifa", "Vazifa qo'shish"),
    ("vazifalar", "Vazifalar ro'yxati"),
    ("vazifa_ochir", "Vazifani o'chirish"),
    ("xarajat", "Xarajat yozish"),
    ("xarajatlar", "Shu oy xarajatlari"),
    ("xarajat_ochir", "Oxirgi xarajatni o'chirish"),
    ("eslab_qol", "Doimiy xotiraga yozish"),
    ("xotira", "Doimiy xotira"),
    ("xotira_ochir", "Doimiy xotiradan o'chirish"),
    ("jadval", "Dars jadvali"),
    ("jadval_qosh", "Dars jadvalini saqlash"),
    ("jadval_ochir", "Jadvaldan kunni o'chirish"),
    ("dars_eslatma", "Darsdan necha daqiqa oldin eslatish"),
    ("qidir", "Internetdan qidirish"),
    ("post", "Kanalga AI post"),
    ("post_matn", "Tayyor matnni kanalga joylash"),
    ("post_reja", "Postni rejalashtirish"),
    ("postlar", "Rejadagi postlar"),
    ("post_ochir", "Rejadagi postni bekor qilish"),
    ("zaxira", "Ma'lumotlar zaxirasini olish"),
    ("tiklash", "Zaxiradan tiklash")
]
PUBLIC_COMMANDS = [
    ("tarjima", "Matnni tarjima qilish"),
    ("qisqartir", "Matnni qisqartirish"),
    ("kod", "Kod yozish va tuzatish"),
    ("goya", "G'oyalar"),
    ("tahlil", "Matnni tahrirlash"),
    ("reja", "Harakatlar rejasi"),
    ("obhavo", "Ob-havo"),
    ("kurs", "Valyuta kursi"),
    ("tozala", "Suhbat xotirasini tozalash"),
    ("yordam", "Buyruqlar ro'yxati")
]


def help_text(is_admin):
    lines = ["🤖 J.A.R.V.I.S. buyruqlari, bro:\n"]
    if is_admin:
        lines += [f"• /{c} — {t}" for c, t in ADMIN_COMMANDS] + [""]
    lines += [f"• /{c} — {t}" for c, t in PUBLIC_COMMANDS]
    if is_admin:
        lines.append(
            "\n💬 Oddiy yozsang yoki aytsang ham tushunaman:\n"
            "• Ertaga soat 5 da Speaking Club borligini eslat\n"
            "• Har dushanba 9 da darsni eslat\n"
            "• Yo'q, 6 da qil\n"
            "• Vazifalarimga taqdimotni qo'sh\n"
            "• Tushlikka 35 ming ketdi\n"
            "• Eslab qol: startapim nomi Pokla AI\n"
            "• Kanalga MVP haqida post tayyorla, ertaga 19:00 da chiqsin\n"
            "• Dars jadvali rasmini yubor, o'zim saqlayman"
        )
    lines.append("\n📎 Rasm, ovozli xabar, PDF va matnli fayl ham yuborishing mumkin.")
    return "\n".join(lines)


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


class KVError(Exception):
    pass


def kv_load(key, default):
    """kv_get kabi, lekin baza xato bersa KVError. Ro'yxatni o'zgartirishdan oldin shu ishlatiladi:
    aks holda bir martalik uzilish butun ro'yxatni bo'sh qilib qayta yozib yuborardi."""
    try:
        r = requests.get(f"{KV_URL}/get/{key}", headers={"Authorization": f"Bearer {KV_TOKEN}"}, timeout=4)
        r.raise_for_status()
        res = r.json()["result"]
        value = json.loads(res) if isinstance(res, str) else res
    except Exception:
        raise KVError("❌ Baza javob bermadi, bro. Birozdan keyin qayta urinib ko'r.")
    return default if value is None else value


def kv_save(key, value, ttl=None):
    if not kv_set(key, value, ttl):
        raise KVError("❌ Bazaga yozilmadi, bro. Birozdan keyin qayta urinib ko'r.")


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


REPEATS = {"daily": "har kuni", "weekdays": "ish kunlari", "weekly": "har hafta", "monthly": "har oy"}
FIRED_TTL = 7 * 24 * 3600
# Bot bajargan amallar xotirada shu belgi bilan turadi
ACTION_MARK = "[amal bajarildi:"
ACTION_MARK_RE = re.compile(r"\[(?:amal|set_reminder) bajarildi:")

REPEAT_RE = re.compile(
    r"^har\s+(kuni?|ish\s+kuni|" + "|".join(d.lower() for d in DAYS_UZ.values()) + r")\s+(\d{1,2}:\d{2}\s+.+)$",
    re.IGNORECASE | re.DOTALL
)


def new_id():
    return secrets.token_hex(4)


def fmt_dt(dt):
    return f"{dt.strftime('%d.%m.%Y %H:%M')} ({DAYS_UZ[dt.weekday()]})"


def parse_dt(value):
    return datetime.strptime(str(value).strip().replace("T", " ")[:16], "%Y-%m-%d %H:%M").replace(tzinfo=UZ_TZ)


def with_ids(items):
    """Eski, id'siz yozuvlarga har o'qishda bir xil chiqadigan id beradi."""
    seen = set()
    for item in items:
        if not item.get("id"):
            base = f"{item.get('time')}|{item.get('text')}"
            k = 0
            while True:
                candidate = hashlib.sha1(f"{base}|{k}".encode()).hexdigest()[:8]
                if candidate not in seen:
                    break
                k += 1
            item["id"] = candidate
        seen.add(item["id"])
    return items


def find_item(items, item_id):
    return next((x for x in items if x["id"] == str(item_id)), None)


def by_number(items, raw):
    """Foydalanuvchi yozgan 1 dan boshlanadigan raqam bo'yicha yozuv, topilmasa None."""
    raw = (raw or "").strip()
    if not raw.isdecimal() or not 1 <= int(raw) <= len(items):
        return None
    return items[int(raw) - 1]


# ---------- Eslatmalar ----------

def load_reminders():
    items = with_ids([r for r in kv_load("jarvis_reminders", []) if not r.get("sent")])
    return sorted(items, key=lambda r: r["time"])


def next_time(target, repeat, day, now):
    """Takrorlanuvchi eslatmaning hozirdan keyingi birinchi vaqti."""
    while target <= now:
        if repeat == "monthly":
            year, month = (target.year + 1, 1) if target.month == 12 else (target.year, target.month + 1)
            target = target.replace(year=year, month=month, day=min(day, calendar.monthrange(year, month)[1]))
        else:
            target += timedelta(days=7 if repeat == "weekly" else 1)
            while repeat == "weekdays" and target.weekday() > 4:
                target += timedelta(days=1)
    return target


def clean_before(values):
    result = set()
    for v in values or []:
        try:
            v = int(v)
        except (TypeError, ValueError):
            continue
        if 0 < v <= 43200:
            result.add(v)
    return sorted(result, reverse=True)[:5]


def passed_before(before, target, now):
    return [m for m in before if target - timedelta(minutes=m) <= now]


def fmt_minutes(m):
    if m % 1440 == 0:
        return f"{m // 1440} kun"
    if m % 60 == 0:
        return f"{m // 60} soat"
    return f"{m} daqiqa"


def describe_reminder(r):
    lines = [f"🕒 {fmt_dt(parse_dt(r['time']))}"]
    if r.get("repeat"):
        lines.append(f"🔁 {REPEATS[r['repeat']]}")
    if r.get("before"):
        lines.append("⏳ Oldindan: " + ", ".join(fmt_minutes(m) for m in r["before"]) + " qolganda")
    lines.append(f"📝 {r['text']}")
    return "\n".join(lines)


def store_reminder(target, text, repeat="", before=None):
    now = datetime.now(UZ_TZ)
    before = clean_before(before)
    r = {
        "id": new_id(), "time": target.strftime("%Y-%m-%d %H:%M"), "text": text, "sent": False,
        "repeat": repeat if repeat in REPEATS else "", "day": target.day,
        "before": before, "before_sent": passed_before(before, target, now)
    }
    kv_save("jarvis_reminders", load_reminders() + [r])
    return r


def reminder_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Bajarildi", callback_data="rem:done")],
        [
            InlineKeyboardButton(text="⏰ 10 daqiqadan keyin", callback_data="rem:snooze"),
            InlineKeyboardButton(text="📅 Ertaga", callback_data="rem:tomorrow")
        ]
    ])


# ---------- Vazifalar, xarajatlar, doimiy xotira, rejalashtirilgan postlar ----------

def load_tasks():
    return with_ids(kv_load("jarvis_tasks", []))


def open_tasks(tasks):
    return [t for t in tasks if not t.get("done")]


def add_task(text):
    task = {"id": new_id(), "text": text, "done": None}
    kv_save("jarvis_tasks", load_tasks() + [task])
    return task


def finish_task(task_id, remove=False):
    tasks = load_tasks()
    task = find_item(open_tasks(tasks), task_id)
    if not task:
        return None
    if remove:
        tasks.remove(task)
    else:
        task["done"] = datetime.now(UZ_TZ).strftime("%Y-%m-%d")
    kv_save("jarvis_tasks", tasks)
    return task


def tasks_view(tasks):
    items = open_tasks(tasks)
    if not items:
        return "Ochiq vazifa yo'q, bro. Qo'shish: /vazifa Taqdimotni tayyorlash", None
    lines = ["📋 VAZIFALAR:\n"] + [f"{n}. {t['text']}" for n, t in enumerate(items, 1)]
    rows = [
        [InlineKeyboardButton(text=f"✅ {n}. {t['text'][:40]}", callback_data=f"task:{t['id']}")]
        for n, t in enumerate(items[:20], 1)
    ]
    return split_text("\n".join(lines))[0], InlineKeyboardMarkup(inline_keyboard=rows)


AMOUNT_RE = re.compile(r"(\d{1,3}(?:[ .,]\d{3})+|\d+(?:[.,]\d+)?)\s*(ming|mln|million|k)?(?!\w)", re.IGNORECASE)


def parse_expense(raw):
    """'35000 tushlik', 'tushlik 35 000', 'taksi 20 ming' -> (summa, nomi)."""
    raw = re.sub(r"(\d)(so['‘’ʻ]?m)\b", r"\1 \2", raw, flags=re.IGNORECASE)

    def value(m):
        number, unit = m.group(1), (m.group(2) or "").lower()
        if re.fullmatch(r"\d{1,3}(?:[ .,]\d{3})+", number):
            base = float(re.sub(r"[ .,]", "", number))
        else:
            base = float(number.replace(",", "."))
        return round(base * {"": 1, "k": 1000, "ming": 1000}.get(unit, 1000000))

    # "2 ta non 8000" da summa eng katta son
    m = max(AMOUNT_RE.finditer(raw), key=value, default=None)
    if not m:
        raise ValueError("Summa yo'q")
    amount = value(m)
    text = " ".join((raw[:m.start()] + " " + raw[m.end():]).split())
    text = re.sub(r"^so['‘’ʻ]?m\b\s*|\s*\bso['‘’ʻ]?m$", "", text, flags=re.IGNORECASE)
    if amount <= 0:
        raise ValueError("Summa noto'g'ri")
    return amount, text or "Boshqa"


def fmt_money(amount):
    return f"{amount:,}".replace(",", " ") + " so'm"


def expense_key(dt):
    return f"jarvis_expenses_{dt:%Y-%m}"


def add_expense(amount, text, category=""):
    now = datetime.now(UZ_TZ)
    items = kv_load(expense_key(now), [])
    items.append({
        "date": now.strftime("%Y-%m-%d"), "amount": amount, "text": text,
        "category": (category or text).strip().capitalize()
    })
    kv_save(expense_key(now), items)
    return sum(x["amount"] for x in items)


def expense_report(items, title):
    totals = {}
    for x in items:
        totals[x["category"]] = totals.get(x["category"], 0) + x["amount"]
    lines = [f"💸 {title}: {fmt_money(sum(totals.values()))}"]
    lines += [f"• {c}: {fmt_money(v)}" for c, v in sorted(totals.items(), key=lambda p: -p[1])]
    return "\n".join(lines)


def load_facts():
    return with_ids(kv_load("jarvis_facts", []))


def add_fact(text):
    fact = {"id": new_id(), "text": text[:500]}
    kv_save("jarvis_facts", (load_facts() + [fact])[-100:])
    return fact


def load_posts():
    return sorted(with_ids(kv_load("jarvis_posts", [])), key=lambda p: p["time"])


# ---------- Dars jadvali ----------

LESSON_RE = re.compile(r"^\s*(\d{1,2})[:.](\d{2})\s*(?:[-–—]\s*\d{1,2}[:.]\d{2})?\s*[-–—:]?\s*(.*)$", re.DOTALL)
DEFAULT_LESSON_ALERT = 15


def parse_lessons(raw):
    """'09:00 - IT, 11:00-12:20 - Matematika' -> [(540, '09:00', 'IT'), ...]. Vaqtsiz qismlar tashlab ketiladi."""
    lessons = []
    for part in re.split(r"[,;\n]", raw or ""):
        m = LESSON_RE.match(part)
        if m and int(m.group(1)) < 24 and int(m.group(2)) < 60:
            hour, minute = int(m.group(1)), int(m.group(2))
            lessons.append((hour * 60 + minute, f"{hour:02d}:{minute:02d}", m.group(3).strip() or "Dars"))
    return lessons


def build_schedule(days):
    """AI ajratgan kunlarni tekshirib, {kun: '09:00 - IT, ...'} ko'rinishiga keltiradi. Bo'sh kun '' bo'ladi."""
    result = {}
    for item in days or []:
        day = str(item.get("day") or "").strip().capitalize()
        if day not in DAYS_UZ.values():
            raise ValueError(f"Kun nomi noto'g'ri: {day}")
        lessons = []
        for lesson in item.get("lessons") or []:
            start = datetime.strptime(str(lesson.get("time")).strip(), "%H:%M").strftime("%H:%M")
            name = " ".join(re.sub(r"[,;\n]", " ", str(lesson.get("name") or "Dars")).split())
            lessons.append(f"{start} - {name}")
        old = [x for x in result.get(day, "").split(", ") if x]
        result[day] = ", ".join(sorted(set(old + lessons)))
    if not result:
        raise ValueError("Jadval bo'sh")
    return result


def schedule_lines(schedule):
    lines = []
    for day in DAYS_UZ.values():
        if day in schedule:
            lines.append(f"📌 {day}:")
            lines += [f"   {x.strip()}" for x in schedule[day].split(",") if x.strip()] or ["   dars yo'q"]
    return "\n".join(lines)


async def send_schedule_draft(message: Message, days):
    draft_id = new_id()
    kv_save(f"jarvis_draft_{draft_id}", {"schedule": days}, DRAFT_TTL)
    text = ("📚 Jadvalni shunday tushundim, bro. Tekshirib ol:\n\n" + schedule_lines(days)
            + "\n\nSaqlasang, shu kunlar yangilanadi, qolgan kunlar o'zgarmaydi.")
    parts = split_text(text)
    for part in parts[:-1]:
        await message.answer(part)
    await message.answer(parts[-1], reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Saqlash", callback_data=f"sched:{draft_id}"),
        InlineKeyboardButton(text="❌ Bekor qilish", callback_data="cancel_draft")
    ]]))


# ---------- Kanal postlari ----------

DRAFT_TTL = 2 * 24 * 3600
CAPTION_LIMIT = 1024


def post_limit(photo):
    return CAPTION_LIMIT if photo else 4096


async def write_post(topic, photo=None, image=None):
    prompt = post_prompt(topic, 700 if photo else 1200)
    text = await generate_ai([image, types.Part.from_text(text="Post shu rasm bilan chiqadi.\n" + prompt)] if image else prompt)
    parts = split_text(text or "", post_limit(photo))
    if not parts:
        raise RuntimeError("AI bo'sh javob qaytardi")
    return parts[0]


def draft_keyboard(draft_id, draft):
    rows = []
    if draft.get("time"):
        rows.append([InlineKeyboardButton(text=f"🗓 {parse_dt(draft['time']):%d.%m %H:%M} da joylash", callback_data=f"plan:{draft_id}")])
    rows.append([InlineKeyboardButton(text="✅ Hozir kanalga joylash", callback_data=f"pub:{draft_id}")])
    last = [InlineKeyboardButton(text="❌ Bekor qilish", callback_data="cancel_draft")]
    if draft.get("topic"):
        last.insert(0, InlineKeyboardButton(text="🔄 Qayta yozish", callback_data=f"redo:{draft_id}"))
    return InlineKeyboardMarkup(inline_keyboard=rows + [last])


async def send_post_draft(message: Message, text, topic=None, photo=None, target=None):
    draft = {"text": text, "topic": topic, "photo": photo}
    if target:
        draft["time"] = target.strftime("%Y-%m-%d %H:%M")
    draft_id = new_id()
    kv_save(f"jarvis_draft_{draft_id}", draft, DRAFT_TTL)
    if photo:
        await message.answer_photo(photo, caption=text, reply_markup=draft_keyboard(draft_id, draft))
    else:
        await message.answer(text, reply_markup=draft_keyboard(draft_id, draft))


async def publish_post(post):
    if not CHANNEL_ID:
        raise RuntimeError("Vercel'da CHANNEL_ID o'rnatilmagan")
    if post.get("photo"):
        await bot.send_photo(chat_id=CHANNEL_ID, photo=post["photo"], caption=post["text"])
    else:
        await bot.send_message(chat_id=CHANNEL_ID, text=post["text"])


async def close_draft(message: Message, note, keep_text=True):
    """Tugmalarni olib tashlab, natijani yozadi. Sig'masa, natijani alohida xabar qiladi."""
    old = (message.caption if message.photo else message.text) or ""
    text = f"{old}\n\n{note}" if keep_text and old else note
    if len(split_text(text, post_limit(message.photo))) > 1:
        await message.edit_reply_markup(reply_markup=None)
        await message.answer(note)
    elif message.photo:
        await message.edit_caption(caption=text)
    else:
        await message.edit_text(text)


async def download_photo(file_id):
    file = await bot.get_file(file_id)
    data = (await bot.download_file(file.file_path)).read()
    return types.Part.from_bytes(data=data, mime_type="image/jpeg")


# ---------- Zaxira nusxa ----------

BACKUP_LISTS = {
    "jarvis_reminders": ("eslatma", ("time", "text")),
    "jarvis_tasks": ("vazifa", ("text",)),
    "jarvis_facts": ("doimiy xotira", ("text",)),
    "jarvis_posts": ("rejadagi post", ("time", "text"))
}
EXPENSE_KEY_RE = re.compile(r"^jarvis_expenses_\d{4}-(?:0[1-9]|1[0-2])$")
BACKUP_MONTHS = 36


def kv_mget(keys):
    try:
        r = requests.post(KV_URL, headers={"Authorization": f"Bearer {KV_TOKEN}"}, json=["MGET", *keys], timeout=8)
        r.raise_for_status()
        values = r.json()["result"]
        return {k: json.loads(v) for k, v in zip(keys, values, strict=True) if v is not None}
    except Exception:
        raise KVError("❌ Baza javob bermadi, bro. Birozdan keyin qayta urinib ko'r.")


def backup_keys(now):
    months = []
    year, month = now.year, now.month
    for _ in range(BACKUP_MONTHS):
        months.append(f"jarvis_expenses_{year:04d}-{month:02d}")
        year, month = (year - 1, 12) if month == 1 else (year, month - 1)
    return [*BACKUP_LISTS, "jarvis_schedule", "jarvis_lesson_alert", *months]


def backup_summary(data):
    lines = [f"• {name}: {len(data[key])} ta" for key, (name, _) in BACKUP_LISTS.items() if data.get(key)]
    if data.get("jarvis_schedule"):
        lines.append(f"• dars jadvali: {len(data['jarvis_schedule'])} kun")
    expenses = sum(len(v) for k, v in data.items() if EXPENSE_KEY_RE.match(k))
    if expenses:
        lines.append(f"• xarajat: {expenses} ta")
    return "\n".join(lines) or "• hozircha ma'lumot yo'q"


async def send_backup(now, title="💾 Zaxira nusxa"):
    data = kv_mget(backup_keys(now))
    body = json.dumps({"jarvis_backup": 1, "created": now.strftime("%Y-%m-%d %H:%M"), "data": data}, ensure_ascii=False, indent=1)
    await bot.send_document(
        chat_id=ADMIN_ID,
        document=BufferedInputFile(body.encode(), filename=f"jarvis-zaxira-{now:%Y-%m-%d-%H%M}.json"),
        caption=f"{title}, bro:\n{backup_summary(data)}\n\nQaytarish: shu faylga javob qilib /tiklash deb yoz."
    )


def check_backup(raw, now):
    """Zaxira faylini tekshiradi. O'tib ketgan bir martalik eslatma va postlar tashlab ketiladi."""
    try:
        backup = json.loads(raw)
        if backup["jarvis_backup"] != 1:
            raise ValueError
        data = {}
        for key, value in backup["data"].items():
            if key in BACKUP_LISTS or EXPENSE_KEY_RE.match(key):
                fields = BACKUP_LISTS[key][1] if key in BACKUP_LISTS else ("date", "text", "category")
                for x in value:
                    if not all(isinstance(x[f], str) for f in fields):
                        raise ValueError
                    if "time" in fields:
                        parse_dt(x["time"])
                    if "date" in fields and not isinstance(x["amount"], int):
                        raise ValueError
                if key == "jarvis_posts":
                    value = [x for x in value if parse_dt(x["time"]) > now]
                if key == "jarvis_reminders":
                    value = [x for x in value if x.get("repeat") in REPEATS or parse_dt(x["time"]) > now]
                    for x in value:
                        target = parse_dt(x["time"])
                        if target <= now:
                            target = next_time(target, x["repeat"], int(x.get("day") or target.day), now)
                            x["time"] = target.strftime("%Y-%m-%d %H:%M")
                            x["before_sent"] = passed_before(x.get("before", []), target, now)
            elif key == "jarvis_schedule":
                if not all(d in DAYS_UZ.values() and isinstance(v, str) for d, v in value.items()):
                    raise ValueError
            elif key == "jarvis_lesson_alert":
                value = int(value)
            else:
                continue
            data[key] = value
        return data
    except (ValueError, KeyError, TypeError, AttributeError):
        raise ValueError("Bu Jarvis zaxira fayli emas yoki buzilgan, bro.")


# ---------- Ob-havo va valyuta ----------

WEATHER_LAT = os.environ.get("WEATHER_LAT") or "41.31"
WEATHER_LON = os.environ.get("WEATHER_LON") or "69.28"


def weather_name(code):
    for limit, name in [(0, "☀️ ochiq"), (3, "⛅ bulutli"), (48, "🌫 tuman"), (57, "🌦 mayda yomg'ir"),
                        (67, "🌧 yomg'ir"), (77, "❄️ qor"), (82, "🌧 jala"), (86, "❄️ qor"), (99, "⛈ momaqaldiroq")]:
        if code <= limit:
            return name
    return ""


def weather_text():
    try:
        r = requests.get("https://api.open-meteo.com/v1/forecast", params={
            "latitude": WEATHER_LAT, "longitude": WEATHER_LON, "timezone": "Asia/Tashkent", "forecast_days": 1,
            "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code"
        }, timeout=6)
        r.raise_for_status()
        d = {k: v[0] for k, v in r.json()["daily"].items()}
        text = f"🌤 Ob-havo: {weather_name(d['weather_code'])}, {round(d['temperature_2m_min'])}…{round(d['temperature_2m_max'])}°C"
        if d.get("precipitation_probability_max") is not None:
            text += f", yog'in ehtimoli {d['precipitation_probability_max']}%"
        return text
    except Exception:
        return None


def rates_text():
    try:
        r = requests.get("https://cbu.uz/uz/arkhiv-kursov-valyut/json/", timeout=6)
        r.raise_for_status()
        rates = {x["Ccy"]: x for x in r.json()}
        lines = []
        for ccy in ("USD", "EUR", "RUB"):
            diff = float(rates[ccy]["Diff"])
            lines.append(f"• {ccy}: {float(rates[ccy]['Rate']):,.2f} so'm ({diff:+.2f})".replace(",", " "))
        return f"💵 Markaziy bank kursi ({rates['USD']['Date']}):\n" + "\n".join(lines)
    except Exception:
        return None


# ---------- AI bajara oladigan amallar ----------

def make_tool(name, description, props, required):
    kinds = {
        "str": lambda d: types.Schema(type=types.Type.STRING, description=d),
        "int": lambda d: types.Schema(type=types.Type.INTEGER, description=d),
        "ints": lambda d: types.Schema(type=types.Type.ARRAY, items=types.Schema(type=types.Type.INTEGER), description=d),
        "repeat": lambda d: types.Schema(type=types.Type.STRING, enum=["none", *REPEATS], description=d)
    }
    return types.FunctionDeclaration(name=name, description=description, parameters=types.Schema(
        type=types.Type.OBJECT, properties={k: kinds[t](d) for k, (t, d) in props.items()}, required=required
    ))


SCHEDULE_FUNCTION = types.FunctionDeclaration(
    name="set_schedule",
    description="Matn, rasm yoki fayldagi haftalik dars jadvalini saqlash uchun tayyorlaydi. Foydalanuvchi tugma bilan tasdiqlaydi.",
    parameters=types.Schema(type=types.Type.OBJECT, required=["days"], properties={"days": types.Schema(
        type=types.Type.ARRAY,
        description="Faqat jadvalda ko'ringan yoki o'zgaradigan kunlar, har birining to'liq darslari bilan",
        items=types.Schema(type=types.Type.OBJECT, required=["day", "lessons"], properties={
            "day": types.Schema(type=types.Type.STRING, enum=list(DAYS_UZ.values())),
            "lessons": types.Schema(
                type=types.Type.ARRAY, description="Kun darslari. Kunni bo'shatish uchun bo'sh ro'yxat",
                items=types.Schema(type=types.Type.OBJECT, required=["time", "name"], properties={
                    "time": types.Schema(type=types.Type.STRING, description="Boshlanish vaqti, HH:MM"),
                    "name": types.Schema(type=types.Type.STRING, description="Fan nomi, bor bo'lsa xona, juft yoki toq hafta")
                })
            )
        })
    )})
)
FILE_TOOL = types.Tool(function_declarations=[SCHEDULE_FUNCTION])

WHEN = "Toshkent vaqti bilan, qat'iy YYYY-MM-DD HH:MM formatida"
BEFORE = "Asosiy vaqtdan necha daqiqa oldin ham ogohlantirish (1 kun = 1440, 1 soat = 60)"
ACTIONS_TOOL = types.Tool(function_declarations=[
    make_tool("set_reminder", "Foydalanuvchi biror narsani eslatishni so'raganda yangi eslatma saqlaydi.", {
        "when": ("str", WHEN), "text": ("str", "Nimani eslatish, qisqa, o'zbek tilida"),
        "repeat": ("repeat", "Takrorlanishi"), "before_minutes": ("ints", BEFORE)}, ["when", "text"]),
    make_tool("update_reminder", "Mavjud eslatmaning vaqti, matni yoki takrorini o'zgartiradi. Faqat o'zgaradigan maydonlar beriladi.", {
        "id": ("str", "Eslatma id'si"), "when": ("str", WHEN), "text": ("str", "Yangi matn"),
        "repeat": ("repeat", "Yangi takror"), "before_minutes": ("ints", BEFORE)}, ["id"]),
    make_tool("delete_reminder", "Eslatmani o'chiradi.", {"id": ("str", "Eslatma id'si")}, ["id"]),
    make_tool("add_task", "Vaqti aytilmagan ishni vazifalar ro'yxatiga qo'shadi.", {"text": ("str", "Vazifa matni")}, ["text"]),
    make_tool("complete_task", "Vazifani bajarilgan deb belgilaydi.", {"id": ("str", "Vazifa id'si")}, ["id"]),
    make_tool("delete_task", "Vazifani bajarilmagan holda ro'yxatdan o'chiradi.", {"id": ("str", "Vazifa id'si")}, ["id"]),
    make_tool("add_expense", "Foydalanuvchi sarflagan pulini xarajatlarga yozadi.", {
        "amount": ("int", "Summa so'mda, to'liq son (35 ming = 35000)"), "text": ("str", "Nimaga sarflangani"),
        "category": ("str", "Umumiy toifa: Ovqat, Transport, O'qish, Kiyim, Ko'ngilochar, Uy, Sog'liq yoki Boshqa")},
        ["amount", "text", "category"]),
    make_tool("remember_fact", "Foydalanuvchi 'eslab qol' degan ma'lumotni doimiy xotiraga yozadi.", {
        "text": ("str", "Ma'lumot, to'liq va mustaqil gap ko'rinishida")}, ["text"]),
    make_tool("forget_fact", "Doimiy xotiradagi ma'lumotni o'chiradi.", {"id": ("str", "Ma'lumot id'si")}, ["id"]),
    make_tool("web_search", "Yangilik, narx, natija kabi yangi ma'lumot kerak bo'lganda internetdan qidiradi.", {
        "query": ("str", "To'liq va mustaqil savol")}, ["query"]),
    make_tool("create_post", "Telegram kanali uchun post qoralamasini tayyorlaydi. Foydalanuvchi tugma bilan tasdiqlagandan keyin joylanadi.", {
        "topic": ("str", "Post mavzusi va talablari, postni bot o'zi yozadi"),
        "exact_text": ("str", "Foydalanuvchi tayyor matn bergan bo'lsa yoki qoralamani tuzatishni so'rasa, joylanadigan to'liq matn"),
        "when": ("str", "Keyinroq joylash vaqti. " + WHEN)}, []),
    SCHEDULE_FUNCTION
])


def chat_prompt(is_admin, now, use_tools=True):
    if not is_admin:
        return SYSTEM_PROMPT + " Sen eslatma o'rnata olmaysan, so'rashsa shuni ochiq ayt."
    text = SYSTEM_PROMPT + f"\n\nHozir Toshkent vaqti bilan {now:%Y-%m-%d %H:%M}, {DAYS_UZ[now.weekday()]}."
    facts = with_ids(kv_get("jarvis_facts", []))
    if facts:
        text += "\n\nFoydalanuvchi haqida doimiy xotira:\n" + "\n".join(f"- id={f['id']}: {f['text']}" for f in facts)
    if not use_tools:
        return text + (
            "\n\nFaylda dars jadvali bo'lsa va foydalanuvchi uni saqlashni so'rasa yoki hech narsa demasa, set_schedule chaqir. "
            "Bu xabarda eslatma qo'yish kabi boshqa amallarni bajara olmaysan, bajardim dema."
        )
    reminders = with_ids([r for r in kv_get("jarvis_reminders", []) if not r.get("sent")])
    if reminders:
        text += "\n\nFaol eslatmalar:\n" + "\n".join(
            f"- id={r['id']}: {r['time']}, {REPEATS.get(r.get('repeat'), 'bir marta')}: {r['text']}" for r in reminders)
    schedule = kv_get("jarvis_schedule", {})
    if schedule:
        text += "\n\nDars jadvali:\n" + "\n".join(f"- {d}: {v}" for d, v in schedule.items())
    tasks = open_tasks(with_ids(kv_get("jarvis_tasks", [])))
    if tasks:
        text += "\n\nOchiq vazifalar:\n" + "\n".join(f"- id={t['id']}: {t['text']}" for t in tasks)
    return text + (
        "\n\nAmallar qoidasi:\n"
        "- Eslatishni so'rasa set_reminder chaqir, bir nechta bo'lsa har biri uchun alohida. "
        "Eslatishni so'ramasdan shunchaki reja yoki voqea haqida gapirsa, chaqirma.\n"
        "- Hozirgina qo'yilgan yoki mavjud eslatmani tuzatsa ('yo'q, 6 da qil'), yangisini qo'shma, update_reminder chaqir.\n"
        "- 'ertaga', 'indinga', 'juma kuni', '20 daqiqadan keyin' kabi iboralarni hozirgi vaqtdan hisobla. "
        "Kun aytilmasa, shu soatning eng yaqin kelajakdagi vaqtini ol.\n"
        "- Soat 1 dan 6 gacha aytilib, 'tong', 'ertalab' yoki 'tunda' deyilmagan bo'lsa, tushdan keyingi vaqt deb tushun "
        "(soat 5 = 17:00).\n"
        "- Vaqt umuman aytilmagan bo'lsa, taxmin qilma, soat nechada eslatishni so'ra.\n"
        "- 'har dushanba' = weekly, 'har kuni' = daily, 'ish kunlari' = weekdays, 'har oy' = monthly; when birinchi sana. "
        "Haftada bir necha kun bo'lsa, har kuni uchun alohida weekly eslatma qo'y.\n"
        "- before_minutes ni faqat oldindan ogohlantirishni so'rasa yoki tadbir muhim desa ber (muhim bo'lsa 1440 va 60).\n"
        "- O'chirish, o'zgartirish yoki bajarildi deyishda id'ni yuqoridagi ro'yxatdan ol. Qaysi biri noaniq bo'lsa, so'ra.\n"
        "- add_expense ni faqat pul sarflaganini aytganda, remember_fact ni faqat eslab qolishni so'raganda chaqir.\n"
        "- Rasm yoki matnda foydalanuvchining dars jadvali bo'lsa yoki jadvalni o'zgartirishni so'rasa, set_schedule chaqir. "
        "O'qib bo'lmagan darsni taxmin qilma. Bitta darsni o'zgartirsa ham shu kunning barcha darslarini ber.\n"
        "- create_post ni faqat kanalga post tayyorlash yoki joylashni so'raganda chaqir. O'zi tayyor matn bergan bo'lsa, "
        "uni o'zgartirmay exact_text ga qo'y. Qoralamani tuzatishni so'rasa, tuzatilgan to'liq matnni exact_text ga qo'y. "
        "Post tugma bosilgandan keyin chiqadi, joylandi dema.\n"
        "- id'larni foydalanuvchiga ko'rsatma.\n"
        f"- Funksiyani chaqirmasdan amal bajarildi dema va '{ACTION_MARK}' yozuvini o'zing yozma."
    )


async def search_web(query):
    response = await generate_response(
        f"Internetdan qidirib, o'zbek tilida aniq va qisqa javob ber. Bugun {datetime.now(UZ_TZ):%Y-%m-%d}.\nSavol: {query}",
        SYSTEM_PROMPT, [types.Tool(google_search=types.GoogleSearch())]
    )
    text = (response.text or "").strip()
    if not text:
        return "Internetdan javob topilmadi, bro."
    meta = response.candidates[0].grounding_metadata if response.candidates else None
    sources = []
    for chunk in (meta.grounding_chunks if meta else None) or []:
        title = chunk.web.title if chunk.web else None
        if title and title not in sources:
            sources.append(title)
    return text + ("\n\n🔎 Manbalar: " + ", ".join(sources[:4]) if sources else "\n\n⚠️ Manba topilmadi, ma'lumotni tekshirib ol.")


async def run_action(name, args, now, message, image=None):
    """AI so'ragan amalni tekshirib bajaradi: (foydalanuvchiga javob, xotiraga yozuv).
    Tugmali qoralamani o'zi yuboradi, unda javob bo'sh bo'ladi."""
    text = str(args.get("text") or "").strip()

    def done(reply, note):
        return reply, f"{ACTION_MARK} {note}]"

    def fail(reply):
        return reply, reply

    if name == "set_schedule":
        try:
            days = build_schedule(args.get("days"))
        except (ValueError, AttributeError, TypeError):
            return fail("Jadvalni aniq o'qiy olmadim, bro. Tiniqroq rasm yubor yoki /jadval_qosh bilan yoz.")
        await send_schedule_draft(message, days)
        return done("", "jadval qoralamasi ko'rsatildi, hali saqlanmagan — " + json.dumps(days, ensure_ascii=False))

    if name == "create_post":
        target = None
        if args.get("when"):
            try:
                target = parse_dt(args["when"])
            except ValueError:
                return fail("Post vaqtini tushunmadim, bro. Kun va soatini aniqroq yoz.")
            if target <= now:
                return fail(f"Bu vaqt o'tib ketgan, bro: {fmt_dt(target)}. Postni qachon joylay?")
        photo = message.photo[-1].file_id if message.photo else None
        post_text = str(args.get("exact_text") or "").strip()
        topic = str(args.get("topic") or "").strip()
        if post_text:
            topic = None
            if len(split_text(post_text, post_limit(photo))) > 1:
                return fail(f"Matn uzun, bro: {'rasmli ' if photo else ''}post {post_limit(photo)} belgidan oshmasin.")
        elif topic:
            post_text = await write_post(topic, photo, image)
        else:
            return fail("Post mavzusini yoz, bro. Masalan: kanalga MVP haqida post tayyorla.")
        await send_post_draft(message, post_text, topic, photo, target)
        return done("", f"post qoralamasi ko'rsatildi, hali joylanmagan — {post_text}")

    if name in ("set_reminder", "update_reminder"):
        reminders = load_reminders() if name == "update_reminder" else []
        current = find_item(reminders, args.get("id")) if name == "update_reminder" else {}
        if current is None:
            return fail("Bunday eslatma topilmadi, bro. /eslatmalar ni ko'r.")
        text = text or current.get("text", "")
        repeat = args.get("repeat") or current.get("repeat", "")
        repeat = repeat if repeat in REPEATS else ""
        try:
            target = parse_dt(args.get("when") or current.get("time"))
        except ValueError:
            target = None
        if target is None or not text:
            return fail("Vaqtini tushunmadim, bro. Kun va soatini aniqroq yoz, masalan: ertaga 17:00 da Speaking Club borligini eslat.")
        day = target.day if args.get("when") else current.get("day", target.day)
        if target <= now and repeat:
            target = next_time(target, repeat, day, now)
        if target <= now:
            return fail(f"Bu vaqt o'tib ketgan, bro: {fmt_dt(target)}. Qachon eslatay?")
        if name == "set_reminder":
            r = store_reminder(target, text, repeat, args.get("before_minutes"))
            return done("⏰ Eslatma o'rnatildi, bro:\n" + describe_reminder(r), f"eslatma saqlandi {r['time']} — {text}")
        before = clean_before(args["before_minutes"]) if args.get("before_minutes") is not None else current.get("before", [])
        current.update(time=target.strftime("%Y-%m-%d %H:%M"), text=text, repeat=repeat, day=day,
                       before=before, before_sent=passed_before(before, target, now))
        kv_save("jarvis_reminders", reminders)
        return done("✏️ Eslatma o'zgartirildi, bro:\n" + describe_reminder(current), f"eslatma o'zgartirildi {current['time']} — {text}")

    if name == "delete_reminder":
        reminders = load_reminders()
        r = find_item(reminders, args.get("id"))
        if not r:
            return fail("Bunday eslatma topilmadi, bro. /eslatmalar ni ko'r.")
        reminders.remove(r)
        kv_save("jarvis_reminders", reminders)
        return done(f"🗑 Eslatma o'chirildi, bro: {r['text']}", f"eslatma o'chirildi — {r['text']}")

    if name in ("complete_task", "delete_task"):
        task = finish_task(args.get("id"), remove=name == "delete_task")
        if not task:
            return fail("Bunday vazifa topilmadi, bro. /vazifalar ni ko'r.")
        if name == "delete_task":
            return done(f"🗑 Vazifa o'chirildi: {task['text']}", f"vazifa o'chirildi — {task['text']}")
        return done(f"✅ Bajarildi, zo'r bro: {task['text']}", f"vazifa bajarildi — {task['text']}")

    if name == "forget_fact":
        facts = load_facts()
        fact = find_item(facts, args.get("id"))
        if not fact:
            return fail("Bunday ma'lumot xotirada yo'q, bro. /xotira ni ko'r.")
        facts.remove(fact)
        kv_save("jarvis_facts", facts)
        return done(f"🗑 Xotiradan o'chirildi: {fact['text']}", "ma'lumot xotiradan o'chirildi")

    if name == "web_search":
        reply = await search_web(str(args.get("query") or ""))
        return reply, reply

    if not text:
        return fail("Matnini tushunmadim, bro. Aniqroq yoz.")
    if name == "add_task":
        add_task(text)
        return done(f"📋 Vazifa qo'shildi, bro: {text}", f"vazifa qo'shildi — {text}")
    if name == "remember_fact":
        add_fact(text)
        return done(f"🧠 Eslab qoldim, bro: {text}", f"doimiy xotiraga yozildi — {text}")
    if name == "add_expense":
        try:
            amount = int(args.get("amount"))
        except (TypeError, ValueError):
            amount = 0
        if amount <= 0:
            return fail("Summani tushunmadim, bro. Masalan: tushlik 35000")
        total = add_expense(amount, text, str(args.get("category") or ""))
        return done(f"💸 Yozildi, bro: {text} — {fmt_money(amount)}\nBu oy jami: {fmt_money(total)}",
                    f"xarajat yozildi — {text} {amount}")
    return fail("Bu amalni bajara olmayman, bro.")


def history_key(message: Message):
    return f"jarvis_chat_{message.chat.id}_{message.from_user.id}"


def remember_turn(message: Message, user_text, text):
    if not text or not text.strip():
        return
    key = history_key(message)
    history = kv_get(key, []) + [
        {"role": "user", "text": user_text[:HISTORY_MAX_CHARS]},
        {"role": "model", "text": text[:HISTORY_MAX_CHARS]}
    ]
    kv_set(key, history[-2 * HISTORY_TURNS:], HISTORY_TTL)


async def chat_ai(message: Message, parts, user_text, use_tools=True, image=None):
    """Oldingi suhbatni hisobga olib javob beradi. Xotirada rasm, ovoz yoki fayl o'rniga user_text saqlanadi."""
    contents = [
        types.Content(role=h["role"], parts=[types.Part.from_text(text=h["text"])])
        for h in kv_get(history_key(message), [])
    ]
    contents.append(types.Content(role="user", parts=parts))
    now = datetime.now(UZ_TZ)
    is_admin = message.from_user.id == ADMIN_ID
    tool = None
    if is_admin:
        # Fayl ichidagi matn boshqa amal bajartira olmasligi uchun unga faqat tasdiqlanadigan jadval ochiq
        tool = ACTIONS_TOOL if use_tools else FILE_TOOL
    response = await generate_response(contents, chat_prompt(is_admin, now, use_tools), [tool] if tool else None)
    allowed = {f.name for f in tool.function_declarations} if tool else set()
    calls = [c for c in (response.function_calls or []) if c.name in allowed]
    if calls:
        results = []
        for call in calls:
            try:
                results.append(await run_action(call.name, call.args or {}, now, message, image))
            except Exception as e:
                # Bitta amal xato bersa ham, oldin bajarilganlari foydalanuvchiga aytiladi
                results.append((f"Xatolik yuz berdi: {e}",) * 2)
        replies = [r[0] for r in results if r[0]]
        if replies:
            await answer_long(message, "\n\n".join(replies))
        text = "\n".join(r[1] for r in results)
    else:
        text = response.text
        if text and ACTION_MARK_RE.search(text):
            # Model funksiyani chaqirmay, bajarilgandek yozgan: yolg'on tasdiq bermaymiz
            text = "Bu amal saqlanmadi, bro. Qaytadan yozib yubor yoki /yordam dagi buyruqdan foydalan."
        await answer_long(message, text)
    remember_turn(message, user_text, text)


@dp.errors(ExceptionTypeFilter(KVError))
async def on_kv_error(event: ErrorEvent):
    if event.update.message:
        await event.update.message.answer(str(event.exception))
    elif event.update.callback_query:
        await event.update.callback_query.answer(str(event.exception)[:200], show_alert=True)
    return True


@dp.message(CommandStart())
async def cmd_start(message: Message):
    await message.answer("Tizim Vercel serverida Gemini bilan 24/7 ishga tushdi, bro!\n\n" + help_text(message.from_user.id == ADMIN_ID))


@dp.message(Command("yordam"))
async def cmd_help(message: Message):
    await message.answer(help_text(message.from_user.id == ADMIN_ID))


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
            "/jadval_qosh Dushanba | 09:00 - IT Systems, 11:00 - Programming\n\n"
            "Osonroq yo'li: jadval rasmini yubor, o'zim o'qib olaman."
        )
        return

    day_raw, lessons_raw = [x.strip() for x in command.args.split("|", 1)]
    day_key = day_raw.capitalize()
    if day_key not in DAYS_UZ.values():
        await message.answer("Kun nomini to'g'ri yoz, bro: Dushanba, Seshanba, Chorshanba, Payshanba, Juma, Shanba, Yakshanba")
        return

    schedule = kv_load("jarvis_schedule", {})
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
            "Jadval rasmini yubor yoki yoz: /jadval_qosh Dushanba | 09:00 - IT Systems, 11:00 - Programming"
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
            "• Boshqa sana uchun: /eslatma 19.12 13:00 Startup Demo Day\n"
            "• Takrorlash: /eslatma har dushanba 09:00 Dars"
        )
        return

    await save_reminder(message, command.args)


async def save_reminder(message: Message, raw: str):
    now = datetime.now(UZ_TZ)
    repeat = ""
    m = REPEAT_RE.match(raw.strip())
    try:
        if m:
            word = " ".join(m.group(1).lower().split())
            target_dt, text = parse_reminder(m.group(2), now)
            if word in ("kun", "kuni"):
                repeat = "daily"
            elif word == "ish kuni":
                repeat = "weekdays"
                while target_dt.weekday() > 4:
                    target_dt += timedelta(days=1)
            else:
                repeat = "weekly"
                while DAYS_UZ[target_dt.weekday()].lower() != word:
                    target_dt += timedelta(days=1)
        else:
            target_dt, text = parse_reminder(raw, now)
    except ValueError:
        await message.answer(
            "Vaqtni to'g'ri formatda yoz, bro:\n"
            "Misol: /eslatma 18:30 Speaking Club yoki /eslatma 19.12 13:00 Demo Day\n"
            "Takrorlash: /eslatma har dushanba 09:00 Dars"
        )
        return
    if target_dt <= now:
        await message.answer(f"Bu vaqt o'tib ketgan, bro: {fmt_dt(target_dt)}")
        return
    await message.answer("⏰ Eslatma o'rnatildi, bro:\n" + describe_reminder(store_reminder(target_dt, text, repeat)))


@dp.message(Command("eslatmalar"))
async def cmd_list_reminders(message: Message):
    if message.from_user.id != ADMIN_ID:
        return
    reminders = load_reminders()
    if not reminders:
        await message.answer("Hozircha faol eslatmalar yo'q, bro.")
        return
    lines = ["⏰ FAOL ESLATMALAR VA TADBIRLAR:\n"]
    for i, r in enumerate(reminders, 1):
        repeat = f" 🔁 {REPEATS[r['repeat']]}" if r.get("repeat") else ""
        lines.append(f"{i}. [{r['time']}]{repeat} — {r['text']}")
    lines.append("\nO'chirish: /eslatma_ochir 1")
    await answer_long(message, "\n".join(lines))


@dp.message(Command("eslatma_ochir"))
async def cmd_delete_reminder(message: Message, command: CommandObject):
    if message.from_user.id != ADMIN_ID:
        return
    reminders = load_reminders()
    r = by_number(reminders, command.args)
    if not r:
        await message.answer("Bunday raqamli eslatma topilmadi, bro. /eslatmalar dagi raqamni yoz: /eslatma_ochir 1")
        return
    reminders.remove(r)
    kv_save("jarvis_reminders", reminders)
    await message.answer(f"🗑 O'chirildi, bro: {r['text']}")


@dp.callback_query(F.data.startswith("rem:"))
async def on_reminder_button(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("Ruxsat yo‘q!", show_alert=True)
        return
    action = callback.data.split(":")[1]
    fired_key = f"jarvis_fired_{callback.message.message_id}"
    fired = kv_load(fired_key, None)
    if not fired:
        await callback.answer("Bu eslatma tugmasi allaqachon ishlatilgan yoki eskirgan, bro.", show_alert=True)
        return
    now = datetime.now(UZ_TZ)
    if action == "done":
        note = "✅ Bajarildi"
    else:
        if action == "snooze":
            target = now + timedelta(minutes=10)
        else:
            old = parse_dt(fired["time"])
            target = (now + timedelta(days=1)).replace(hour=old.hour, minute=old.minute, second=0, microsecond=0)
        store_reminder(target, fired["text"])
        note = f"⏰ Keyingi eslatma: {fmt_dt(target)}"
    kv_set(fired_key, None, 60)
    await callback.message.edit_text(f"{callback.message.text}\n\n{note}")
    await callback.answer("Bo'ldi, bro!")


@dp.message(Command("vazifa"))
async def cmd_add_task(message: Message, command: CommandObject):
    if message.from_user.id != ADMIN_ID:
        return
    if not command.args:
        await message.answer("Bro, vazifani yoz. Misol: /vazifa Taqdimotni tayyorlash")
        return
    add_task(command.args.strip()[:500])
    await message.answer(f"📋 Vazifa qo'shildi, bro: {command.args.strip()[:500]}\nRo'yxat: /vazifalar")


@dp.message(Command("vazifalar"))
async def cmd_list_tasks(message: Message):
    if message.from_user.id != ADMIN_ID:
        return
    text, keyboard = tasks_view(load_tasks())
    await message.answer(text, reply_markup=keyboard)


@dp.message(Command("vazifa_ochir"))
async def cmd_delete_task(message: Message, command: CommandObject):
    if message.from_user.id != ADMIN_ID:
        return
    task = by_number(open_tasks(load_tasks()), command.args)
    if not task:
        await message.answer("Bunday raqamli vazifa topilmadi, bro. /vazifalar dagi raqamni yoz: /vazifa_ochir 1")
        return
    finish_task(task["id"], remove=True)
    await message.answer(f"🗑 O'chirildi, bro: {task['text']}")


@dp.callback_query(F.data.startswith("task:"))
async def on_task_button(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("Ruxsat yo‘q!", show_alert=True)
        return
    task = finish_task(callback.data.split(":")[1])
    text, keyboard = tasks_view(load_tasks())
    if text != callback.message.text:
        await callback.message.edit_text(text, reply_markup=keyboard)
    await callback.answer("✅ Bajarildi, zo'r!" if task else "Bu vazifa ro'yxatda yo'q, bro.")


@dp.message(Command("xarajat"))
async def cmd_add_expense(message: Message, command: CommandObject):
    if message.from_user.id != ADMIN_ID:
        return
    try:
        amount, text = parse_expense(command.args or "")
    except ValueError:
        await message.answer("Bro, summa va nimaga ketganini yoz. Misol: /xarajat 35000 tushlik")
        return
    total = add_expense(amount, text)
    await message.answer(f"💸 Yozildi, bro: {text} — {fmt_money(amount)}\nBu oy jami: {fmt_money(total)}")


@dp.message(Command("xarajatlar"))
async def cmd_list_expenses(message: Message):
    if message.from_user.id != ADMIN_ID:
        return
    items = kv_load(expense_key(datetime.now(UZ_TZ)), [])
    if not items:
        await message.answer("Bu oy xarajat yozilmagan, bro. Misol: /xarajat 35000 tushlik")
        return
    last = [f"{x['date'][8:]}.{x['date'][5:7]} {x['text']} — {fmt_money(x['amount'])}" for x in items[-5:]]
    await answer_long(message, expense_report(items, "BU OY JAMI") + "\n\nOxirgilari:\n" + "\n".join(last)
                      + "\n\nOxirgisini o'chirish: /xarajat_ochir")


@dp.message(Command("xarajat_ochir"))
async def cmd_delete_expense(message: Message):
    if message.from_user.id != ADMIN_ID:
        return
    key = expense_key(datetime.now(UZ_TZ))
    items = kv_load(key, [])
    if not items:
        await message.answer("Bu oy o'chiradigan xarajat yo'q, bro.")
        return
    x = items.pop()
    kv_save(key, items)
    await message.answer(f"🗑 Oxirgi xarajat o'chirildi: {x['text']} — {fmt_money(x['amount'])}")


@dp.message(Command("eslab_qol"))
async def cmd_add_fact(message: Message, command: CommandObject):
    if message.from_user.id != ADMIN_ID:
        return
    if not command.args:
        await message.answer("Bro, nimani eslab qolay? Misol: /eslab_qol Startapim nomi Pokla AI")
        return
    await message.answer(f"🧠 Eslab qoldim, bro: {add_fact(command.args.strip())['text']}")


@dp.message(Command("xotira"))
async def cmd_list_facts(message: Message):
    if message.from_user.id != ADMIN_ID:
        return
    facts = load_facts()
    if not facts:
        await message.answer("Doimiy xotira bo'sh, bro. Qo'shish: /eslab_qol Startapim nomi Pokla AI")
        return
    lines = ["🧠 DOIMIY XOTIRA:\n"] + [f"{n}. {f['text']}" for n, f in enumerate(facts, 1)]
    await answer_long(message, "\n".join(lines) + "\n\nO'chirish: /xotira_ochir 1")


@dp.message(Command("xotira_ochir"))
async def cmd_delete_fact(message: Message, command: CommandObject):
    if message.from_user.id != ADMIN_ID:
        return
    facts = load_facts()
    fact = by_number(facts, command.args)
    if not fact:
        await message.answer("Bunday raqamli ma'lumot topilmadi, bro. /xotira dagi raqamni yoz: /xotira_ochir 1")
        return
    facts.remove(fact)
    kv_save("jarvis_facts", facts)
    await message.answer(f"🗑 Xotiradan o'chirildi: {fact['text']}")


@dp.message(Command("qidir"))
async def cmd_search(message: Message, command: CommandObject):
    if message.from_user.id != ADMIN_ID:
        return
    if not command.args:
        await message.answer("Bro, nimani qidiray? Misol: /qidir bugungi IT yangiliklari")
        return
    try:
        text = await search_web(command.args)
        await answer_long(message, text)
        remember_turn(message, f"/qidir {command.args}", text)
    except Exception as e:
        await message.answer(f"Xatolik yuz berdi: {e}")


@dp.message(Command("obhavo"))
async def cmd_weather(message: Message):
    await message.answer(weather_text() or "Ob-havo xizmati hozir javob bermadi, bro.")


@dp.message(Command("kurs"))
async def cmd_rates(message: Message):
    await message.answer(rates_text() or "Markaziy bank sayti hozir javob bermadi, bro.")


@dp.message(Command("bugun"))
async def cmd_today(message: Message):
    if message.from_user.id != ADMIN_ID:
        return
    await answer_long(message, day_summary(datetime.now(UZ_TZ)))


POST_PLAN_RE = re.compile(r"^(.+?)\s*\|\s*(.+)$", re.DOTALL)


async def make_post_draft(message: Message, topic, target=None):
    wait_msg = await message.answer("⏳ Post tayyorlanmoqda, bro...")
    try:
        photo = message.photo[-1].file_id if message.photo else None
        text = await write_post(topic, photo, await download_photo(photo) if photo else None)
        await send_post_draft(message, text, topic, photo, target)
        await wait_msg.delete()
    except Exception as e:
        await wait_msg.edit_text(f"Xatolik yuz berdi, bro: {e}")


@dp.message(Command("post_reja"))
async def cmd_plan_post(message: Message, command: CommandObject):
    if message.from_user.id != ADMIN_ID:
        return
    now = datetime.now(UZ_TZ)
    m = POST_PLAN_RE.match((command.args or "").strip())
    try:
        target, topic = parse_reminder(f"{m.group(1)} {m.group(2)}" if m else "", now)
        if target <= now:
            raise ValueError("O'tib ketgan")
    except ValueError:
        await message.answer("Bro, vaqt va mavzuni | bilan ajratib yoz (vaqt kelajakda bo'lsin):\n"
                             "/post_reja 19:00 | MVP nima\n/post_reja 05.01 19:00 | MVP nima")
        return
    await make_post_draft(message, topic, target)


@dp.callback_query(F.data.startswith("plan:"))
async def on_plan_post(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("Ruxsat yo‘q!", show_alert=True)
        return
    draft_id = callback.data.split(":")[1]
    draft = kv_load(f"jarvis_draft_{draft_id}", None)
    posts = load_posts()
    if not draft or find_item(posts, draft_id):
        await callback.answer("Bu post allaqachon rejalashtirilgan yoki eskirgan, bro.", show_alert=True)
        return
    target = parse_dt(draft["time"])
    if target <= datetime.now(UZ_TZ):
        await callback.answer("Bu vaqt o'tib ketdi, bro. Hozir joyla yoki /post_reja bilan yangi vaqt yoz.", show_alert=True)
        return
    kv_save("jarvis_posts", posts + [{
        "id": draft_id, "time": draft["time"], "text": draft["text"], "photo": draft.get("photo")
    }])
    kv_set(f"jarvis_draft_{draft_id}", None, 60)
    await close_draft(callback.message, f"🗓 {fmt_dt(target)} da kanalga joylanadi. Ro'yxat: /postlar")
    await callback.answer("Rejalashtirildi!")


@dp.callback_query(F.data.startswith("pub:"))
async def on_publish_draft(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("Ruxsat yo‘q!", show_alert=True)
        return
    key = f"jarvis_draft_{callback.data.split(':')[1]}"
    draft = kv_load(key, None)
    if not draft:
        await callback.answer("Bu post allaqachon joylangan yoki eskirgan, bro.", show_alert=True)
        return
    # Tugma ikki marta bosilsa ham kanalga bir marta chiqishi uchun qoralama avval o'chiriladi
    kv_save(key, None, 60)
    try:
        await publish_post(draft)
    except Exception as e:
        kv_set(key, draft, DRAFT_TTL)
        await callback.answer(f"Xatolik: {e}"[:200], show_alert=True)
        return
    await close_draft(callback.message, "✅ Kanalga joylandi, bro!")
    await callback.answer("Kanalga joylandi!")


@dp.callback_query(F.data.startswith("redo:"))
async def on_redo_draft(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("Ruxsat yo‘q!", show_alert=True)
        return
    draft_id = callback.data.split(":")[1]
    draft = kv_load(f"jarvis_draft_{draft_id}", None)
    if not draft or not draft.get("topic"):
        await callback.answer("Bu post allaqachon joylangan yoki eskirgan, bro.", show_alert=True)
        return
    await callback.answer("Qayta yozyapman, bro...")
    try:
        photo = draft.get("photo")
        topic = f"{draft['topic']}\n(Oldingi variantdan boshqacha yoz. Oldingi variant: {draft['text']})"
        draft["text"] = await write_post(topic, photo, await download_photo(photo) if photo else None)
        kv_save(f"jarvis_draft_{draft_id}", draft, DRAFT_TTL)
        keyboard = draft_keyboard(draft_id, draft)
        if photo:
            await callback.message.edit_caption(caption=draft["text"], reply_markup=keyboard)
        else:
            await callback.message.edit_text(draft["text"], reply_markup=keyboard)
    except Exception as e:
        await callback.message.answer(f"Xatolik yuz berdi, bro: {e}")


@dp.callback_query(F.data == "cancel_draft")
async def on_cancel_draft(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("Ruxsat yo‘q!", show_alert=True)
        return
    await close_draft(callback.message, "❌ Bekor qilindi, bro.", keep_text=False)
    await callback.answer("Bekor qilindi")


@dp.callback_query(F.data.startswith("sched:"))
async def on_save_schedule(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("Ruxsat yo‘q!", show_alert=True)
        return
    key = f"jarvis_draft_{callback.data.split(':')[1]}"
    draft = kv_load(key, None)
    if not draft:
        await callback.answer("Bu jadval allaqachon saqlangan yoki eskirgan, bro.", show_alert=True)
        return
    schedule = {**kv_load("jarvis_schedule", {}), **draft["schedule"]}
    kv_save("jarvis_schedule", {d: v for d, v in schedule.items() if v})
    kv_set(key, None, 60)
    minutes = kv_get("jarvis_lesson_alert", DEFAULT_LESSON_ALERT)
    note = f"Har darsdan {minutes} daqiqa oldin eslataman." if minutes else "Dars eslatmasi o'chiq: /dars_eslatma 15"
    await close_draft(callback.message, f"✅ Jadval saqlandi, bro! {note}")
    await callback.answer("Saqlandi!")


@dp.message(Command("jadval_ochir"))
async def cmd_delete_schedule(message: Message, command: CommandObject):
    if message.from_user.id != ADMIN_ID:
        return
    day = (command.args or "").strip().capitalize()
    schedule = kv_load("jarvis_schedule", {})
    if day not in schedule:
        await message.answer("Bu kun jadvalda yo'q, bro. Misol: /jadval_ochir Dushanba")
        return
    lessons = schedule.pop(day)
    kv_save("jarvis_schedule", schedule)
    await message.answer(f"🗑 {day} jadvaldan o'chirildi, bro: {lessons}")


@dp.message(Command("dars_eslatma"))
async def cmd_lesson_alert(message: Message, command: CommandObject):
    if message.from_user.id != ADMIN_ID:
        return
    raw = (command.args or "").strip()
    if not raw.isdecimal() or int(raw) > 120:
        now_value = kv_load("jarvis_lesson_alert", DEFAULT_LESSON_ALERT)
        state = f"darsdan {now_value} daqiqa oldin" if now_value else "o'chiq"
        await message.answer(f"Dars eslatmasi hozir: {state}.\nO'zgartirish: /dars_eslatma 10 (120 gacha)\nO'chirish: /dars_eslatma 0")
        return
    kv_save("jarvis_lesson_alert", int(raw))
    await message.answer(f"✅ Har darsdan {int(raw)} daqiqa oldin eslataman, bro." if int(raw) else "🔕 Dars eslatmasi o'chirildi, bro.")


@dp.message(Command("zaxira"))
async def cmd_backup(message: Message):
    if message.from_user.id != ADMIN_ID:
        return
    await send_backup(datetime.now(UZ_TZ))


@dp.message(Command("tiklash"))
async def cmd_restore(message: Message):
    if message.from_user.id != ADMIN_ID:
        return
    doc = message.document or (message.reply_to_message.document if message.reply_to_message else None)
    if not doc:
        await message.answer("Bro, zaxira fayliga javob qilib /tiklash deb yoz.")
        return
    if (doc.file_size or 0) > 5 * 1024 * 1024:
        await message.answer("Fayl juda katta, bro. Bu zaxira faylga o'xshamaydi.")
        return
    file = await bot.get_file(doc.file_id)
    raw = (await bot.download_file(file.file_path)).read()
    try:
        data = check_backup(raw, datetime.now(UZ_TZ))
    except ValueError as e:
        await message.answer(str(e))
        return
    draft_id = new_id()
    kv_save(f"jarvis_draft_{draft_id}", {"file_id": doc.file_id}, 3600)
    await message.answer(
        f"♻️ Faylda shular bor:\n{backup_summary(data)}\n\n"
        "Tiklasang, shu bo'limlardagi hozirgi ma'lumot fayldagisi bilan almashadi. "
        "Oldin hozirgi holatning zaxirasini yuboraman.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="♻️ Tiklash", callback_data=f"restore:{draft_id}"),
            InlineKeyboardButton(text="❌ Bekor qilish", callback_data="cancel_draft")
        ]])
    )


@dp.callback_query(F.data.startswith("restore:"))
async def on_restore(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("Ruxsat yo‘q!", show_alert=True)
        return
    key = f"jarvis_draft_{callback.data.split(':')[1]}"
    draft = kv_load(key, None)
    if not draft:
        await callback.answer("Bu tugma ishlatilgan yoki eskirgan, bro. /tiklash ni qayta yoz.", show_alert=True)
        return
    now = datetime.now(UZ_TZ)
    file = await bot.get_file(draft["file_id"])
    data = check_backup((await bot.download_file(file.file_path)).read(), now)
    await send_backup(now, "💾 Tiklashdan oldingi holat")
    for k, v in data.items():
        kv_save(k, v)
    kv_set(key, None, 60)
    await close_draft(callback.message, "✅ Ma'lumotlar tiklandi, bro!")
    await callback.answer("Tiklandi!")


@dp.message(Command("postlar"))
async def cmd_list_posts(message: Message):
    if message.from_user.id != ADMIN_ID:
        return
    posts = load_posts()
    if not posts:
        await message.answer("Rejalashtirilgan post yo'q, bro. Misol: /post_reja 19:00 | MVP nima")
        return
    lines = [f"{n}. [{p['time']}] {'🖼 ' if p.get('photo') else ''}{p['text'].splitlines()[0][:80]}" for n, p in enumerate(posts, 1)]
    await answer_long(message, "🗓 REJADAGI POSTLAR:\n\n" + "\n".join(lines) + "\n\nBekor qilish: /post_ochir 1")


@dp.message(Command("post_ochir"))
async def cmd_delete_post(message: Message, command: CommandObject):
    if message.from_user.id != ADMIN_ID:
        return
    posts = load_posts()
    post = by_number(posts, command.args)
    if not post:
        await message.answer("Bunday raqamli post topilmadi, bro. /postlar dagi raqamni yoz: /post_ochir 1")
        return
    posts.remove(post)
    kv_save("jarvis_posts", posts)
    await message.answer(f"🗑 Post bekor qilindi: {post['text'].splitlines()[0][:80]}")


def post_prompt(topic, max_chars=1200):
    return (
        f"Telegram kanali uchun quyidagi mavzuda qisqa, qiziqarli va "
        f"professional post yozib ber:\nMavzu: {topic}\n\n"
        f"Talablar:\n"
        f"- O‘zbek tilida, jozibali sarlavha bilan boshlansin\n"
        f"- Maksimum {max_chars} belgi bo'lsin, qisqa abzaslar va emoji ishlatilsin\n"
        f"- Oxirida 3-4 ta mos heshteg bo‘lsin\n"
        f"- Ortiqcha kirish so‘zlarisiz faqat tayyor post matnining o‘zini yoz."
    )


@dp.message(Command("post"))
async def cmd_post(message: Message, command: CommandObject):
    if message.from_user.id != ADMIN_ID:
        await message.answer(f"Ruxsat yo‘q. Sizning ID: {message.from_user.id}")
        return

    if not command.args:
        await message.answer("Bro, post mavzusini yoz.\nMisol: /post Startaplarda MVP nima uchun muhim?\n"
                             "Rasmli post: rasm yuborib, izohiga shu buyruqni yoz.\nO'z matning tayyor bo'lsa: /post_matn")
        return
    await make_post_draft(message, command.args)


@dp.message(Command("post_matn"))
async def cmd_post_text(message: Message, command: CommandObject):
    if message.from_user.id != ADMIN_ID:
        return
    text = (command.args or "").strip()
    photo = message.photo[-1].file_id if message.photo else None
    if not text:
        await message.answer("Bro, tayyor matnni yoz, o'zgartirmay joylayman.\nMisol: /post_matn Ertaga jonli efir, 19:00 da!\n"
                             "Rasm bilan: rasm izohiga shu buyruqni yoz.")
        return
    if len(split_text(text, post_limit(photo))) > 1:
        await message.answer(f"Matn uzun, bro: {'rasmli ' if photo else ''}post {post_limit(photo)} belgidan oshmasin.")
        return
    await send_post_draft(message, text, photo=photo)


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
        remember_turn(message, f"/tarjima {command.args}", text)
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
        remember_turn(message, f"/qisqartir {command.args}", text)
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
        remember_turn(message, f"/kod {command.args}", text)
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
        remember_turn(message, f"/goya {command.args}", text)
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
        remember_turn(message, f"/tahlil {command.args}", text)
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
        remember_turn(message, f"/reja {command.args}", text)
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
            f"[Rasm yuborildi] {prompt}",
            image=types.Part.from_bytes(data=img_bytes, mime_type="image/jpeg")
        )
    except Exception as e:
        await message.answer(f"Rasmni o'qishda xatolik: {e}")
    finally:
        if os.path.exists(photo_path):
            os.remove(photo_path)


MAX_DOCUMENT_BYTES = 15 * 1024 * 1024
TEXT_EXTENSIONS = (".txt", ".md", ".csv", ".json", ".py", ".js", ".ts", ".html", ".css", ".xml", ".log", ".sql", ".yml", ".yaml")


@dp.message(F.document, flags={"ai": True})
async def handle_document(message: Message):
    doc = message.document
    name = doc.file_name or "fayl"
    is_pdf = doc.mime_type == "application/pdf" or name.lower().endswith(".pdf")
    if not is_pdf and not name.lower().endswith(TEXT_EXTENSIONS) and not (doc.mime_type or "").startswith("text/"):
        await message.answer("Bu turdagi faylni o'qiy olmayman, bro. PDF yoki matnli fayl yubor (Word bo'lsa, PDF qilib saqla).")
        return
    if (doc.file_size or 0) > MAX_DOCUMENT_BYTES:
        await message.answer("Fayl juda katta, bro. 15 MB gacha bo'lsin.")
        return
    try:
        file = await bot.get_file(doc.file_id)
        data = (await bot.download_file(file.file_path)).read()
        if is_pdf:
            part = types.Part.from_bytes(data=data, mime_type="application/pdf")
        else:
            part = types.Part.from_text(text=f"Fayl: {name}\n\n" + data.decode("utf-8", errors="replace")[:200000])
        prompt = message.caption or "Ushbu faylning asosiy mazmunini o'zbek tilida qisqa va aniq tushuntirib ber."
        await chat_ai(message, [part, types.Part.from_text(text=prompt)], f"[Fayl yuborildi: {name}] {prompt}", use_tools=False)
    except Exception as e:
        await message.answer(f"Faylni o'qishda xatolik: {e}")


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
    sent_count = 0
    errors = 0
    for job in (send_due_reminders, send_lesson_alerts, publish_due_posts, send_daily_messages, send_weekly_backup):
        try:
            sent_count += await job(now_uz)
        except Exception as e:
            # Bitta ish xato bersa ham qolganlari bajariladi
            errors += 1
            print(f"cron {job.__name__}: {type(e).__name__}: {e}")

    return {
        "ok": errors == 0,
        "kv_connected": bool(KV_URL and KV_TOKEN),
        "checked_at": now_uz.strftime("%Y-%m-%d %H:%M"),
        "sent": sent_count
    }


async def send_due_reminders(now):
    sent = 0
    for r in load_reminders():
        target = parse_dt(r["time"])
        due = now >= target
        early = passed_before(r.get("before", []), target, now)
        if not due and not set(early) - set(r.get("before_sent", [])):
            continue
        try:
            if due:
                msg = await bot.send_message(
                    chat_id=ADMIN_ID,
                    text=f"🔔 ESLATMA, BRO!\n\n📌 {r['text']}\n🕒 Belgilangan vaqt: {r['time']}",
                    reply_markup=reminder_keyboard()
                )
                kv_set(f"jarvis_fired_{msg.message_id}", {"time": r["time"], "text": r["text"]}, FIRED_TTL)
            else:
                await bot.send_message(
                    chat_id=ADMIN_ID,
                    text=f"⏳ TEZ ORADA, BRO! {fmt_minutes(min(early))} qoldi\n\n📌 {r['text']}\n🕒 {fmt_dt(target)}"
                )
        except Exception as e:
            print(f"reminder {r['id']}: {type(e).__name__}: {e}")
            continue
        sent += 1
        # Yuborish paytida foydalanuvchi ro'yxatni o'zgartirgan bo'lishi mumkin, shuning uchun qayta o'qiymiz
        fresh = load_reminders()
        item = find_item(fresh, r["id"])
        if not item or item["time"] != r["time"]:
            continue
        if not due:
            item["before_sent"] = early
        elif item.get("repeat"):
            nxt = next_time(target, item["repeat"], item.get("day", target.day), now)
            item["time"] = nxt.strftime("%Y-%m-%d %H:%M")
            item["before_sent"] = passed_before(item.get("before", []), nxt, now)
        else:
            fresh.remove(item)
        kv_save("jarvis_reminders", fresh)
    return sent


async def send_lesson_alerts(now):
    lessons = parse_lessons(kv_load("jarvis_schedule", {}).get(DAYS_UZ[now.weekday()]))
    minute_now = now.hour * 60 + now.minute
    # Kerak bo'lmaganda bazaga ortiqcha so'rov ketmasligi uchun avval yaqin dars bor-yo'qligi qaraladi
    if not any(0 < start - minute_now <= 120 for start, _, _ in lessons):
        return 0
    minutes = kv_load("jarvis_lesson_alert", DEFAULT_LESSON_ALERT)
    due = [x for x in lessons if 0 < x[0] - minute_now <= minutes]
    if not due:
        return 0
    key = f"jarvis_lessons_sent_{now:%Y-%m-%d}"
    done = kv_load(key, [])
    sent = 0
    for start, clock, name in due:
        mark = f"{clock} {name}"
        if mark in done:
            continue
        await bot.send_message(chat_id=ADMIN_ID, text=f"📚 {start - minute_now} daqiqadan keyin dars, bro!\n\n📌 {clock} — {name}")
        done.append(mark)
        kv_save(key, done, 172800)
        sent += 1
    return sent


async def send_weekly_backup(now):
    """Har yakshanba 20:00 dan keyin zaxira nusxani adminga yuboradi."""
    today = now.strftime("%Y-%m-%d")
    if now.weekday() != 6 or now.hour != 20 or kv_load("jarvis_last_backup_date", "") == today:
        return 0
    await send_backup(now, "💾 Haftalik zaxira nusxa")
    kv_save("jarvis_last_backup_date", today)
    return 1


async def publish_due_posts(now):
    posts = load_posts()
    due = [p for p in posts if parse_dt(p["time"]) <= now]
    if not due:
        return 0
    # Kanalga ikki marta chiqmasligi uchun avval ro'yxatdan olinadi
    kv_save("jarvis_posts", [p for p in posts if p not in due])
    sent = 0
    for p in due:
        try:
            await publish_post(p)
            note = f"✅ Rejadagi post kanalga joylandi: {p['text'].splitlines()[0][:80]}"
            sent += 1
        except Exception as e:
            note = f"❌ Rejadagi post joylanmadi: {e}\n\n{p['text']}"
        for part in split_text(note):
            await bot.send_message(chat_id=ADMIN_ID, text=part)
    return sent


def day_summary(now):
    day_name = DAYS_UZ[now.weekday()]
    today = now.strftime("%Y-%m-%d")
    blocks = [f"📅 {day_name}, {now:%d.%m.%Y}"]
    lessons = kv_get("jarvis_schedule", {}).get(day_name)
    if lessons:
        blocks.append(f"📚 Darslar:\n{lessons}")
    reminders = sorted((r for r in kv_get("jarvis_reminders", []) if not r.get("sent") and r["time"].startswith(today)),
                       key=lambda r: r["time"])
    if reminders:
        blocks.append("⏰ Bugungi eslatmalar:\n" + "\n".join(f"• {r['time'][11:]} — {r['text']}" for r in reminders))
    tasks = open_tasks(kv_get("jarvis_tasks", []))
    if tasks:
        blocks.append("📋 Ochiq vazifalar:\n" + "\n".join(f"• {t['text']}" for t in tasks[:10]))
    blocks += [x for x in (weather_text(), rates_text()) if x]
    return "\n\n".join(blocks)


async def send_daily_messages(now):
    today = now.strftime("%Y-%m-%d")
    if now.hour == 7 and kv_load("jarvis_last_sched_date", "") != today:
        text = "🌅 Xayrli tong, bro!\n\n" + day_summary(now)
        if now.day == 1:
            previous = kv_get(expense_key(now - timedelta(days=1)), [])
            if previous:
                text += "\n\n" + expense_report(previous, "O'TGAN OY JAMI")
        for part in split_text(text):
            await bot.send_message(chat_id=ADMIN_ID, text=part)
        kv_save("jarvis_last_sched_date", today)
        return 1
    if now.hour == 21 and kv_load("jarvis_last_evening_date", "") != today:
        tasks = load_tasks()
        finished = [t for t in tasks if t.get("done") == today]
        remaining = open_tasks(tasks)
        if finished or remaining:
            lines = [f"🌙 Kun yakuni, bro!\n\n✅ Bajarildi: {len(finished)}"]
            lines += [f"• {t['text']}" for t in finished]
            lines.append(f"\n📋 Qoldi: {len(remaining)}")
            lines += [f"• {t['text']}" for t in remaining]
            for part in split_text("\n".join(lines)):
                await bot.send_message(chat_id=ADMIN_ID, text=part)
        kv_save("jarvis_last_evening_date", today)
        # Oldingi kunlarda bajarilgan vazifalar endi kerak emas
        fresh = load_tasks()
        kept = [t for t in fresh if not t.get("done") or t["done"] == today]
        if len(kept) != len(fresh):
            kv_save("jarvis_tasks", kept)
        return 1 if finished or remaining else 0
    return 0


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
    ok = await bot.set_webhook(info.url, secret_token=WEBHOOK_SECRET, allowed_updates=["message", "callback_query"])
    public = [BotCommand(command=c, description=t) for c, t in PUBLIC_COMMANDS]
    await bot.set_my_commands(public)
    try:
        await bot.set_my_commands(
            [BotCommand(command=c, description=t) for c, t in ADMIN_COMMANDS] + public,
            scope=BotCommandScopeChat(chat_id=ADMIN_ID)
        )
    except Exception as e:
        print(f"admin commands: {e}")
    return {"ok": ok}


@app.get("/")
async def home():
    return {
        "status": "J.A.R.V.I.S. (Gemini) Vercel serverida ishlamoqda",
        "kv_connected": bool(KV_URL and KV_TOKEN)
    }
