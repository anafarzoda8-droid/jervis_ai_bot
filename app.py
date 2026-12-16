import os
import json
import tempfile
import requests
from datetime import datetime, timezone, timedelta
from fastapi import FastAPI, Request
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command, CommandObject
from aiogram.types import Message, Update, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from google import genai
from google.genai import types

app = FastAPI()

app = FastAPI()

BOT_TOKEN = os.environ.get("BOT_TOKEN")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
ADMIN_ID = int(os.environ.get("ADMIN_ID") or os.environ.get("Admin_Id") or 7562010224)
CHANNEL_ID = os.environ.get("CHANNEL_ID")

KV_URL = os.environ.get("KV_REST_API_URL")
KV_TOKEN = os.environ.get("KV_REST_API_TOKEN")

UZ_TZ = timezone(timedelta(hours=5))

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()
ai_client = genai.Client(api_key=GEMINI_API_KEY)

SYSTEM_PROMPT = (
    "Sen J.A.R.V.I.S. — aqlli va tezkor sun'iy intellekt yordamchisan. "
    "Foydalanuvchiga 'janob' deb murojaat qil, javoblaringni o'zbek tilida, "
    "aniq, professional va tushunarli ber."
)

HELP_TEXT = (
    "🤖 J.A.R.V.I.S. Tizimi Buyruqlari, janob:\n\n"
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
            timeout=
