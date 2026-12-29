import asyncio
import asyncpg
import time
import os
import json
import base64
import html
import hmac
import hashlib
from urllib.parse import parse_qsl
from datetime import datetime
from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command, CommandObject
from aiogram.types import (
    Message, InlineKeyboardMarkup, InlineKeyboardButton,
    CallbackQuery, WebAppInfo, LinkPreviewOptions, ChatMemberUpdated
)
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup

BOT_TOKEN = os.getenv("BOT_TOKEN", "8707730826:AAGWTFjqVx7x47JLTp8oQdghzxCqI87UgdE")
SUPER_ADMIN_ID = int(os.getenv("SUPER_ADMIN_ID", "1932161126"))

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://neondb_owner:npg_jXBYdNn58Kqc@ep-summer-cloud-b4hfhejx-pooler.c-6.us-east-2.aws.neon.tech/neondb?sslmode=require"
)

# قيم ابتدائية تُستخدم فقط لتهيئة الجدول إذا كان فارغاً؛ التحكم الفعلي من لوحة الأدمن
INITIAL_MANDATORY_CHANNEL = os.getenv("MANDATORY_CHANNEL", "@LOK_DI")
INITIAL_MANDATORY_CHANNEL_LINK = os.getenv("MANDATORY_CHANNEL_LINK", "https://t.me/LOK_DI")

# قناة إثباتات السحب الثابتة (نص فقط بدون صورة)
PROOFS_CHANNEL = os.getenv("PROOFS_CHANNEL_ID", "@OLK_chbot")

# إعدادات إعلانات Adsgram
ADSGRAM_BLOCK_ID = os.getenv("ADSGRAM_BLOCK_ID", "YOUR_BLOCK_ID")
AD_REWARD_OLK = float(os.getenv("AD_REWARD_OLK", "15.0"))
AD_COOLDOWN_SEC = int(os.getenv("AD_COOLDOWN_SEC", "60"))

# تخزين مؤقت لفحص الاشتراك الإجباري لتفادي Flood Control
SUB_CACHE_TTL = int(os.getenv("SUB_CACHE_TTL", "120"))
_sub_cache: dict[tuple[int, str], tuple[bool, float]] = {}

PROJECT_TON_WALLET = "UQCPP2tjnAodTy0eCS-LDGzeG6ss5fTmpMICSk1fiQ_peYKi"

CONVERSION_RATE = 13000
DEFAULT_MIN_WITHDRAW_TON = 0.05
DEFAULT_REFERRAL_REWARD = 60.0
SIGNUP_BONUS = 0.0
DEFAULT_SPEED = 0.21
ADMIN_MAX_TASK_REWARD = 70.0

VALID_PLANS_TON = {
    0.1: 0.18,
    0.5: 0.89,
    1.0: 1.78,
    2.5: 4.46,
    5.0: 8.91,
    10.0: 17.82
}

VALID_PLANS_OLK = {
    1000.0: 0.18,
    5000.0: 0.89,
    10000.0: 1.78,
    25000.0: 4.46,
    50000.0: 8.91,
    100000.0: 17.82
}

WELCOME_IMAGE_URL = "https://i.ibb.co/vzR0j4m/olk-bot-logo.jpg"
WEBAPP_URL = os.getenv("WEBAPP_URL", "https://olka-bot-service.onrender.com")

db_pool = None
admin_withdrawal_messages = {}

def validate_telegram_data(init_data: str) -> dict | None:
    if not init_data:
        return None
    try:
        parsed_data = dict(parse_qsl(init_data))
        if "hash" not in parsed_data:
            return None
        received_hash = parsed_data.pop("hash")

        data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(parsed_data.items()))
        secret_key = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
        calculated_hash = hmac.new(secret_key, data_check_string.encode(), hashlib.sha256).hexdigest()

        if calculated_hash == received_hash:
            user_obj = json.loads(parsed_data.get("user", "{}"))
            return user_obj
        return None
    except Exception:
        return None

def raw_to_user_friendly(raw_addr: str) -> str:
    if not raw_addr or not str(raw_addr).startswith("0:"):
        return str(raw_addr) if raw_addr else ""
    try:
        wc_str, hex_str = raw_addr.split(":", 1)
        wc = int(wc_str)
        account_id = bytes.fromhex(hex_str)
        tag = 0x51
        data = bytes([tag, wc & 0xFF]) + account_id

        poly = 0x1021
        crc = 0
        for b in data:
            crc ^= (b << 8)
            for _ in range(8):
                if crc & 0x8000:
                    crc = ((crc << 1) ^ poly) & 0xFFFF
                else:
                    crc = (crc << 1) & 0xFFFF
        full_data = data + crc.to_bytes(2, byteorder='big')
        return base64.urlsafe_b64encode(full_data).decode('utf-8')
    except Exception:
        return raw_addr

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

class AdminBroadcast(StatesGroup):
    waiting_for_message = State()

class AddTaskStates(StatesGroup):
    waiting_for_title = State()
    waiting_for_channel_id = State()
    waiting_for_link = State()
    waiting_for_reward = State()
    waiting_for_max_users = State()

class AddGroupTaskStates(StatesGroup):
    waiting_for_title = State()
    waiting_for_group_id = State()
    waiting_for_link = State()
    waiting_for_reward = State()
    waiting_for_max_users = State()

class AddBotTaskStates(StatesGroup):
    waiting_for_title = State()
    waiting_for_link = State()
    waiting_for_reward = State()
    waiting_for_max_users = State()

class AddAdminStates(StatesGroup):
    waiting_for_id = State()

class UnbanStates(StatesGroup):
    waiting_for_target = State()

class BanStates(StatesGroup):
    waiting_for_target = State()
    waiting_for_reason = State()

class CreatePromoStates(StatesGroup):
    waiting_for_code = State()
    waiting_for_reward = State()
    waiting_for_max_uses = State()

class EditTaskStates(StatesGroup):
    waiting_for_reward = State()
    waiting_for_max_users = State()

class AdminEconomyStates(StatesGroup):
    waiting_referral_reward = State()
    waiting_min_withdraw = State()

class ForceChannelStates(StatesGroup):
    waiting_for_chat_id = State()
    waiting_for_link = State()

MINI_APP_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="ar" dir="rtl" id="html-root">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">
  <title>OLK VIP Cyber Mining Engine</title>
  <script src="https://telegram.org/js/telegram-web-app.js"></script>
  <script src="https://unpkg.com/@tonconnect/ui@latest/dist/tonconnect-ui.min.js"></script>
  <script src="https://sad.adsgram.ai/js/sad.min.js"></script>
  <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.4.0/css/all.min.css">
  <style>
    :root {
      --bg-dark: #070e18;
      --card-blue: #0d1e36;
      --card-blue-light: #132a4d;
      --card-border: #1e3d6b;
      --cyan-neon: #00e5ff;
      --cyan-glow: rgba(0, 229, 255, 0.4);
      --gold-neon: #f59e0b;
      --green-neon: #10b981;
      --text-muted: #94a9c9;
    }
    * {
      box-sizing: border-box;
      user-select: none;
      -webkit-user-select: none;
      touch-action: manipulation;
      margin: 0;
      padding: 0;
      font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif;
    }
    html, body {
      background-color: var(--bg-dark);
      color: #ffffff;
      min-height: 100vh;
      overflow-x: hidden;
    }
    .main-scroll-view {
      padding: 12px 14px 110px 14px;
      display: flex;
      flex-direction: column;
      align-items: center;
      width: 100%;
      max-width: 480px;
      margin: 0 auto;
    }
    .top-header {
      width: 100%;
      display: flex;
      justify-content: space-between;
      align-items: center;
      margin-bottom: 12px;
    }
    .brand-tag {
      display: flex;
      align-items: center;
      gap: 6px;
      font-size: 12px;
      font-weight: 800;
      color: var(--cyan-neon);
      background: #0f2744;
      border: 1px solid var(--card-border);
      padding: 5px 12px;
      border-radius: 12px;
    }
    .lang-toggle-btn {
      background: #0f2744;
      border: 1px solid var(--card-border);
      color: var(--gold-neon);
      font-weight: 800;
      font-size: 11px;
      padding: 5px 10px;
      border-radius: 10px;
      cursor: pointer;
    }
    .pulse-dot {
      width: 8px;
      height: 8px;
      border-radius: 50%;
      background: var(--green-neon);
      box-shadow: 0 0 8px var(--green-neon);
      animation: pulse 1.8s infinite;
    }
    @keyframes pulse { 0% { opacity: 0.4; } 50% { opacity: 1; } 100% { opacity: 0.4; } }
    .wallet-hero-glass {
      width: 100%;
      background: linear-gradient(145deg, #102648, #0a182e);
      border: 1.5px solid #255393;
      box-shadow: 0 10px 25px rgba(0, 0, 0, 0.6);
      border-radius: 20px;
      padding: 14px 16px;
      margin-bottom: 14px;
      cursor: pointer;
      display: flex;
      justify-content: space-between;
      align-items: center;
    }
    .wallet-hero-left { display: flex; align-items: center; gap: 12px; }
    .wallet-icon-hexagon {
      width: 44px; height: 44px;
      background: linear-gradient(135deg, #0284c7, #0369a1);
      border: 1px solid #38bdf8;
      border-radius: 14px;
      display: flex; align-items: center; justify-content: center;
      font-size: 20px; color: #fff;
    }
    .wallet-text-group { display: flex; flex-direction: column; }
    .wallet-title { font-size: 13px; font-weight: 800; color: #f8fafc; }
    .wallet-subtitle { font-size: 11px; color: var(--text-muted); direction: ltr; text-align: right; }
    .wallet-badge-btn {
      background: #0f2d57;
      border: 1px solid var(--cyan-neon);
      color: var(--cyan-neon);
      font-size: 11px; font-weight: 800;
      padding: 6px 14px; border-radius: 20px;
    }
    .wallet-badge-btn.connected {
      background: #064e3b;
      border-color: var(--green-neon);
      color: #34d399;
    }
    .overview-grid {
      width: 100%;
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 10px;
      margin-bottom: 14px;
    }
    .overview-card {
      background: var(--card-blue);
      border: 1px solid var(--card-border);
      border-radius: 16px;
      padding: 14px;
      display: flex; flex-direction: column; gap: 4px;
    }
    .overview-label {
      font-size: 11px; color: var(--text-muted);
      display: flex; align-items: center; gap: 6px;
    }
    .overview-value { font-size: 18px; font-weight: 900; direction: ltr; text-align: left; }
    .mining-stage-card {
      width: 100%;
      background: linear-gradient(180deg, #0f2444 0%, #09172c 100%);
      border: 1.5px solid var(--card-border);
      border-radius: 24px;
      padding: 20px 14px;
      display: flex; flex-direction: column; align-items: center;
      box-shadow: 0 10px 30px rgba(0, 0, 0, 0.7);
    }
    .status-pill {
      display: flex; align-items: center; gap: 8px;
      background: #081426; border: 1px solid var(--card-border);
      border-radius: 20px; padding: 5px 14px;
      font-size: 11px; font-weight: 700; color: #94a3b8;
    }
    .status-dot { width: 7px; height: 7px; border-radius: 50%; background: #64748b; }
    .status-dot.active { background: var(--green-neon); box-shadow: 0 0 8px var(--green-neon); }
    .unclaimed-label { font-size: 12px; color: var(--text-muted); margin-top: 14px; font-weight: 700; }
    .unclaimed-display {
      font-size: 34px; font-weight: 900; color: #fff; margin-top: 2px;
      display: flex; align-items: center; gap: 6px;
    }
    .unclaimed-display span { font-size: 18px; color: var(--gold-neon); }
    .cyber-timer-box {
      margin-top: 8px; display: flex; align-items: center; gap: 8px;
      background: #07172e; border: 1px solid var(--cyan-neon);
      border-radius: 12px; padding: 6px 16px;
      font-size: 13px; color: var(--cyan-neon); font-weight: 800; direction: ltr;
    }
    .progress-bar-track {
      width: 100%; height: 9px; background: #061122;
      border-radius: 10px; margin-top: 16px; overflow: hidden;
      border: 1px solid var(--card-border);
    }
    .progress-bar-fill {
      height: 100%; width: 0%;
      background: linear-gradient(90deg, #0284c7, var(--cyan-neon));
      border-radius: 10px; transition: width 0.3s ease;
    }
    .central-rig-emblem {
      margin: 18px 0 14px 0; width: 130px; height: 130px; border-radius: 50%;
      background: radial-gradient(circle, #122d54 0%, #081526 80%);
      border: 2px solid var(--cyan-neon);
      box-shadow: 0 0 25px rgba(0, 229, 255, 0.25);
      display: flex; flex-direction: column; align-items: center; justify-content: center;
    }
    .central-rig-emblem i { font-size: 44px; color: var(--cyan-neon); }
    .speed-badge { font-size: 12px; font-weight: 800; color: #cbd5e1; margin-top: 4px; direction: ltr; }
    .btn-main-action {
      width: 100%; background: linear-gradient(135deg, #0284c7, #0ea5e9);
      border: none; color: #fff; font-weight: 900;
      padding: 14px; border-radius: 16px; font-size: 14px;
      cursor: pointer; display: flex; align-items: center; justify-content: center;
      gap: 8px; margin-top: 10px;
    }
    .btn-main-action.claim-state { background: linear-gradient(135deg, #f59e0b, #d97706); color: #000; }
    .btn-main-action.ad-state { background: linear-gradient(135deg, #059669, #10b981); color: #fff; }
    .btn-main-action:disabled { background: #1e293b; color: #64748b; cursor: not-allowed; }

    .cyber-promo-capsule {
      width: 100%;
      margin-top: 14px;
      background: linear-gradient(135deg, rgba(13, 30, 54, 0.9) 0%, rgba(7, 20, 38, 0.95) 100%);
      border: 1px solid rgba(0, 229, 255, 0.25);
      border-radius: 18px;
      padding: 12px 14px;
      box-shadow: 0 8px 24px rgba(0, 0, 0, 0.5), inset 0 1px 0 rgba(255, 255, 255, 0.05);
      display: flex;
      flex-direction: column;
      gap: 8px;
    }
    .cyber-promo-label {
      font-size: 11px;
      font-weight: 900;
      letter-spacing: 1.5px;
      color: var(--cyan-neon);
      text-transform: uppercase;
      display: flex;
      align-items: center;
      justify-content: space-between;
    }
    .cyber-promo-input-group {
      display: flex;
      align-items: center;
      background: #040913;
      border: 1.2px solid #1a3557;
      border-radius: 14px;
      padding: 3px 4px 3px 12px;
      transition: all 0.25s ease;
    }
    .cyber-promo-input-group:focus-within {
      border-color: var(--cyan-neon);
      box-shadow: 0 0 12px rgba(0, 229, 255, 0.35);
    }
    .cyber-promo-input {
      flex: 1;
      background: transparent;
      border: none;
      outline: none;
      color: #ffffff;
      font-size: 13px;
      font-weight: 800;
      letter-spacing: 1px;
      text-transform: uppercase;
      direction: ltr;
      text-align: left;
    }
    .cyber-promo-btn {
      background: linear-gradient(135deg, #0284c7, #00e5ff);
      color: #031022;
      border: none;
      outline: none;
      padding: 10px 18px;
      border-radius: 11px;
      font-size: 11px;
      font-weight: 900;
      letter-spacing: 0.8px;
      cursor: pointer;
      text-transform: uppercase;
      transition: transform 0.15s ease, opacity 0.15s ease;
      white-space: nowrap;
    }
    .cyber-promo-btn:active {
      transform: scale(0.96);
      opacity: 0.9;
    }

    .page-tab { display: none; width: 100%; flex-direction: column; align-items: center; }
    .page-tab.active { display: flex; }
    .card-panel {
      width: 100%; background: var(--card-blue);
      border: 1.5px solid var(--card-border);
      border-radius: 20px; padding: 16px; margin-bottom: 12px;
      display: flex; flex-direction: column; gap: 12px;
    }
    .plan-card {
      background: var(--card-blue-light); border: 1px solid var(--card-border);
      border-radius: 16px; padding: 14px;
      display: flex; justify-content: space-between; align-items: center;
      gap: 8px;
    }
    .plan-info-title { font-size: 13px; font-weight: 800; color: #fff; }
    .plan-info-sub { font-size: 11px; color: var(--green-neon); margin-top: 2px; direction: ltr; text-align: right; }
    .plan-buy-buttons { display: flex; gap: 6px; align-items: center; }
    .btn-buy-plan {
      background: linear-gradient(135deg, #0284c7, #0ea5e9);
      border: none; color: #fff; font-weight: 800; font-size: 11px;
      padding: 8px 10px; border-radius: 10px; cursor: pointer;
      white-space: nowrap;
    }
    .btn-buy-olk {
      background: linear-gradient(135deg, #f59e0b, #d97706);
      border: none; color: #000; font-weight: 800; font-size: 11px;
      padding: 8px 10px; border-radius: 10px; cursor: pointer;
      white-space: nowrap;
    }
    .convert-input-box {
      background: #081324; border: 1px solid var(--card-border);
      border-radius: 12px; padding: 10px 12px;
      display: flex; align-items: center; gap: 8px;
    }
    .convert-input {
      flex: 1; background: transparent; border: none; outline: none;
      color: #fff; font-size: 14px; font-weight: 800; direction: ltr; text-align: left;
    }
    .tasks-horizontal-nav {
      display: flex; width: 100%; gap: 6px; margin-bottom: 12px;
      background: #091527; padding: 5px; border-radius: 14px;
      border: 1px solid var(--card-border);
    }
    .tasks-subtab-btn {
      flex: 1; padding: 9px 0; border: none; border-radius: 10px;
      background: transparent; color: #94a3b8; font-size: 12px;
      font-weight: 800; cursor: pointer; display: flex; align-items: center;
      justify-content: center; gap: 6px; transition: all 0.2s ease;
    }
    .tasks-subtab-btn.active {
      background: linear-gradient(135deg, #0284c7, #0369a1);
      color: #ffffff; box-shadow: 0 4px 12px rgba(2, 132, 199, 0.4);
    }
    .tasks-view-content { display: none; width: 100%; flex-direction: column; gap: 8px; }
    .tasks-view-content.active { display: flex; }

    .bottom-bar {
      position: fixed; bottom: 0; left: 0; right: 0; height: 68px;
      background: #081426; border-top: 2px solid var(--card-border);
      display: flex; justify-content: space-around; align-items: center;
      z-index: 1000; padding: 0 8px;
    }
    .nav-btn {
      display: flex; flex-direction: column; align-items: center;
      gap: 4px; color: #64748b; cursor: pointer; font-size: 11px;
      font-weight: 700; flex: 1;
    }
    .nav-btn i { font-size: 18px; }
    .nav-btn.active { color: var(--cyan-neon); }
    .nav-btn.active i { color: var(--cyan-neon); }

    #banned-overlay, #channel-lock-overlay, #browser-block-overlay, #maintenance-overlay {
      display: none; position: fixed; top: 0; left: 0; right: 0; bottom: 0;
      background: #060e1a; z-index: 99999; flex-direction: column;
      align-items: center; justify-content: center; padding: 24px; text-align: center;
    }

    .maintenance-box {
      background: linear-gradient(145deg, #0f2444, #081324);
      border: 1.5px solid var(--cyan-neon);
      box-shadow: 0 0 35px rgba(0, 229, 255, 0.25);
      border-radius: 26px;
      padding: 30px 22px;
      max-width: 380px;
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 14px;
    }
    .maintenance-icon-glow {
      width: 80px;
      height: 80px;
      border-radius: 50%;
      background: radial-gradient(circle, rgba(0, 229, 255, 0.2) 0%, transparent 70%);
      display: flex;
      align-items: center;
      justify-content: center;
      font-size: 38px;
      color: var(--cyan-neon);
      border: 1.5px solid var(--cyan-neon);
      animation: pulse 2s infinite;
    }
  </style>
</head>
<body>

  <div id="maintenance-overlay">
    <div class="maintenance-box">
      <div class="maintenance-icon-glow">
        <i class="fa-solid fa-wrench"></i>
      </div>
      <h2 style="color:#ffffff; font-size:18px; font-weight:900; letter-spacing:0.5px;">🛠️ المنظومة قيد الصيانة</h2>
      <p style="font-size:12.5px; color:#cbd5e1; line-height:1.7;">
        نعمل حالياً على ترقية خوادم التعدين وتحسين كفاءة المنظومة.
        <br>
        سيعود البوت للعمل بكامل ميزاته فور اكتمال التحديثات، شكراً لتفهمكم.
      </p>
      <div style="background:#040913; border:1px solid #1e3d6b; border-radius:12px; padding:8px 16px; font-size:11px; color:var(--gold-neon); font-weight:800; display:flex; align-items:center; gap:8px;">
        <div class="pulse-dot"></div> جاري التحديث السحابي ⚡
      </div>
      <button class="btn-main-action" style="margin-top:8px; max-width:240px; font-size:12px;" onclick="loadData()">
        <i class="fa-solid fa-rotate"></i> إعادة المحاولة
      </button>
    </div>
  </div>

  <div id="browser-block-overlay">
    <i class="fa-solid fa-mobile-screen-button" style="font-size:65px; color:#ef4444; margin-bottom:16px;"></i>
    <h2 style="color:#ef4444; margin-bottom:8px;">📱 الهواتف فقط!</h2>
    <p style="font-size:13px; color:#cbd5e1; line-height:1.6; max-width:320px;">
      محطة التعدين مخصصة للهواتف الذكية فقط للحماية من التعدد.
      <br><br>
      <strong>يمنع استخدام Telegram Web أو المتصفح.</strong>
      <br>
      يرجى فتح البوت من تطبيق Telegram الرسمي على هاتفك (Android / iOS).
    </p>
    <button class="btn-main-action" style="max-width:240px; margin-top:16px;" onclick="window.location.href='https://t.me/OlkaVip_bot'">العودة لتطبيق تيليجرام</button>
  </div>

  <div id="banned-overlay">
    <i class="fa-solid fa-ban" style="font-size:60px; color:#ef4444; margin-bottom:16px;"></i>
    <h2 style="color:#ef4444; margin-bottom:8px;" id="t-banned-title">⛔ تم حظر هذا الحساب!</h2>
    <p id="ban-reason-text" style="font-size:13px; color:#cbd5e1; line-height:1.6;">تم اكتشاف مخالفة لقوانين المنظومة.</p>
  </div>

  <div id="channel-lock-overlay">
    <i class="fa-brands fa-telegram" style="font-size:65px; color:var(--cyan-neon); margin-bottom:16px;"></i>
    <h2 style="color:#ffffff; margin-bottom:8px;" id="t-lock-title">📢 خطوة أخيرة للتفعيل!</h2>
    <p style="font-size:13px; color:#cbd5e1; line-height:1.6; margin-bottom:12px;" id="t-lock-desc">
      لتفعيل محطة التعدين السحابية، يجب الانضمام إلى القناة الإجبارية:
    </p>
    <div id="force-channels-list" style="display:flex; flex-direction:column; gap:8px; width:100%; max-width:280px; margin-bottom:8px;"></div>
    <div style="display:flex; flex-direction:column; gap:8px; width:100%; max-width:280px;">
      <button class="btn-main-action claim-state" style="margin-top:6px;" onclick="loadData()" id="t-lock-verify">تحقق وتفعيل الآن</button>
    </div>
  </div>

  <div class="main-scroll-view">
    <div class="top-header">
      <div class="brand-tag"><div class="pulse-dot"></div> OLK VIP PROTOCOL</div>
      <button class="lang-toggle-btn" onclick="toggleLanguage()"><i class="fa-solid fa-globe"></i> <span id="lang-btn-text">EN</span></button>
    </div>

    <div class="wallet-hero-glass" onclick="handleWalletClick()">
      <div class="wallet-hero-left">
        <div class="wallet-icon-hexagon"><i class="fa-solid fa-wallet"></i></div>
        <div class="wallet-text-group">
          <span class="wallet-title">TON Web3 Wallet</span>
          <span class="wallet-subtitle" id="wallet-addr-text">اضغط لربط المحفظة مباشرة</span>
        </div>
      </div>
      <div class="wallet-badge-btn" id="wallet-badge-btn">اتصال</div>
    </div>

    <div class="overview-grid">
      <div class="overview-card">
        <div class="overview-label"><i class="fa-solid fa-coins" style="color:var(--gold-neon);"></i> <span id="t-folk-bal-lbl">رصيد OLK الأساسي:</span></div>
        <div class="overview-value" style="color:var(--gold-neon);" id="olk-bal-val">0.00 OLK</div>
      </div>
      <div class="overview-card">
        <div class="overview-label"><i class="fa-solid fa-gem" style="color:var(--cyan-neon);"></i> <span id="t-ton-bal-lbl">رصيد TON (Gram):</span></div>
        <div class="overview-value" style="color:var(--cyan-neon);" id="ton-bal-val">0.0000 TON</div>
      </div>
    </div>

    <div class="page-tab active" id="tab-mining">
      <div class="mining-stage-card">
        <div class="status-pill">
          <div class="status-dot" id="mining-status-dot"></div>
          <span id="mining-status-text">جاهز لبدء الجلسة</span>
        </div>

        <div class="unclaimed-label" id="t-mining-earnings-lbl">أرباح جلسة التعدين الحالية:</div>
        <div class="unclaimed-display">
          <span>OLK</span>
          <div id="unclaimed-counter">0.000000</div>
        </div>

        <div class="cyber-timer-box">
          <i class="fa-solid fa-stopwatch"></i>
          <span id="session-timer-text">08:00:00</span>
        </div>

        <div class="progress-bar-track">
          <div class="progress-bar-fill" id="session-progress-fill"></div>
        </div>

        <div class="central-rig-emblem">
          <i class="fa-solid fa-microchip"></i>
          <div class="speed-badge" id="speed-display">0.21 TH/s</div>
        </div>

        <button class="btn-main-action" id="btn-session-control" onclick="handleMiningAction()">
          <i class="fa-solid fa-power-off"></i> <span id="t-btn-mine-text">تشغيل جلسة التعدين</span>
        </button>

        <button class="btn-main-action ad-state" id="btn-watch-ad" onclick="watchAdsgramAd()">
          <i class="fa-solid fa-play-circle"></i> <span id="t-btn-watch-ad">مشاهدة إعلان Adsgram (+OLK)</span>
        </button>
      </div>

      <div class="cyber-promo-capsule">
        <div class="cyber-promo-label">
          <span>PROMO CODE</span>
          <span style="font-size:9px; color:var(--text-muted); letter-spacing:0.5px;">CYBER REWARD</span>
        </div>
        <div class="cyber-promo-input-group">
          <input type="text" id="promo-code-input" class="cyber-promo-input" placeholder="CODE..." spellcheck="false" autocomplete="off">
          <button class="cyber-promo-btn" onclick="redeemPromoCode()" id="t-promo-btn">APPLY</button>
        </div>
      </div>
    </div>

    <div class="page-tab" id="tab-miners">
      <div class="card-panel">
        <div style="display:flex; justify-content:space-between; align-items:center;">
          <span style="font-weight:900; color:var(--cyan-neon); font-size:14px;"><i class="fa-solid fa-bolt"></i> <span id="t-plans-title">باقات أجهزة التعدين</span></span>
        </div>

        <div class="plan-card">
          <div><div class="plan-info-title">CPU Micro Rig</div><div class="plan-info-sub">+0.18 TH/s</div></div>
          <div class="plan-buy-buttons">
            <button class="btn-buy-plan" onclick="purchasePlan(0.1, 0.18)">0.1 TON</button>
            <button class="btn-buy-olk" onclick="purchasePlanWithOlk(1000, 0.18)">1,000 OLK</button>
          </div>
        </div>

        <div class="plan-card">
          <div><div class="plan-info-title">GPU Pro Miner</div><div class="plan-info-sub">+0.89 TH/s</div></div>
          <div class="plan-buy-buttons">
            <button class="btn-buy-plan" onclick="purchasePlan(0.5, 0.89)">0.5 TON</button>
            <button class="btn-buy-olk" onclick="purchasePlanWithOlk(5000, 0.89)">5,000 OLK</button>
          </div>
        </div>

        <div class="plan-card">
          <div><div class="plan-info-title">ASIC Mini Rig</div><div class="plan-info-sub">+1.78 TH/s</div></div>
          <div class="plan-buy-buttons">
            <button class="btn-buy-plan" onclick="purchasePlan(1.0, 1.78)">1.0 TON</button>
            <button class="btn-buy-olk" onclick="purchasePlanWithOlk(10000, 1.78)">10,000 OLK</button>
          </div>
        </div>

        <div class="plan-card">
          <div><div class="plan-info-title">Titan Quantum Rig</div><div class="plan-info-sub">+4.46 TH/s</div></div>
          <div class="plan-buy-buttons">
            <button class="btn-buy-plan" onclick="purchasePlan(2.5, 4.46)">2.5 TON</button>
            <button class="btn-buy-olk" onclick="purchasePlanWithOlk(25000, 4.46)">25,000 OLK</button>
          </div>
        </div>

        <div class="plan-card">
          <div><div class="plan-info-title">Enterprise Mining Node</div><div class="plan-info-sub">+8.91 TH/s</div></div>
          <div class="plan-buy-buttons">
            <button class="btn-buy-plan" onclick="purchasePlan(5.0, 8.91)">5.0 TON</button>
            <button class="btn-buy-olk" onclick="purchasePlanWithOlk(50000, 8.91)">50,000 OLK</button>
          </div>
        </div>

        <div class="plan-card" style="border: 1.5px solid var(--gold-neon);">
          <div><div class="plan-info-title" style="color:var(--gold-neon);">Apex VIP Supercluster</div><div class="plan-info-sub" style="color:var(--gold-neon);">+17.82 TH/s</div></div>
          <div class="plan-buy-buttons">
            <button class="btn-buy-plan" style="background:linear-gradient(135deg, #0284c7, #0ea5e9);" onclick="purchasePlan(10.0, 17.82)">10.0 TON</button>
            <button class="btn-buy-olk" onclick="purchasePlanWithOlk(100000, 17.82)">100,000 OLK</button>
          </div>
        </div>
      </div>
    </div>

    <div class="page-tab" id="tab-wallet">
      <div class="card-panel">
        <div style="font-weight:bold; color:var(--gold-neon); font-size:14px;">
          <span id="t-swap-title">صرافة OLK إلى TON</span>
        </div>
        <div class="convert-input-box">
          <input type="number" id="swap-folk-input" class="convert-input" placeholder="1000" oninput="calcSwap()">
          <button style="background:#1e3d6b; border:1px solid var(--gold-neon); color:var(--gold-neon); padding:5px 12px; border-radius:8px; font-size:11px; font-weight:800; cursor:pointer;" onclick="setMaxSwap()">MAX</button>
        </div>
        <div style="display:flex; justify-content:space-between; font-size:11px; color:var(--text-muted);">
          <span id="t-swap-receive">ستحصل على:</span>
          <strong style="color:var(--green-neon); font-size:13px;" id="swap-preview">0.0000 TON</strong>
        </div>
        <button class="btn-main-action claim-state" style="margin-top:2px;" onclick="executeSwap()" id="t-btn-swap">تحويل الآن إلى رصيد TON</button>

        <hr style="border:0; border-top:1px solid var(--card-border); margin:4px 0;">

        <div style="font-weight:bold; color:var(--cyan-neon); font-size:14px;">
          <i class="fa-solid fa-money-bill-transfer"></i> <span id="t-withdraw-title">سحب TON إلى محفظتك</span>
        </div>

        <div class="convert-input-box">
          <input type="number" step="0.01" id="withdraw-amt-input" class="convert-input" placeholder="0.05">
          <span style="font-size:11px; color:#f87171;" id="t-min-withdraw">الحد الأدنى: 0.05 TON</span>
        </div>

        <div style="display:flex; flex-direction:column; gap:4px;">
          <div style="display:flex; justify-content:space-between; font-size:11px; color:var(--text-muted);">
            <span id="t-dest-wallet-lbl">عنوان محفظة السحب (TON / Gram):</span>
            <span style="color:var(--cyan-neon); cursor:pointer; font-weight:700;" onclick="useConnectedWalletAsDest()" id="t-btn-use-connected">استخدام المربوطة ⚡</span>
          </div>
          <div class="convert-input-box">
            <input type="text" id="custom-wallet-input" class="convert-input" placeholder="UQ... أو عنوان محفظتك">
          </div>
        </div>

        <div style="display:flex; flex-direction:column; gap:4px;">
          <div style="font-size:11px; color:var(--text-muted);" id="t-memo-lbl">
            Memo / Tag <span style='color:var(--gold-neon); font-size:10px;'>(إختياري)</span>:
          </div>
          <div class="convert-input-box">
            <input type="text" id="custom-memo-input" class="convert-input" placeholder="ادخل الـ Memo إن وجد...">
          </div>
        </div>

        <button class="btn-main-action" onclick="submitWithdraw()"><i class="fa-solid fa-arrow-up"></i> <span id="t-btn-withdraw">سحب TON</span></button>
      </div>
    </div>

    <div class="page-tab" id="tab-frens">
      <div class="card-panel">
        <div style="font-weight:bold; color:var(--cyan-neon); font-size:14px;"><i class="fa-solid fa-users"></i> <span id="t-frens-title">شبكة التعدين التشاركية</span></div>
        <div style="font-size:12px; color:#cbd5e1; line-height:1.6;" id="t-frens-desc">
          شارك رابط جهازك واحصل على <strong>60 OLK</strong> فور قيام صديقك بالاشتراك في القناة الإجبارية وتشغيل أول جلسة تعدين!
        </div>

        <button class="btn-main-action" onclick="copyInvite()"><i class="fa-solid fa-copy"></i> <span id="t-btn-copy-invite">نسخ رابط الدعوة الخاص بي</span></button>

        <div style="display:grid; grid-template-columns:1fr 1fr; gap:8px; margin-top:8px;">
          <div style="background:#081324; border:1px solid var(--card-border); border-radius:12px; padding:10px; text-align:center;">
            <div style="font-size:11px; color:var(--text-muted);" id="t-total-invites-lbl">إجمالي الإحالات</div>
            <div style="font-size:18px; font-weight:900; color:#fff; margin-top:4px;" id="ref-count-val">0</div>
          </div>
          <div style="background:#081324; border:1px solid var(--card-border); border-radius:12px; padding:10px; text-align:center;">
            <div style="font-size:11px; color:var(--text-muted);" id="t-total-ref-earnings-lbl">أرباح الإحالات</div>
            <div style="font-size:18px; font-weight:900; color:var(--gold-neon); margin-top:4px;" id="ref-earned-val">0 OLK</div>
          </div>
        </div>

        <hr style="border:0; border-top:1px solid var(--card-border); margin:6px 0;">

        <div style="font-weight:bold; color:#fff; font-size:13px; display:flex; justify-content:space-between;">
          <span id="t-invited-friends-lbl">الأصدقاء المدعوون</span>
          <span style="font-size:11px; color:var(--text-muted);" id="ref-list-count-text">0 أصدقاء</span>
        </div>

        <div id="referred-users-list" style="display:flex; flex-direction:column; gap:6px; max-height:220px; overflow-y:auto;">
          <div style="font-size:12px; color:var(--text-muted); text-align:center; padding:10px;">لا توجد إحالات مسجلة بعد.</div>
        </div>
      </div>
    </div>

    <div class="page-tab" id="tab-tasks">
      <div class="tasks-horizontal-nav">
        <button class="tasks-subtab-btn active" onclick="switchTasksSubtab('channels', this)"><i class="fa-solid fa-bullhorn"></i> <span id="t-subtab-channels">القنوات</span></button>
        <button class="tasks-subtab-btn" onclick="switchTasksSubtab('groups', this)"><i class="fa-solid fa-user-group"></i> <span id="t-subtab-groups">المجموعات</span></button>
        <button class="tasks-subtab-btn" onclick="switchTasksSubtab('bots', this)"><i class="fa-solid fa-robot"></i> <span id="t-subtab-bots">البوتات</span></button>
      </div>

      <div class="card-panel">
        <div class="tasks-view-content active" id="subtab-channels">
          <div style="font-weight:bold; color:var(--gold-neon); font-size:13px; margin-bottom:4px;"><i class="fa-solid fa-bullhorn"></i> <span id="t-channels-title">قنوات تيليجرام</span></div>
          <div id="dynamic-tasks-list" style="display:flex; flex-direction:column; gap:8px;"></div>
        </div>

        <div class="tasks-view-content" id="subtab-groups">
          <div style="font-weight:bold; color:var(--green-neon); font-size:13px; margin-bottom:4px;"><i class="fa-solid fa-user-group"></i> <span id="t-groups-title">مجموعات تيليجرام</span></div>
          <div id="dynamic-groups-list" style="display:flex; flex-direction:column; gap:8px;"></div>
        </div>

        <div class="tasks-view-content" id="subtab-bots">
          <div style="font-weight:bold; color:var(--cyan-neon); font-size:13px; margin-bottom:4px;"><i class="fa-solid fa-robot"></i> <span id="t-bots-title">بوتات تيليجرام</span></div>
          <div id="dynamic-bot-tasks-list" style="display:flex; flex-direction:column; gap:8px;"></div>
        </div>
      </div>
    </div>
  </div>

  <div class="bottom-bar">
    <div class="nav-btn active" onclick="switchTab('mining', this)"><i class="fa-solid fa-pickaxe"></i><span id="t-nav-mining">التعدين</span></div>
    <div class="nav-btn" onclick="switchTab('miners', this)"><i class="fa-solid fa-bolt"></i><span id="t-nav-rigs">الأجهزة</span></div>
    <div class="nav-btn" onclick="switchTab('wallet', this)"><i class="fa-solid fa-wallet"></i><span id="t-nav-wallet">المحفظة</span></div>
    <div class="nav-btn" onclick="switchTab('frens', this)"><i class="fa-solid fa-users"></i><span id="t-nav-frens">الأصدقاء</span></div>
    <div class="nav-btn" onclick="switchTab('tasks', this)"><i class="fa-solid fa-clipboard-list"></i><span id="t-nav-tasks">المهام</span></div>
  </div>

  <script>
    const tg = window.Telegram?.WebApp;
    if (tg) { tg.ready(); tg.expand(); }

    const rawInitData = tg?.initData || "";
    const platform = (tg?.platform || "").toLowerCase();

    const blockedPlatforms = ["weba", "webk", "web", "tdesktop", "macos", "unknown"];
    const isMobileClient = (platform === "android" || platform === "ios");

    if (!rawInitData || !tg?.initDataUnsafe?.user || blockedPlatforms.includes(platform) || !isMobileClient) {
      document.getElementById("browser-block-overlay").style.display = "flex";
      throw new Error("Telegram Web / Desktop / External browser blocked");
    }

    let userId = tg.initDataUnsafe.user.id;
    let referralReward = 60.0;
    let minWithdrawTon = 0.05;
    const adsgramBlockId = "ADSGRAM_BLOCK_ID_PLACEHOLDER";
    const AdController = (window.Adsgram && adsgramBlockId && adsgramBlockId !== "YOUR_BLOCK_ID")
      ? window.Adsgram.init({ blockId: adsgramBlockId })
      : null;

    function getDeepHardwareFingerprint() {
      let persistentToken = localStorage.getItem("olk_device_uuid");
      if (!persistentToken) {
        persistentToken = 'DEV_' + Math.random().toString(36).substring(2, 15) + Math.random().toString(36).substring(2, 15);
        localStorage.setItem("olk_device_uuid", persistentToken);
      }

      const nav = window.navigator;
      const screen = window.screen;
      let hardwareParts = [persistentToken];

      hardwareParts.push(screen.width + 'x' + screen.height + 'x' + screen.colorDepth + 'x' + (screen.pixelDepth || 0));
      hardwareParts.push((nav.hardwareConcurrency || 'unk') + '_' + (nav.deviceMemory || 'unk') + '_' + (nav.maxTouchPoints || 0));

      try {
        const canvas = document.createElement('canvas');
        const gl = canvas.getContext('webgl') || canvas.getContext('experimental-webgl');
        if (gl) {
          const debugInfo = gl.getExtension('WEBGL_debug_renderer_info');
          if (debugInfo) {
            hardwareParts.push(gl.getParameter(debugInfo.UNMASKED_VENDOR_WEBGL));
            hardwareParts.push(gl.getParameter(debugInfo.UNMASKED_RENDERER_WEBGL));
          }
          gl.clearColor(0.2, 0.4, 0.6, 0.8);
          gl.clear(gl.COLOR_BUFFER_BIT);
          hardwareParts.push(canvas.toDataURL().slice(-30));
        }
      } catch (e) {
        hardwareParts.push('no_gl');
      }

      const rawString = hardwareParts.join('###');
      let h = 0;
      for (let i = 0; i < rawString.length; i++) {
        h = ((h << 5) - h) + rawString.charCodeAt(i);
        h |= 0;
      }
      return 'HW_' + Math.abs(h);
    }

    const currentFingerprint = getDeepHardwareFingerprint();

    let currentLang = localStorage.getItem("olk_lang") || "ar";
    const i18n = {
      ar: {
        dir: "rtl", btnLang: "EN", olkBal: "رصيد OLK الأساسي:", tonBal: "رصيد TON (Gram):",
        miningEarnings: "أرباح جلسة التعدين الحالية:", btnMine: "تشغيل جلسة التعدين",
        btnWatchAd: "مشاهدة إعلان Adsgram (+OLK)", btnClaimAnytime: "المطالبة بالأرباح الآن",
        btnClaimReady: "اكتملت 8 ساعات! طالب بالأرباح", statusReady: "متوقف (جاهز لبدء جلسة جديدة)",
        statusActive: "جلسة التعدين نشطة الآن", statusClaim: "اكتملت الجلسة! طالب بأرباحك الآن",
        plansTitle: "باقات أجهزة التعدين", swapTitle: "صرافة OLK إلى TON", swapReceive: "ستحصل على:",
        btnSwap: "تحويل الآن إلى رصيد TON", withdrawTitle: "سحب TON إلى محفظتك",
        destWalletLbl: "عنوان محفظة السحب (TON / Gram):",
        memoLbl: "Memo / Tag <span style='color:var(--gold-neon); font-size:10px;'>(إختياري)</span>:",
        memoPlaceholder: "ادخل الـ Memo إن وجد...", btnUseConnected: "استخدام المربوطة ⚡",
        minWithdraw: "الحد الأدنى:", btnWithdraw: "سحب TON", frensTitle: "شبكة التعدين التشاركية",
        frensDesc: "شارك رابط جهازك واحصل على {REF} OLK فور قيام صديقك بالاشتراك في القناة الإجبارية وتشغيل أول جلسة تعدين!",
        btnCopyInvite: "نسخ رابط الدعوة الخاص بي", totalInvitesLbl: "إجمالي الإحالات",
        totalRefEarningsLbl: "أرباح الإحالات", invitedFriendsLbl: "الأصدقاء المدعوون", promoBtn: "تفعيل",
        subtabChannels: "القنوات", subtabGroups: "المجموعات", subtabBots: "البوتات",
        channelsTitle: "قنوات تيليجرام", groupsTitle: "مجموعات تيليجرام", botsTitle: "بوتات تيليجرام",
        navMining: "التعدين", navRigs: "الأجهزة", navWallet: "المحفظة", navFrens: "الأصدقاء", navTasks: "المهام",
        btnConnect: "اتصال", btnConnected: "متصل ✅", btnJoin: "انضمام", btnVerify: "تحقق",
        btnClaimReward: "استلام", btnStartBot: "دخول البوت", btnDone: "مكتملة ✅",
        lockTitle: "📢 خطوة أخيرة للتفعيل!", lockJoinMandatory: "انضم للقناة الإجبارية",
        lockVerify: "تحقق وتفعيل الآن", bannedTitle: "⛔ تم حظر هذا الحساب!"
      },
      en: {
        dir: "ltr", btnLang: "عربي", olkBal: "Main OLK Balance:", tonBal: "TON (Gram) Balance:",
        miningEarnings: "Current Session Rewards:", btnMine: "Start Mining Session",
        btnWatchAd: "Watch Adsgram Ad (+OLK)", btnClaimAnytime: "Claim Rewards Now",
        btnClaimReady: "Completed! Claim Rewards", statusReady: "Idle (Ready to Start)",
        statusActive: "Mining Session Active", statusClaim: "Completed! Claim your rewards",
        plansTitle: "Mining Rig Bundles", swapTitle: "Swap OLK to TON", swapReceive: "You will receive:",
        btnSwap: "Convert to TON Balance", withdrawTitle: "Withdraw TON to Wallet",
        destWalletLbl: "Destination Wallet (TON / Gram):",
        memoLbl: "Memo / Tag <span style='color:var(--gold-neon); font-size:10px;'>(Optional)</span>:",
        memoPlaceholder: "Enter Memo if required...", btnUseConnected: "Use Connected ⚡",
        minWithdraw: "Minimum:", btnWithdraw: "Withdraw TON", frensTitle: "Collaborative Mining Network",
        frensDesc: "Share your referral link and get {REF} OLK once your invited friend joins the mandatory channel and runs their first session!",
        btnCopyInvite: "Copy My Invite Link", totalInvitesLbl: "Total Invites",
        totalRefEarningsLbl: "Referral Earnings", invitedFriendsLbl: "Invited Friends", promoBtn: "APPLY",
        subtabChannels: "Channels", subtabGroups: "Groups", subtabBots: "Bots",
        channelsTitle: "Telegram Channels", groupsTitle: "Telegram Groups", botsTitle: "Telegram Bots",
        navMining: "Mining", navRigs: "Rigs", navWallet: "Wallet", navFrens: "Frens", navTasks: "Tasks",
        btnConnect: "Connect", btnConnected: "Connected ✅", btnJoin: "Join", btnVerify: "Verify",
        btnClaimReward: "Claim", btnStartBot: "Open Bot", btnDone: "Completed ✅",
        lockTitle: "📢 One Last Step!", lockJoinMandatory: "Join Mandatory Channel",
        lockVerify: "Verify & Activate", bannedTitle: "⛔ Account Suspended!"
      }
    };

    function updateDynamicEconomyTexts() {
      const t = i18n[currentLang];
      const refStr = Number.isInteger(referralReward) ? String(referralReward) : referralReward.toFixed(2);
      document.getElementById("t-frens-desc").innerText = t.frensDesc.replace("{REF}", refStr);
      document.getElementById("t-min-withdraw").innerText = `${t.minWithdraw} ${minWithdrawTon} TON`;
      document.getElementById("withdraw-amt-input").placeholder = String(minWithdrawTon);
    }

    function applyLanguage(lang) {
      currentLang = lang;
      localStorage.setItem("olk_lang", lang);
      const t = i18n[lang];
      document.getElementById("html-root").dir = t.dir;
      document.getElementById("lang-btn-text").innerText = t.btnLang;
      document.getElementById("t-folk-bal-lbl").innerText = t.olkBal;
      document.getElementById("t-ton-bal-lbl").innerText = t.tonBal;
      document.getElementById("t-mining-earnings-lbl").innerText = t.miningEarnings;
      document.getElementById("t-btn-watch-ad").innerText = t.btnWatchAd;
      document.getElementById("t-plans-title").innerText = t.plansTitle;
      document.getElementById("t-swap-title").innerText = t.swapTitle;
      document.getElementById("t-swap-receive").innerText = t.swapReceive;
      document.getElementById("t-btn-swap").innerText = t.btnSwap;
      document.getElementById("t-withdraw-title").innerText = t.withdrawTitle;
      document.getElementById("t-dest-wallet-lbl").innerText = t.destWalletLbl;
      document.getElementById("t-memo-lbl").innerHTML = t.memoLbl;
      document.getElementById("custom-memo-input").placeholder = t.memoPlaceholder;
      document.getElementById("t-btn-use-connected").innerText = t.btnUseConnected;
      document.getElementById("t-btn-withdraw").innerText = t.btnWithdraw;
      document.getElementById("t-frens-title").innerText = t.frensTitle;
      document.getElementById("t-btn-copy-invite").innerText = t.btnCopyInvite;
      document.getElementById("t-total-invites-lbl").innerText = t.totalInvitesLbl;
      document.getElementById("t-total-ref-earnings-lbl").innerText = t.totalRefEarningsLbl;
      document.getElementById("t-invited-friends-lbl").innerText = t.invitedFriendsLbl;
      document.getElementById("t-promo-btn").innerText = t.promoBtn;
      document.getElementById("t-channels-title").innerText = t.channelsTitle;
      document.getElementById("t-groups-title").innerText = t.groupsTitle;
      document.getElementById("t-bots-title").innerText = t.botsTitle;
      document.getElementById("t-nav-mining").innerText = t.navMining;
      document.getElementById("t-nav-rigs").innerText = t.navRigs;
      document.getElementById("t-nav-wallet").innerText = t.navWallet;
      document.getElementById("t-nav-frens").innerText = t.navFrens;
      document.getElementById("t-nav-tasks").innerText = t.navTasks;
      document.getElementById("t-lock-title").innerText = t.lockTitle;
      document.getElementById("t-lock-verify").innerText = t.lockVerify;
      document.getElementById("t-banned-title").innerText = t.bannedTitle;
      updateDynamicEconomyTexts();
      evaluateSessionState();
    }

    function toggleLanguage() { applyLanguage(currentLang === "ar" ? "en" : "ar"); }

    async function watchAdsgramAd() {
      const btn = document.getElementById("btn-watch-ad");
      if (!AdController) {
        alert(currentLang === "ar" ? "⚠️ لم يتم ضبط معرف إعلانات Adsgram بعد." : "⚠️ Adsgram block ID is not configured.");
        return;
      }
      btn.disabled = true;
      try {
        const result = await AdController.show();
        if (result && result.done) {
          const res = await fetch("/api/claim_ad_reward", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ initData: rawInitData, fingerprint: currentFingerprint })
          });
          const data = await res.json();
          alert(data.msg);
          if (data.ok && typeof data.olk_balance === "number") {
            appOlk = data.olk_balance;
            document.getElementById("olk-bal-val").innerText = appOlk.toFixed(2) + " OLK";
          }
        }
      } catch (e) {
        alert(currentLang === "ar" ? "❌ لم تكتمل مشاهدة الإعلان." : "❌ Ad was not completed.");
      } finally {
        btn.disabled = false;
      }
    }

    async function renderForceChannels() {
      const listEl = document.getElementById("force-channels-list");
      const t = i18n[currentLang];
      try {
        const res = await fetch("/api/force_channels");
        const data = await res.json();
        const channels = data.channels || [];
        listEl.innerHTML = "";
        channels.forEach((ch) => {
          const btn = document.createElement("button");
          btn.className = "btn-main-action";
          btn.style.marginTop = "0";
          btn.innerText = `${t.lockJoinMandatory} (${ch.chat_id})`;
          btn.onclick = () => window.open(ch.link, "_blank");
          listEl.appendChild(btn);
        });
      } catch (e) {
        listEl.innerHTML = "";
      }
    }

    let appOlk = 0.0, appTon = 0.0, speed = 0.21, minerLevel = 1, connectedWallet = null;
    let sessionActive = false, sessionStartTs = 0, currentUnclaimed = 0.0;
    const EIGHT_HOURS_SEC = 8 * 3600;

    const tonConnectUI = new TON_CONNECT_UI.TonConnectUI({
      manifestUrl: window.location.origin + '/tonconnect-manifest.json'
    });

    tonConnectUI.onStatusChange(async (wallet) => {
      const t = i18n[currentLang];
      if (wallet) {
        if (wallet.account.chain && String(wallet.account.chain) !== "-239") {
          alert(currentLang === "ar" ? "⚠️ شبكة Testnet غير مقبولة!" : "⚠️ Testnet is blocked!");
          tonConnectUI.disconnect();
          return;
        }
        try { connectedWallet = TON_CONNECT_UI.toUserFriendlyAddress(wallet.account.address); }
        catch(e) { connectedWallet = wallet.account.address; }
        document.getElementById("wallet-addr-text").innerText = connectedWallet.slice(0, 4) + '...' + connectedWallet.slice(-4);
        const b = document.getElementById("wallet-badge-btn");
        b.innerText = t.btnConnected;
        b.classList.add("connected");
        await fetch("/api/save_wallet", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ initData: rawInitData, address: connectedWallet, fingerprint: currentFingerprint, chain: wallet.account.chain })
        });
      } else {
        connectedWallet = null;
        document.getElementById("wallet-addr-text").innerText = currentLang === "ar" ? "اضغط لربط المحفظة مباشرة" : "Click to connect wallet";
        const b = document.getElementById("wallet-badge-btn");
        b.innerText = t.btnConnect;
        b.classList.remove("connected");
      }
    });

    function handleWalletClick() { tonConnectUI.connected ? tonConnectUI.disconnect() : tonConnectUI.openModal(); }
    function useConnectedWalletAsDest() {
      if (!connectedWallet) return alert(currentLang === "ar" ? "❌ لم تقم بربط محفظة بعد!" : "❌ No connected wallet!");
      document.getElementById("custom-wallet-input").value = connectedWallet;
    }

    async function redeemPromoCode() {
      const code = document.getElementById("promo-code-input").value.trim();
      if (!code) return alert(currentLang === "ar" ? "يرجى كتابة رمز الكود أولاً" : "Please enter code first");
      try {
        const res = await fetch("/api/redeem_promo", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ initData: rawInitData, code: code, fingerprint: currentFingerprint })
        });
        const data = await res.json();
        alert(data.msg);
        if (data.ok) {
          appOlk = data.olk_balance;
          document.getElementById("olk-bal-val").innerText = appOlk.toFixed(2) + " OLK";
          document.getElementById("promo-code-input").value = "";
        }
      } catch (e) { alert("Server error"); }
    }

    async function loadData() {
      try {
        const res = await fetch(`/api/get_user?initData=${encodeURIComponent(rawInitData)}&fp=${currentFingerprint}`);
        const data = await res.json();
        if (typeof data.referral_reward === "number") referralReward = data.referral_reward;
        if (typeof data.min_withdraw_ton === "number") minWithdrawTon = data.min_withdraw_ton;
        updateDynamicEconomyTexts();
        if (data.maintenance) { document.getElementById("maintenance-overlay").style.display = "flex"; return; }
        document.getElementById("maintenance-overlay").style.display = "none";
        if (data.banned) {
          document.getElementById("ban-reason-text").innerText = (currentLang === "ar" ? "سبب الحظر: " : "Reason: ") + (data.ban_reason || "");
          document.getElementById("banned-overlay").style.display = "flex";
          return;
        }
        if (data.need_sub) {
          await renderForceChannels();
          document.getElementById("channel-lock-overlay").style.display = "flex";
          return;
        }
        document.getElementById("channel-lock-overlay").style.display = "none";
        if (data.ok) {
          appOlk = data.olk_balance; appTon = data.ton_balance;
          speed = data.mining_speed || 0.21; minerLevel = data.miner_level || 1;
          sessionStartTs = data.session_start_timestamp || 0; sessionActive = data.session_active || false;
          document.getElementById("olk-bal-val").innerText = appOlk.toFixed(2) + " OLK";
          document.getElementById("ton-bal-val").innerText = appTon.toFixed(4) + " TON";
          document.getElementById("speed-display").innerText = speed.toFixed(2) + " TH/s";
          if (data.saved_wallet) {
            connectedWallet = data.saved_wallet;
            document.getElementById("wallet-addr-text").innerText = connectedWallet.slice(0, 4) + '...' + connectedWallet.slice(-4);
            const b = document.getElementById("wallet-badge-btn");
            b.innerText = i18n[currentLang].btnConnected; b.classList.add("connected");
          }
          evaluateSessionState(); loadTasks(); loadReferralsData();
        }
      } catch (e) { console.error("Load failed", e); }
    }

    async function loadReferralsData() {
      try {
        const res = await fetch(`/api/get_referrals?initData=${encodeURIComponent(rawInitData)}`);
        const data = await res.json();
        if (data.ok) {
          if (typeof data.referral_reward === "number") { referralReward = data.referral_reward; updateDynamicEconomyTexts(); }
          const refBadgeVal = Number.isInteger(referralReward) ? String(referralReward) : referralReward.toFixed(2);
          document.getElementById("ref-count-val").innerText = data.total_count;
          document.getElementById("ref-earned-val").innerText = (data.earned_olk || 0).toFixed(0) + " OLK";
          document.getElementById("ref-list-count-text").innerText = `${data.total_count} ${currentLang === "ar" ? "أصدقاء" : "frens"}`;
          const listEl = document.getElementById("referred-users-list");
          listEl.innerHTML = "";
          if (!data.referrals || data.referrals.length === 0) {
            listEl.innerHTML = `<div style="font-size:12px; color:var(--text-muted); text-align:center; padding:10px;">${currentLang === "ar" ? "لا توجد إحالات مسجلة بعد." : "No referrals yet."}</div>`;
            return;
          }
          data.referrals.forEach(ref => {
            const row = document.createElement("div");
            row.style.cssText = "display:flex; justify-content:space-between; align-items:center; background:#081324; border:1px solid var(--card-border); border-radius:10px; padding:8px 12px;";
            const statusBadge = ref.is_active
              ? `<span style="color:var(--green-neon); font-size:11px; font-weight:800;">+${refBadgeVal} OLK ✅</span>`
              : `<span style="color:#eab308; font-size:11px; font-weight:700;">${currentLang === "ar" ? "قيد التفعيل" : "Pending"} ⏳</span>`;
            row.innerHTML = `<div style="display:flex; align-items:center; gap:8px;"><i class="fa-solid fa-circle-user" style="font-size:18px; color:var(--cyan-neon);"></i><div style="display:flex; flex-direction:column;"><span style="font-size:12px; font-weight:800; color:#fff;">${ref.name || 'User'}</span><span style="font-size:10px; color:var(--text-muted); direction:ltr; text-align:left;">${ref.username ? '@' + ref.username : 'ID: ' + ref.user_id}</span></div></div><div>${statusBadge}</div>`;
            listEl.appendChild(row);
          });
        }
      } catch (e) { console.error("Referrals load failed", e); }
    }

    function switchTasksSubtab(target, btn) {
      document.querySelectorAll(".tasks-subtab-btn").forEach(b => b.classList.remove("active"));
      document.querySelectorAll(".tasks-view-content").forEach(c => c.classList.remove("active"));
      btn.classList.add("active"); document.getElementById("subtab-" + target).classList.add("active");
    }

    async function loadTasks() {
      try {
        const t = i18n[currentLang];
        const res = await fetch(`/api/get_tasks?initData=${encodeURIComponent(rawInitData)}`);
        const data = await res.json();
        const renderList = (items, completedIds, containerId, verifyFn, joinLabel, colorVar) => {
          const container = document.getElementById(containerId);
          container.innerHTML = "";
          if (!items || items.length === 0) {
            container.innerHTML = `<div style="font-size:12px; color:var(--text-muted); text-align:center;">${currentLang === "ar" ? "لا توجد مهام حالياً." : "No tasks available."}</div>`;
            return;
          }
          items.forEach(task => {
            const isDone = (completedIds || []).includes(task.id);
            const countText = task.max_users > 0 ? ` (${task.current_completions || 0}/${task.max_users})` : '';
            const div = document.createElement("div");
            div.className = "plan-card";
            div.innerHTML = `<div><div class="plan-info-title">${task.title}</div><div class="plan-info-sub" style="color:${colorVar};">+${task.reward} OLK <span style="color:#94a3b8; font-size:10px;">${countText}</span></div></div><div style="display:flex; gap:6px;"><button class="btn-buy-plan" onclick="window.open('${task.link}', '_blank')">${joinLabel}</button>${isDone ? `<button class="btn-buy-plan" style="background:#475569; cursor:default;" disabled>${t.btnDone}</button>` : `<button class="btn-buy-plan" style="background:#10b981;" onclick="${verifyFn}(${task.id})">${t.btnVerify}</button>`}</div>`;
            container.appendChild(div);
          });
        };
        renderList(data.tasks, data.completed_ids, "dynamic-tasks-list", "verifyTask", t.btnJoin, "var(--gold-neon)");
        renderList(data.group_tasks, data.completed_group_ids, "dynamic-groups-list", "verifyGroupTask", t.btnJoin, "var(--green-neon)");
        renderList(data.bot_tasks, data.completed_bot_ids, "dynamic-bot-tasks-list", "verifyBotTask", t.btnStartBot, "var(--cyan-neon)");
      } catch (e) { console.error("Tasks load failed", e); }
    }

    function evaluateSessionState() {
      const t = i18n[currentLang];
      const now = Math.floor(Date.now() / 1000);
      const elapsed = sessionActive ? Math.max(0, now - sessionStartTs) : 0;
      const btn = document.getElementById("btn-session-control");
      const dot = document.getElementById("mining-status-dot");
      const statusText = document.getElementById("mining-status-text");
      if (sessionActive) {
        dot.classList.add("active"); btn.classList.add("claim-state"); btn.disabled = false;
        statusText.innerText = elapsed >= EIGHT_HOURS_SEC ? t.statusClaim : t.statusActive;
        btn.innerHTML = `<i class="fa-solid fa-hand-holding-dollar"></i> ${elapsed >= EIGHT_HOURS_SEC ? t.btnClaimReady : t.btnClaimAnytime}`;
      } else {
        dot.classList.remove("active"); statusText.innerText = t.statusReady;
        btn.classList.remove("claim-state"); btn.disabled = false;
        btn.innerHTML = `<i class="fa-solid fa-power-off"></i> <span>${t.btnMine}</span>`;
      }
    }

    setInterval(() => {
      if (!sessionActive || sessionStartTs === 0) {
        document.getElementById("session-timer-text").innerText = "08:00:00";
        document.getElementById("session-progress-fill").style.width = "0%";
        document.getElementById("unclaimed-counter").innerText = "0.000000";
        return;
      }
      const elapsed = Math.max(0, Math.floor(Date.now() / 1000) - sessionStartTs);
      const capped = Math.min(elapsed, EIGHT_HOURS_SEC);
      const remaining = Math.max(0, EIGHT_HOURS_SEC - elapsed);
      const h = String(Math.floor(remaining / 3600)).padStart(2, '0');
      const m = String(Math.floor((remaining % 3600) / 60)).padStart(2, '0');
      const s = String(remaining % 60).padStart(2, '0');
      document.getElementById("session-timer-text").innerText = `${h}:${m}:${s}`;
      document.getElementById("session-progress-fill").style.width = `${((capped / EIGHT_HOURS_SEC) * 100).toFixed(1)}%`;
      currentUnclaimed = capped * (speed * 0.000030 * 10 * 1.2);
      document.getElementById("unclaimed-counter").innerText = currentUnclaimed.toFixed(6);
      if (elapsed >= EIGHT_HOURS_SEC) evaluateSessionState();
    }, 1000);

    async function handleMiningAction() {
      const btn = document.getElementById("btn-session-control");
      btn.disabled = true;
      const endpoint = sessionActive ? "/api/claim_session_rewards" : "/api/start_mining_session";
      try {
        const res = await fetch(endpoint, {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ initData: rawInitData, fingerprint: currentFingerprint })
        });
        const data = await res.json();
        if (data.ok) {
          if (sessionActive) {
            appOlk = data.olk_balance;
            document.getElementById("olk-bal-val").innerText = appOlk.toFixed(2) + " OLK";
            sessionActive = false; sessionStartTs = 0; currentUnclaimed = 0;
            alert(`🎉 +${data.claimed.toFixed(4)} OLK!`);
          } else {
            sessionActive = true; sessionStartTs = data.session_start_timestamp;
            alert(currentLang === "ar" ? "🚀 تم تشغيل جهاز التعدين بنجاح!" : "🚀 Mining started!");
          }
          evaluateSessionState();
        } else { alert(data.msg || "Error"); btn.disabled = false; }
      } catch (err) { alert("Server error"); btn.disabled = false; }
    }

    async function purchasePlan(costTon, speedGain) {
      if (!connectedWallet) { alert(currentLang === "ar" ? "❌ يرجى ربط محفظتك أولاً!" : "❌ Connect wallet first!"); handleWalletClick(); return; }
      try {
        const result = await tonConnectUI.sendTransaction({
          validUntil: Math.floor(Date.now() / 1000) + 360,
          messages: [{ address: "PROJECT_TON_WALLET_PLACEHOLDER", amount: Math.round(costTon * 1e9).toString() }]
        });
        if (result) {
          const res = await fetch("/api/upgrade_rig_ton_direct", {
            method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ initData: rawInitData, cost_ton: costTon, fingerprint: currentFingerprint })
          });
          const data = await res.json();
          if (data.ok) { speed = data.mining_speed; document.getElementById("speed-display").innerText = speed.toFixed(2) + " TH/s"; alert("✅ Upgraded!"); }
          else alert(data.msg || "Error");
        }
      } catch (e) { alert("❌ Canceled"); }
    }

    async function purchasePlanWithOlk(costOlk, speedGain) {
      if (appOlk < costOlk) return alert(currentLang === "ar" ? "⚠️ رصيدك من OLK غير كافٍ!" : "⚠️ Insufficient OLK!");
      if (!confirm(currentLang === "ar" ? `ترقية +${speedGain} TH/s مقابل ${costOlk} OLK؟` : `Upgrade +${speedGain} TH/s for ${costOlk} OLK?`)) return;
      try {
        const res = await fetch("/api/upgrade_rig_olk", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ initData: rawInitData, cost_olk: costOlk, fingerprint: currentFingerprint })
        });
        const data = await res.json();
        if (data.ok) {
          appOlk = data.olk_balance; speed = data.mining_speed;
          document.getElementById("olk-bal-val").innerText = appOlk.toFixed(2) + " OLK";
          document.getElementById("speed-display").innerText = speed.toFixed(2) + " TH/s";
          alert("✅ Upgraded!");
        } else alert(data.msg || "Error");
      } catch (e) { alert("Server error"); }
    }

    function calcSwap() {
      const v = parseFloat(document.getElementById("swap-folk-input").value) || 0;
      document.getElementById("swap-preview").innerText = (v / 13000).toFixed(4) + " TON";
    }
    function setMaxSwap() { document.getElementById("swap-folk-input").value = Math.floor(appOlk); calcSwap(); }

    async function executeSwap() {
      const amt = parseFloat(document.getElementById("swap-folk-input").value) || 0;
      if (amt <= 0 || amt > appOlk) return alert("⚠️ Invalid amount!");
      const res = await fetch("/api/convert", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ initData: rawInitData, amount: amt, fingerprint: currentFingerprint })
      });
      const data = await res.json();
      if (data.ok) {
        appOlk = data.olk_balance; appTon = data.ton_balance;
        document.getElementById("olk-bal-val").innerText = appOlk.toFixed(2) + " OLK";
        document.getElementById("ton-bal-val").innerText = appTon.toFixed(4) + " TON";
        document.getElementById("swap-folk-input").value = ""; calcSwap(); alert("✅ Converted!");
      } else alert(data.msg);
    }

    async function submitWithdraw() {
      const amt = parseFloat(document.getElementById("withdraw-amt-input").value) || 0;
      if (amt < minWithdrawTon || amt > appTon) return alert(`⚠️ Min: ${minWithdrawTon} TON`);
      const destWallet = document.getElementById("custom-wallet-input").value.trim() || connectedWallet;
      if (!destWallet) return alert("❌ Enter wallet!");
      const res = await fetch("/api/withdraw", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          initData: rawInitData, address: destWallet,
          memo: document.getElementById("custom-memo-input").value.trim(),
          amount_ton: amt, fingerprint: currentFingerprint
        })
      });
      const data = await res.json();
      if (data.ok) {
        appTon = data.remaining_ton;
        document.getElementById("ton-bal-val").innerText = appTon.toFixed(4) + " TON";
        document.getElementById("withdraw-amt-input").value = "";
        document.getElementById("custom-memo-input").value = "";
        alert("✅ Withdrawal requested!");
      } else alert(data.msg);
    }

    function switchTab(name, el) {
      document.querySelectorAll(".page-tab").forEach(t => t.classList.remove("active"));
      document.querySelectorAll(".nav-btn").forEach(b => b.classList.remove("active"));
      document.getElementById("tab-" + name).classList.add("active");
      if (el) el.classList.add("active");
    }

    function copyInvite() {
      navigator.clipboard.writeText(`https://t.me/OlkaVip_bot?start=${userId}`);
      alert(currentLang === "ar" ? "✅ تم نسخ رابط الدعوة!" : "✅ Copied!");
    }

    async function verifyTaskEndpoint(url, body) {
      const res = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      const data = await res.json();
      alert(data.msg);
      if (data.ok) { appOlk += data.reward; document.getElementById("olk-bal-val").innerText = appOlk.toFixed(2) + " OLK"; loadTasks(); }
    }
    const verifyTask = (id) => verifyTaskEndpoint("/api/verify_channel_task", { initData: rawInitData, task_id: id, fingerprint: currentFingerprint });
    const verifyGroupTask = (id) => verifyTaskEndpoint("/api/verify_group_task", { initData: rawInitData, task_id: id, fingerprint: currentFingerprint });
    const verifyBotTask = (id) => verifyTaskEndpoint("/api/verify_bot_task", { initData: rawInitData, task_id: id, fingerprint: currentFingerprint });

    applyLanguage("ar");
    loadData();
  </script>
</body>
</html>
"""

MINI_APP_HTML = (
    MINI_APP_HTML_TEMPLATE
    .replace("PROJECT_TON_WALLET_PLACEHOLDER", PROJECT_TON_WALLET)
    .replace("ADSGRAM_BLOCK_ID_PLACEHOLDER", ADSGRAM_BLOCK_ID)
)

TON_MANIFEST = {
    "url": WEBAPP_URL,
    "name": "OLKA VIP CYBER MINING",
    "iconUrl": "https://telegram.org/img/t_logo.png",
    "termsOfUseUrl": WEBAPP_URL,
    "privacyPolicyUrl": WEBAPP_URL
}

def _parse_chat_target(val: str):
    s = str(val).strip()
    if s.lstrip("-").isdigit():
        return int(s)
    return s

async def init_db():
    global db_pool
    db_pool = await asyncpg.create_pool(DATABASE_URL, min_size=1, max_size=10)
    async with db_pool.acquire() as conn:
        await conn.execute("CREATE TABLE IF NOT EXISTS system_settings (key TEXT PRIMARY KEY, value TEXT);")
        await conn.execute("""
            INSERT INTO system_settings (key, value)
            VALUES ('maintenance_mode', '0'), ('referral_reward', $1), ('min_withdraw_ton', $2)
            ON CONFLICT (key) DO NOTHING;
        """, str(DEFAULT_REFERRAL_REWARD), str(DEFAULT_MIN_WITHDRAW_TON))

        await conn.execute("""
            CREATE TABLE IF NOT EXISTS force_channels (
                id SERIAL PRIMARY KEY, chat_id TEXT UNIQUE NOT NULL, link TEXT NOT NULL, created_at BIGINT DEFAULT 0
            );
        """)
        existing_fc = await conn.fetchval("SELECT COUNT(*) FROM force_channels")
        if existing_fc == 0 and INITIAL_MANDATORY_CHANNEL:
            await conn.execute("""
                INSERT INTO force_channels (chat_id, link, created_at)
                VALUES ($1, $2, $3) ON CONFLICT (chat_id) DO NOTHING
            """, INITIAL_MANDATORY_CHANNEL, INITIAL_MANDATORY_CHANNEL_LINK, int(time.time()))

        await conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id BIGINT PRIMARY KEY, username TEXT, first_name TEXT, phone_number TEXT,
                olk_balance DOUBLE PRECISION DEFAULT 0.0, ton_balance DOUBLE PRECISION DEFAULT 0.0,
                last_claim BIGINT DEFAULT 0, referred_by BIGINT DEFAULT NULL, ref_reward_claimed INTEGER DEFAULT 0,
                mining_speed DOUBLE PRECISION DEFAULT 0.21, miner_level INTEGER DEFAULT 1,
                last_mining_timestamp BIGINT DEFAULT 0, session_start_timestamp BIGINT DEFAULT 0,
                session_active INTEGER DEFAULT 0, tasks_completed TEXT DEFAULT '[]',
                group_tasks_completed TEXT DEFAULT '[]', bot_tasks_completed TEXT DEFAULT '[]',
                saved_wallet TEXT DEFAULT NULL, ip_address TEXT DEFAULT NULL, device_fingerprint TEXT DEFAULT NULL,
                is_banned INTEGER DEFAULT 0, ban_reason TEXT DEFAULT NULL, activated_miner INTEGER DEFAULT 0,
                is_whitelisted INTEGER DEFAULT 0
            );
        """)
        await conn.execute("UPDATE users SET mining_speed = 0.21 WHERE miner_level = 1;")
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS ad_rewards_log (
                user_id BIGINT PRIMARY KEY, last_claimed_at BIGINT DEFAULT 0, total_claims INTEGER DEFAULT 0
            );
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS bot_admins (
                user_id BIGINT PRIMARY KEY, can_manage_withdrawals INTEGER DEFAULT 1,
                can_manage_tasks INTEGER DEFAULT 0, can_broadcast INTEGER DEFAULT 0,
                can_ban_users INTEGER DEFAULT 0, created_at BIGINT DEFAULT 0
            );
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS promo_codes (
                id SERIAL PRIMARY KEY, code TEXT UNIQUE, reward DOUBLE PRECISION DEFAULT 100.0,
                max_uses INTEGER DEFAULT 0, current_uses INTEGER DEFAULT 0, created_at BIGINT DEFAULT 0,
                is_active INTEGER DEFAULT 1
            );
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS promo_claims (
                user_id BIGINT, code_id INTEGER, claimed_at BIGINT, PRIMARY KEY (user_id, code_id)
            );
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS dynamic_tasks (
                id SERIAL PRIMARY KEY, title TEXT, channel_id TEXT, link TEXT,
                reward DOUBLE PRECISION DEFAULT 10.0, max_users INTEGER DEFAULT 0,
                current_completions INTEGER DEFAULT 0, is_active INTEGER DEFAULT 1
            );
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS dynamic_group_tasks (
                id SERIAL PRIMARY KEY, title TEXT, group_id TEXT, link TEXT,
                reward DOUBLE PRECISION DEFAULT 10.0, max_users INTEGER DEFAULT 0,
                current_completions INTEGER DEFAULT 0, is_active INTEGER DEFAULT 1
            );
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS dynamic_bot_tasks (
                id SERIAL PRIMARY KEY, title TEXT, link TEXT,
                reward DOUBLE PRECISION DEFAULT 10.0, max_users INTEGER DEFAULT 0,
                current_completions INTEGER DEFAULT 0, is_active INTEGER DEFAULT 1
            );
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS withdrawals (
                id SERIAL PRIMARY KEY, user_id BIGINT, amount_ton DOUBLE PRECISION,
                wallet_address TEXT, memo TEXT DEFAULT NULL, status TEXT DEFAULT 'PENDING',
                created_at BIGINT DEFAULT 0
            );
        """)
        await conn.execute("""
            DO $$ BEGIN
                IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='withdrawals' AND column_name='memo') THEN
                    ALTER TABLE withdrawals ADD COLUMN memo TEXT DEFAULT NULL;
                END IF;
            END $$;
        """)

async def get_force_channels():
    async with db_pool.acquire() as conn:
        rows = await conn.fetch("SELECT id, chat_id, link FROM force_channels ORDER BY id ASC")
        return [dict(r) for r in rows]

async def get_setting_float(key: str, default: float) -> float:
    async with db_pool.acquire() as conn:
        val = await conn.fetchval("SELECT value FROM system_settings WHERE key = $1", key)
        try:
            return float(str(val).replace(",", ".")) if val is not None else default
        except ValueError:
            return default

async def set_setting_value(key: str, value: str) -> None:
    async with db_pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO system_settings (key, value) VALUES ($1, $2)
            ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value
        """, key, value)

async def get_referral_reward() -> float: return await get_setting_float("referral_reward", DEFAULT_REFERRAL_REWARD)
async def get_min_withdraw_ton() -> float: return await get_setting_float("min_withdraw_ton", DEFAULT_MIN_WITHDRAW_TON)
async def is_maintenance_active() -> bool:
    async with db_pool.acquire() as conn:
        return str(await conn.fetchval("SELECT value FROM system_settings WHERE key = 'maintenance_mode'")) == "1"

async def get_admin_permissions(user_id: int):
    if user_id == SUPER_ADMIN_ID:
        return {"is_super": True, "can_manage_withdrawals": True, "can_manage_tasks": True, "can_broadcast": True, "can_ban_users": True}
    async with db_pool.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM bot_admins WHERE user_id = $1", user_id)
        if row:
            return {
                "is_super": False,
                "can_manage_withdrawals": bool(row["can_manage_withdrawals"]),
                "can_manage_tasks": bool(row["can_manage_tasks"]),
                "can_broadcast": bool(row["can_broadcast"]),
                "can_ban_users": bool(row["can_ban_users"])
            }
    return None

async def check_multi_account_fraud(conn, user_id: int, fp: str, ip: str, wallet: str = None) -> tuple[bool, str]:
    u_row = await conn.fetchrow("SELECT is_whitelisted FROM users WHERE user_id = $1", user_id)
    if u_row and u_row["is_whitelisted"] == 1:
        return False, ""
    if ip and await conn.fetchval("SELECT 1 FROM users WHERE ip_address = $1 AND is_banned = 1 LIMIT 1", ip):
        return True, "محظور: شبكة إنترنت مرتبطة بحساب مخالف سابقاً"
    if fp and await conn.fetchval("SELECT user_id FROM users WHERE device_fingerprint = $1 AND user_id != $2 AND is_whitelisted = 0 LIMIT 1", fp, user_id):
        return True, "كشف استنساخ أو تعدد حسابات من نفس الجهاز"
    if wallet and await conn.fetchval("SELECT user_id FROM users WHERE saved_wallet = $1 AND user_id != $2 AND is_whitelisted = 0 LIMIT 1", wallet, user_id):
        return True, "كشف ربط نفس المحفظة في أكثر من حساب"
    return False, ""

async def check_user_channel_subscribed(user_id: int) -> bool:
    channels = await get_force_channels()
    if not channels:
        return True

    now = time.monotonic()
    for ch in channels:
        raw_chat = str(ch.get("chat_id", "")).strip()
        if not raw_chat:
            continue

        cache_key = (user_id, raw_chat)
        cached = _sub_cache.get(cache_key)
        if cached and (now - cached[1]) < SUB_CACHE_TTL:
            if not cached[0]:
                return False
            continue

        target = _parse_chat_target(raw_chat)
        try:
            member = await bot.get_chat_member(chat_id=target, user_id=user_id)
            is_ok = member.status not in ["left", "kicked"]
            _sub_cache[cache_key] = (is_ok, now)
            if not is_ok:
                return False
        except Exception as e:
            err_msg = str(e).lower()
            print(f"[SUB CHECK ERROR] chat={raw_chat} user={user_id}: {e}")
            if any(k in err_msg for k in ("flood control", "too many requests", "bad gateway")):
                if cached is not None:
                    if not cached[0]:
                        return False
                    continue
                continue
            _sub_cache[cache_key] = (False, now + 15)
            return False
    return True

@dp.chat_member()
async def on_user_leave_chat(event: ChatMemberUpdated):
    try:
        if event.old_chat_member.status in ["member", "administrator", "creator"] and event.new_chat_member.status in ["left", "kicked"]:
            user_id = event.from_user.id
            chat_id_str = str(event.chat.id)
            chat_username = f"@{event.chat.username}" if event.chat.username else ""
            async with db_pool.acquire() as conn:
                c_task = await conn.fetchrow("SELECT id, reward, title FROM dynamic_tasks WHERE channel_id = $1 OR (channel_id = $2 AND $2 != '')", chat_id_str, chat_username)
                if c_task:
                    u_row = await conn.fetchrow("SELECT tasks_completed, olk_balance FROM users WHERE user_id = $1", user_id)
                    completed = json.loads(u_row["tasks_completed"]) if u_row and u_row["tasks_completed"] else []
                    if c_task["id"] in completed:
                        completed.remove(c_task["id"])
                        new_bal = max(0.0, u_row["olk_balance"] - c_task["reward"])
                        await conn.execute("UPDATE users SET olk_balance = $1, tasks_completed = $2 WHERE user_id = $3", new_bal, json.dumps(completed), user_id)
                        await conn.execute("UPDATE dynamic_tasks SET current_completions = GREATEST(0, current_completions - 1) WHERE id = $1", c_task["id"])
                        try:
                            await bot.send_message(user_id, f"⚠️ تم خصم <b>-{c_task['reward']:.0f} OLK</b> لمغادرة <b>{html.escape(c_task['title'])}</b>.", parse_mode="HTML")
                        except Exception:
                            pass
    except Exception as e:
        print(f"Error handling chat member update: {e}")

async def api_manifest(request): return web.json_response(TON_MANIFEST)
async def api_force_channels(request): return web.json_response({"ok": True, "channels": await get_force_channels()})

async def api_claim_ad_reward(request):
    try:
        data = await request.json()
        tg_user = validate_telegram_data(data.get("initData", ""))
        if not tg_user:
            return web.json_response({"ok": False, "msg": "طلب غير مصرح به"})
        user_id = tg_user["id"]
        now = int(time.time())
        if await is_maintenance_active() and not await get_admin_permissions(user_id):
            return web.json_response({"ok": False, "msg": "المنظومة قيد الصيانة مؤقتاً"})
        if not await check_user_channel_subscribed(user_id):
            return web.json_response({"ok": False, "msg": "يجب الاشتراك بالقناة الإجبارية أولاً"})
        async with db_pool.acquire() as conn:
            async with conn.transaction():
                u = await conn.fetchrow("SELECT is_banned, olk_balance FROM users WHERE user_id = $1 FOR UPDATE", user_id)
                if not u or u["is_banned"] == 1:
                    return web.json_response({"ok": False, "msg": "الحساب غير مؤهل"})
                log = await conn.fetchrow("SELECT last_claimed_at FROM ad_rewards_log WHERE user_id = $1 FOR UPDATE", user_id)
                if log and (now - (log["last_claimed_at"] or 0)) < AD_COOLDOWN_SEC:
                    rem = AD_COOLDOWN_SEC - (now - log["last_claimed_at"])
                    return web.json_response({"ok": False, "msg": f"انتظر {rem} ثانية قبل الإعلان التالي"})
                new_bal = (u["olk_balance"] or 0.0) + AD_REWARD_OLK
                await conn.execute("UPDATE users SET olk_balance = $1 WHERE user_id = $2", new_bal, user_id)
                await conn.execute("""
                    INSERT INTO ad_rewards_log (user_id, last_claimed_at, total_claims)
                    VALUES ($1, $2, 1)
                    ON CONFLICT (user_id) DO UPDATE SET
                        last_claimed_at = EXCLUDED.last_claimed_at,
                        total_claims = ad_rewards_log.total_claims + 1
                """, user_id, now)
        return web.json_response({"ok": True, "olk_balance": new_bal, "msg": f"✅ تم إضافة +{AD_REWARD_OLK:g} OLK!"})
    except Exception as e:
        return web.json_response({"ok": False, "msg": str(e)})

async def api_save_wallet(request):
    try:
        data = await request.json()
        tg_user = validate_telegram_data(data.get("initData", ""))
        if not tg_user: return web.json_response({"ok": False, "msg": "Unauthorized"})
        user_id = tg_user["id"]
        friendly_address = raw_to_user_friendly(str(data.get("address", "")).strip())
        if str(data.get("chain", "-239")) != "-239": return web.json_response({"ok": False, "msg": "Mainnet only"})
        fp = str(data.get("fingerprint", ""))
        client_ip = request.headers.get("X-Forwarded-For", request.remote)
        async with db_pool.acquire() as conn:
            is_fraud, reason = await check_multi_account_fraud(conn, user_id, fp, client_ip, friendly_address)
            if is_fraud:
                await conn.execute("UPDATE users SET is_banned = 1, ban_reason = $1 WHERE user_id = $2", reason, user_id)
                return web.json_response({"ok": False, "msg": reason})
            await conn.execute("UPDATE users SET saved_wallet = $1, device_fingerprint = $2, ip_address = $3 WHERE user_id = $4", friendly_address, fp, client_ip, user_id)
        return web.json_response({"ok": True, "address": friendly_address})
    except Exception as e:
        return web.json_response({"ok": False, "msg": str(e)})

async def api_redeem_promo(request):
    try:
        data = await request.json()
        tg_user = validate_telegram_data(data.get("initData", ""))
        if not tg_user: return web.json_response({"ok": False, "msg": "Unauthorized"})
        user_id = tg_user["id"]
        code = str(data.get("code", "")).strip().upper()
        now = int(time.time())
        async with db_pool.acquire() as conn:
            promo = await conn.fetchrow("SELECT * FROM promo_codes WHERE code = $1 AND is_active = 1", code)
            if not promo: return web.json_response({"ok": False, "msg": "الرمز غير صحيح"})
            if promo["max_uses"] > 0 and promo["current_uses"] >= promo["max_uses"]: return web.json_response({"ok": False, "msg": "انتهى الكود"})
            if await conn.fetchval("SELECT 1 FROM promo_claims WHERE user_id = $1 AND code_id = $2", user_id, promo["id"]):
                return web.json_response({"ok": False, "msg": "تم استخدامه مسبقاً"})
            await conn.execute("INSERT INTO promo_claims (user_id, code_id, claimed_at) VALUES ($1, $2, $3)", user_id, promo["id"], now)
            await conn.execute("UPDATE promo_codes SET current_uses = current_uses + 1 WHERE id = $1", promo["id"])
            await conn.execute("UPDATE users SET olk_balance = olk_balance + $1 WHERE user_id = $2", promo["reward"], user_id)
            new_bal = await conn.fetchval("SELECT olk_balance FROM users WHERE user_id = $1", user_id)
        return web.json_response({"ok": True, "olk_balance": new_bal, "msg": f"+{promo['reward']:.0f} OLK"})
    except Exception as e:
        return web.json_response({"ok": False, "msg": str(e)})

async def api_get_referrals(request):
    try:
        tg_user = validate_telegram_data(request.query.get("initData", ""))
        if not tg_user: return web.json_response({"ok": False, "msg": "Unauthorized"})
        referral_reward = await get_referral_reward()
        async with db_pool.acquire() as conn:
            rows = await conn.fetch("SELECT user_id, username, first_name, ref_reward_claimed FROM users WHERE referred_by = $1 ORDER BY user_id DESC", tg_user["id"])
            refs = [{"user_id": r["user_id"], "username": r["username"] or "", "name": r["first_name"] or "User", "is_active": bool(r["ref_reward_claimed"] == 1)} for r in rows]
            active_count = sum(1 for r in refs if r["is_active"])
        return web.json_response({"ok": True, "total_count": len(refs), "active_count": active_count, "earned_olk": active_count * referral_reward, "referral_reward": referral_reward, "referrals": refs})
    except Exception as e:
        return web.json_response({"ok": False, "msg": str(e)})

async def api_get_tasks(request):
    try:
        tg_user = validate_telegram_data(request.query.get("initData", ""))
        if not tg_user: return web.json_response({"ok": False, "msg": "Unauthorized"})
        async with db_pool.acquire() as conn:
            tasks = [dict(r) for r in await conn.fetch("SELECT id, title, channel_id, link, reward, max_users, current_completions FROM dynamic_tasks WHERE is_active = 1 AND (max_users = 0 OR current_completions < max_users) ORDER BY id DESC")]
            group_tasks = [dict(r) for r in await conn.fetch("SELECT id, title, group_id, link, reward, max_users, current_completions FROM dynamic_group_tasks WHERE is_active = 1 AND (max_users = 0 OR current_completions < max_users) ORDER BY id DESC")]
            bot_tasks = [dict(r) for r in await conn.fetch("SELECT id, title, link, reward, max_users, current_completions FROM dynamic_bot_tasks WHERE is_active = 1 AND (max_users = 0 OR current_completions < max_users) ORDER BY id DESC")]
            u_row = await conn.fetchrow("SELECT tasks_completed, group_tasks_completed, bot_tasks_completed FROM users WHERE user_id = $1", tg_user["id"])
        return web.json_response({
            "ok": True, "tasks": tasks, "group_tasks": group_tasks, "bot_tasks": bot_tasks,
            "completed_ids": json.loads(u_row["tasks_completed"]) if u_row and u_row["tasks_completed"] else [],
            "completed_group_ids": json.loads(u_row["group_tasks_completed"]) if u_row and u_row["group_tasks_completed"] else [],
            "completed_bot_ids": json.loads(u_row["bot_tasks_completed"]) if u_row and u_row["bot_tasks_completed"] else []
        })
    except Exception as e:
        return web.json_response({"ok": False, "msg": str(e)})

async def api_get_user(request):
    try:
        tg_user = validate_telegram_data(request.query.get("initData", ""))
        if not tg_user:
            return web.json_response({"ok": False, "banned": True, "ban_reason": "فتح التطبيق من متصفح خارجي"})
        user_id = tg_user["id"]
        fp = str(request.query.get("fp", ""))
        client_ip = request.headers.get("X-Forwarded-For", request.remote)
        now = int(time.time())
        referral_reward = await get_referral_reward()
        min_withdraw_ton = await get_min_withdraw_ton()
        if await is_maintenance_active() and not await get_admin_permissions(user_id):
            return web.json_response({"ok": False, "maintenance": True, "referral_reward": referral_reward, "min_withdraw_ton": min_withdraw_ton})
        is_sub = await check_user_channel_subscribed(user_id)
        async with db_pool.acquire() as conn:
            is_fraud, reason = await check_multi_account_fraud(conn, user_id, fp, client_ip)
            if is_fraud:
                await conn.execute("UPDATE users SET is_banned = 1, ban_reason = $1 WHERE user_id = $2", reason, user_id)
            row = await conn.fetchrow("""
                SELECT is_banned, ban_reason, olk_balance, ton_balance, mining_speed, miner_level,
                       saved_wallet, activated_miner, session_start_timestamp, session_active
                FROM users WHERE user_id = $1
            """, user_id)
            if row and row["is_banned"] == 1:
                return web.json_response({"ok": False, "banned": True, "ban_reason": row["ban_reason"], "referral_reward": referral_reward, "min_withdraw_ton": min_withdraw_ton})
            if not is_sub:
                return web.json_response({"ok": True, "need_sub": True, "referral_reward": referral_reward, "min_withdraw_ton": min_withdraw_ton})
            if row:
                if row["activated_miner"] == 0:
                    await conn.execute("UPDATE users SET activated_miner = 1, device_fingerprint = $1, ip_address = $2 WHERE user_id = $3", fp, client_ip, user_id)
                return web.json_response({
                    "ok": True, "maintenance": False, "need_sub": False, "banned": False,
                    "olk_balance": row["olk_balance"], "ton_balance": row["ton_balance"],
                    "mining_speed": row["mining_speed"] or DEFAULT_SPEED, "miner_level": row["miner_level"],
                    "saved_wallet": raw_to_user_friendly(row["saved_wallet"]),
                    "session_start_timestamp": row["session_start_timestamp"] or 0,
                    "session_active": bool(row["session_active"]),
                    "referral_reward": referral_reward, "min_withdraw_ton": min_withdraw_ton
                })
            await conn.execute("""
                INSERT INTO users (user_id, last_mining_timestamp, mining_speed, olk_balance, activated_miner, device_fingerprint, ip_address)
                VALUES ($1, $2, $3, 0.0, 1, $4, $5) ON CONFLICT (user_id) DO NOTHING
            """, user_id, now, DEFAULT_SPEED, fp, client_ip)
            return web.json_response({
                "ok": True, "maintenance": False, "need_sub": False, "banned": False,
                "olk_balance": 0.0, "ton_balance": 0.0, "mining_speed": DEFAULT_SPEED, "miner_level": 1,
                "saved_wallet": None, "session_start_timestamp": 0, "session_active": False,
                "referral_reward": referral_reward, "min_withdraw_ton": min_withdraw_ton
            })
    except Exception as e:
        return web.json_response({"ok": False, "msg": str(e)})

async def api_start_mining_session(request):
    try:
        data = await request.json()
        tg_user = validate_telegram_data(data.get("initData", ""))
        if not tg_user: return web.json_response({"ok": False, "msg": "Unauthorized"})
        user_id = tg_user["id"]
        if await is_maintenance_active() and not await get_admin_permissions(user_id):
            return web.json_response({"ok": False, "msg": "المنظومة قيد الصيانة"})
        if not await check_user_channel_subscribed(user_id):
            return web.json_response({"ok": False, "msg": "يجب الاشتراك بالقناة الإجبارية"})
        fp = str(data.get("fingerprint", ""))
        client_ip = request.headers.get("X-Forwarded-For", request.remote)
        now = int(time.time())
        referral_reward = await get_referral_reward()
        async with db_pool.acquire() as conn:
            is_fraud, reason = await check_multi_account_fraud(conn, user_id, fp, client_ip)
            if is_fraud:
                await conn.execute("UPDATE users SET is_banned = 1, ban_reason = $1 WHERE user_id = $2", reason, user_id)
                return web.json_response({"ok": False, "msg": reason})
            await conn.execute("UPDATE users SET session_start_timestamp = $1, session_active = 1, device_fingerprint = $2, ip_address = $3 WHERE user_id = $4", now, fp, client_ip, user_id)
            row = await conn.fetchrow("SELECT referred_by, ref_reward_claimed FROM users WHERE user_id = $1", user_id)
            if row and row["referred_by"] and row["ref_reward_claimed"] == 0:
                ref_by = row["referred_by"]
                await conn.execute("UPDATE users SET olk_balance = olk_balance + $1 WHERE user_id = $2", referral_reward, ref_by)
                await conn.execute("UPDATE users SET ref_reward_claimed = 1 WHERE user_id = $1", user_id)
        return web.json_response({"ok": True, "session_start_timestamp": now})
    except Exception as e:
        return web.json_response({"ok": False, "msg": str(e)})

async def api_claim_session_rewards(request):
    try:
        data = await request.json()
        tg_user = validate_telegram_data(data.get("initData", ""))
        if not tg_user: return web.json_response({"ok": False, "msg": "Unauthorized"})
        user_id = tg_user["id"]
        now = int(time.time())
        async with db_pool.acquire() as conn:
            async with conn.transaction():
                row = await conn.fetchrow("SELECT olk_balance, session_active, session_start_timestamp, mining_speed FROM users WHERE user_id = $1 FOR UPDATE", user_id)
                if not row or not row["session_active"]: return web.json_response({"ok": False, "msg": "لا توجد جلسة نشطة"})
                elapsed = min(max(0, now - (row["session_start_timestamp"] or 0)), 8 * 3600)
                reward = elapsed * ((row["mining_speed"] or DEFAULT_SPEED) * 0.000030 * 10 * 1.2)
                new_bal = row["olk_balance"] + reward
                await conn.execute("UPDATE users SET olk_balance = $1, session_active = 0, session_start_timestamp = 0 WHERE user_id = $2", new_bal, user_id)
        return web.json_response({"ok": True, "olk_balance": new_bal, "claimed": reward})
    except Exception as e:
        return web.json_response({"ok": False, "msg": str(e)})

async def api_upgrade_rig_ton_direct(request):
    try:
        data = await request.json()
        tg_user = validate_telegram_data(data.get("initData", ""))
        if not tg_user: return web.json_response({"ok": False, "msg": "Unauthorized"})
        cost_ton = float(data.get("cost_ton", 0))
        if cost_ton not in VALID_PLANS_TON: return web.json_response({"ok": False, "msg": "باقة غير صالحة"})
        async with db_pool.acquire() as conn:
            async with conn.transaction():
                row = await conn.fetchrow("SELECT mining_speed, miner_level FROM users WHERE user_id = $1 FOR UPDATE", tg_user["id"])
                new_speed = row["mining_speed"] + VALID_PLANS_TON[cost_ton]
                await conn.execute("UPDATE users SET mining_speed = $1, miner_level = $2 WHERE user_id = $3", new_speed, row["miner_level"] + 1, tg_user["id"])
        return web.json_response({"ok": True, "mining_speed": new_speed})
    except Exception as e:
        return web.json_response({"ok": False, "msg": str(e)})

async def api_upgrade_rig_olk(request):
    try:
        data = await request.json()
        tg_user = validate_telegram_data(data.get("initData", ""))
        if not tg_user: return web.json_response({"ok": False, "msg": "Unauthorized"})
        cost_olk = float(data.get("cost_olk", 0))
        if cost_olk not in VALID_PLANS_OLK: return web.json_response({"ok": False, "msg": "باقة غير صالحة"})
        async with db_pool.acquire() as conn:
            async with conn.transaction():
                row = await conn.fetchrow("SELECT olk_balance, mining_speed, miner_level FROM users WHERE user_id = $1 FOR UPDATE", tg_user["id"])
                if not row or row["olk_balance"] < cost_olk: return web.json_response({"ok": False, "msg": "رصيد غير كافٍ"})
                new_olk = row["olk_balance"] - cost_olk
                new_speed = row["mining_speed"] + VALID_PLANS_OLK[cost_olk]
                await conn.execute("UPDATE users SET olk_balance = $1, mining_speed = $2, miner_level = $3 WHERE user_id = $4", new_olk, new_speed, row["miner_level"] + 1, tg_user["id"])
        return web.json_response({"ok": True, "olk_balance": new_olk, "mining_speed": new_speed})
    except Exception as e:
        return web.json_response({"ok": False, "msg": str(e)})

async def api_convert(request):
    try:
        data = await request.json()
        tg_user = validate_telegram_data(data.get("initData", ""))
        if not tg_user: return web.json_response({"ok": False, "msg": "Unauthorized"})
        amt = float(data.get("amount", 0))
        async with db_pool.acquire() as conn:
            async with conn.transaction():
                row = await conn.fetchrow("SELECT olk_balance, ton_balance FROM users WHERE user_id = $1 FOR UPDATE", tg_user["id"])
                if not row or row["olk_balance"] < amt or amt <= 0: return web.json_response({"ok": False, "msg": "رصيد غير كافٍ"})
                new_olk = row["olk_balance"] - amt
                new_ton = row["ton_balance"] + (amt / CONVERSION_RATE)
                await conn.execute("UPDATE users SET olk_balance = $1, ton_balance = $2 WHERE user_id = $3", new_olk, new_ton, tg_user["id"])
        return web.json_response({"ok": True, "olk_balance": new_olk, "ton_balance": new_ton})
    except Exception as e:
        return web.json_response({"ok": False, "msg": str(e)})

async def api_withdraw(request):
    try:
        data = await request.json()
        tg_user = validate_telegram_data(data.get("initData", ""))
        if not tg_user: return web.json_response({"ok": False, "msg": "Unauthorized"})
        user_id = tg_user["id"]
        friendly_address = raw_to_user_friendly(str(data.get("address", "")).strip())
        memo = str(data.get("memo", "")).strip()
        amt = float(data.get("amount_ton", 0))
        min_w = await get_min_withdraw_ton()
        if not friendly_address or amt < min_w: return web.json_response({"ok": False, "msg": f"الحد الأدنى {min_w} TON"})
        async with db_pool.acquire() as conn:
            async with conn.transaction():
                u = await conn.fetchrow("SELECT is_banned, ton_balance FROM users WHERE user_id = $1 FOR UPDATE", user_id)
                if not u or u["is_banned"] == 1 or u["ton_balance"] < amt: return web.json_response({"ok": False, "msg": "غير مؤهل أو الرصيد غير كافٍ"})
                rem = u["ton_balance"] - amt
                w_id = await conn.fetchval("INSERT INTO withdrawals (user_id, amount_ton, wallet_address, memo, created_at) VALUES ($1, $2, $3, $4, $5) RETURNING id", user_id, amt, friendly_address, memo or None, int(time.time()))
                await conn.execute("UPDATE users SET ton_balance = $1, saved_wallet = $2 WHERE user_id = $3", rem, friendly_address, user_id)
            admin_ids = {SUPER_ADMIN_ID} | {r["user_id"] for r in await conn.fetch("SELECT user_id FROM bot_admins WHERE can_manage_withdrawals = 1")}
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="✅ موافقة", callback_data=f"adm_app_{w_id}"), InlineKeyboardButton(text="❌ رفض", callback_data=f"adm_rej_{w_id}")]])
        admin_withdrawal_messages[w_id] = []
        for aid in admin_ids:
            try:
                m = await bot.send_message(aid, f"🚨 طلب سحب #{w_id}\n👤 <code>{user_id}</code>\n💎 <code>{amt:.4f} TON</code>\n📫 <code>{friendly_address}</code>", reply_markup=kb, parse_mode="HTML")
                admin_withdrawal_messages[w_id].append((aid, m.message_id))
            except Exception:
                pass
        return web.json_response({"ok": True, "remaining_ton": rem})
    except Exception as e:
        return web.json_response({"ok": False, "msg": str(e)})

async def api_verify_channel_task(request):
    try:
        data = await request.json()
        tg_user = validate_telegram_data(data.get("initData", ""))
        if not tg_user: return web.json_response({"ok": False, "msg": "Unauthorized"})
        task_id = int(data.get("task_id"))
        async with db_pool.acquire() as conn:
            async with conn.transaction():
                task = await conn.fetchrow("SELECT * FROM dynamic_tasks WHERE id = $1 AND is_active = 1 FOR UPDATE", task_id)
                if not task: return web.json_response({"ok": False, "msg": "غير متوفرة"})
                u = await conn.fetchrow("SELECT tasks_completed FROM users WHERE user_id = $1 FOR UPDATE", tg_user["id"])
                tasks = json.loads(u["tasks_completed"]) if u and u["tasks_completed"] else []
                if task_id in tasks: return web.json_response({"ok": False, "msg": "تم استلامها مسبقاً"})
                member = await bot.get_chat_member(_parse_chat_target(task["channel_id"]), tg_user["id"])
                if member.status in ["left", "kicked"]: return web.json_response({"ok": False, "msg": "❌ لم تنضم بعد"})
                tasks.append(task_id)
                await conn.execute("UPDATE users SET olk_balance = olk_balance + $1, tasks_completed = $2 WHERE user_id = $3", task["reward"], json.dumps(tasks), tg_user["id"])
                await conn.execute("UPDATE dynamic_tasks SET current_completions = current_completions + 1 WHERE id = $1", task_id)
        return web.json_response({"ok": True, "reward": task["reward"], "msg": f"✅ +{task['reward']:.0f} OLK"})
    except Exception as e:
        return web.json_response({"ok": False, "msg": str(e)})

async def api_verify_group_task(request):
    try:
        data = await request.json()
        tg_user = validate_telegram_data(data.get("initData", ""))
        if not tg_user: return web.json_response({"ok": False, "msg": "Unauthorized"})
        task_id = int(data.get("task_id"))
        async with db_pool.acquire() as conn:
            async with conn.transaction():
                task = await conn.fetchrow("SELECT * FROM dynamic_group_tasks WHERE id = $1 AND is_active = 1 FOR UPDATE", task_id)
                if not task: return web.json_response({"ok": False, "msg": "غير متوفرة"})
                u = await conn.fetchrow("SELECT group_tasks_completed FROM users WHERE user_id = $1 FOR UPDATE", tg_user["id"])
                tasks = json.loads(u["group_tasks_completed"]) if u and u["group_tasks_completed"] else []
                if task_id in tasks: return web.json_response({"ok": False, "msg": "تم استلامها مسبقاً"})
                member = await bot.get_chat_member(_parse_chat_target(task["group_id"]), tg_user["id"])
                if member.status in ["left", "kicked"]: return web.json_response({"ok": False, "msg": "❌ لم تنضم بعد"})
                tasks.append(task_id)
                await conn.execute("UPDATE users SET olk_balance = olk_balance + $1, group_tasks_completed = $2 WHERE user_id = $3", task["reward"], json.dumps(tasks), tg_user["id"])
                await conn.execute("UPDATE dynamic_group_tasks SET current_completions = current_completions + 1 WHERE id = $1", task_id)
        return web.json_response({"ok": True, "reward": task["reward"], "msg": f"✅ +{task['reward']:.0f} OLK"})
    except Exception as e:
        return web.json_response({"ok": False, "msg": str(e)})

async def api_verify_bot_task(request):
    try:
        data = await request.json()
        tg_user = validate_telegram_data(data.get("initData", ""))
        if not tg_user: return web.json_response({"ok": False, "msg": "Unauthorized"})
        task_id = int(data.get("task_id"))
        async with db_pool.acquire() as conn:
            async with conn.transaction():
                task = await conn.fetchrow("SELECT * FROM dynamic_bot_tasks WHERE id = $1 AND is_active = 1 FOR UPDATE", task_id)
                if not task: return web.json_response({"ok": False, "msg": "غير متوفرة"})
                u = await conn.fetchrow("SELECT bot_tasks_completed FROM users WHERE user_id = $1 FOR UPDATE", tg_user["id"])
                tasks = json.loads(u["bot_tasks_completed"]) if u and u["bot_tasks_completed"] else []
                if task_id in tasks: return web.json_response({"ok": False, "msg": "تم استلامها مسبقاً"})
                tasks.append(task_id)
                await conn.execute("UPDATE users SET olk_balance = olk_balance + $1, bot_tasks_completed = $2 WHERE user_id = $3", task["reward"], json.dumps(tasks), tg_user["id"])
                await conn.execute("UPDATE dynamic_bot_tasks SET current_completions = current_completions + 1 WHERE id = $1", task_id)
        return web.json_response({"ok": True, "reward": task["reward"], "msg": f"✅ +{task['reward']:.0f} OLK"})
    except Exception as e:
        return web.json_response({"ok": False, "msg": str(e)})

def build_combined_start_keyboard(user_id: int, perms: dict | None):
    rows = [[InlineKeyboardButton(text="⚡ فتح محطة التعدين السحابية (Play Now) 🚀", web_app=WebAppInfo(url=WEBAPP_URL))]]
    if perms:
        rows.append([InlineKeyboardButton(text="👑 فتح لوحة التحكم الإدارية (Admin Panel)", callback_data="adm_home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)

@dp.message(CommandStart())
async def start_handler(message: Message, command: CommandObject, state: FSMContext):
    await state.clear()
    user_id = message.from_user.id
    username = (message.from_user.username or "").lower().replace("@", "")
    first_name = message.from_user.first_name or "User"
    now = int(time.time())
    async with db_pool.acquire() as conn:
        user = await conn.fetchrow("SELECT is_banned, ban_reason FROM users WHERE user_id = $1", user_id)
        if user and user["is_banned"] == 1:
            await message.answer(f"⛔ هذا الحساب محظور: {user['ban_reason']}")
            return
        ref_id = None
        if not user and command.args:
            try:
                cand = int(command.args.replace("ref_", ""))
                if cand != user_id:
                    ref_id = cand
            except ValueError:
                pass
        if not user:
            await conn.execute("INSERT INTO users (user_id, username, first_name, referred_by, last_mining_timestamp, mining_speed, olk_balance, activated_miner) VALUES ($1, $2, $3, $4, $5, $6, 0.0, 0) ON CONFLICT (user_id) DO NOTHING", user_id, username, first_name, ref_id, now, DEFAULT_SPEED)
        else:
            await conn.execute("UPDATE users SET username = $1, first_name = $2 WHERE user_id = $3", username, first_name, user_id)
    perms = await get_admin_permissions(user_id)
    ref_rew = await get_referral_reward()
    welcome_text = (
        f'<a href="{WELCOME_IMAGE_URL}">&#8288;</a>'
        "🐐⚡ أهلاً بك في عالم <b>OLK VIP CYBER MINING</b> ⚡\n\n"
        f"👥 ادعُ أصدقاءك واكسب مكافأة {ref_rew:g} OLK على الإحالة."
    )
    await message.answer(welcome_text, parse_mode="HTML", reply_markup=build_combined_start_keyboard(user_id, perms), link_preview_options=LinkPreviewOptions(is_disabled=False, url=WELCOME_IMAGE_URL, prefer_small_media=True, show_above_text=True))

@dp.message(Command("admin"))
async def admin_panel(message: Message, state: FSMContext):
    await state.clear()
    perms = await get_admin_permissions(message.from_user.id)
    if not perms: return
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔒 إدارة القنوات الإجبارية", callback_data="adm_force_channels")],
        [InlineKeyboardButton(text="📊 إحصائيات المنظومة", callback_data="adm_stats")]
    ])
    await message.answer("⚡ <b>لوحة التحكم والإدارة</b>", reply_markup=kb, parse_mode="HTML")

@dp.callback_query(F.data == "adm_force_channels")
async def cb_force_channels(callback: CallbackQuery):
    if callback.from_user.id != SUPER_ADMIN_ID: return await callback.answer("⛔", show_alert=True)
    await callback.answer()
    channels = await get_force_channels()
    text = "🔒 <b>القنوات الإجبارية:</b>\n" + "\n".join(f"• <code>{html.escape(c['chat_id'])}</code>" for c in channels)
    rows = [[InlineKeyboardButton(text=f"🗑️ حذف {c['chat_id']}", callback_data=f"adm_del_fc_{c['id']}")] for c in channels]
    rows.append([InlineKeyboardButton(text="➕ إضافة قناة", callback_data="adm_add_fc")])
    await callback.message.edit_text(text, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))

@dp.callback_query(F.data.startswith("adm_del_fc_"))
async def cb_del_fc(callback: CallbackQuery):
    if callback.from_user.id != SUPER_ADMIN_ID: return
    async with db_pool.acquire() as conn:
        await conn.execute("DELETE FROM force_channels WHERE id = $1", int(callback.data.split("_")[-1]))
    _sub_cache.clear()
    await callback.answer("🗑️ تم الحذف", show_alert=True)
    await cb_force_channels(callback)

@dp.callback_query(F.data == "adm_add_fc")
async def cb_add_fc(callback: CallbackQuery, state: FSMContext):
    if callback.from_user.id != SUPER_ADMIN_ID: return
    await callback.answer()
    await callback.message.answer("أرسل معرّف القناة (مثال `@channel`):")
    await state.set_state(ForceChannelStates.waiting_for_chat_id)

@dp.message(ForceChannelStates.waiting_for_chat_id)
async def state_fc_id(message: Message, state: FSMContext):
    await state.update_data(chat_id=message.text.strip())
    await message.answer("أرسل رابط القناة:")
    await state.set_state(ForceChannelStates.waiting_for_link)

@dp.message(ForceChannelStates.waiting_for_link)
async def state_fc_link(message: Message, state: FSMContext):
    data = await state.get_data()
    await state.clear()
    async with db_pool.acquire() as conn:
        await conn.execute("INSERT INTO force_channels (chat_id, link, created_at) VALUES ($1, $2, $3) ON CONFLICT (chat_id) DO UPDATE SET link = EXCLUDED.link", data["chat_id"], message.text.strip(), int(time.time()))
    _sub_cache.clear()
    await message.answer("✅ تمت الإضافة")

@dp.callback_query(F.data == "adm_stats")
async def cb_adm_stats(callback: CallbackQuery):
    if not await get_admin_permissions(callback.from_user.id): return
    await callback.answer()
    async with db_pool.acquire() as conn:
        cnt = await conn.fetchval("SELECT COUNT(*) FROM users")
    await callback.message.edit_text(f"👥 المستخدمون: <code>{cnt}</code>", parse_mode="HTML")

@dp.callback_query(F.data.startswith("adm_app_"))
async def approve_withdraw(callback: CallbackQuery):
    perms = await get_admin_permissions(callback.from_user.id)
    if not perms or not perms.get("can_manage_withdrawals"): return
    w_id = int(callback.data.split("_")[2])
    async with db_pool.acquire() as conn:
        row = await conn.fetchrow("SELECT user_id, amount_ton, wallet_address, status FROM withdrawals WHERE id = $1", w_id)
        if not row or row["status"] != "PENDING": return await callback.answer("⚠️ منفذ مسبقاً", show_alert=True)
        await conn.execute("UPDATE withdrawals SET status = 'APPROVED' WHERE id = $1", w_id)
    await callback.answer("✅ تمت الموافقة")
    try:
        await bot.send_message(row["user_id"], f"🎉 تم دفع <b>{row['amount_ton']:.4f} TON</b>!", parse_mode="HTML")
        await bot.send_message(_parse_chat_target(PROOFS_CHANNEL), f"✅ إثبات سحب #{w_id} | <code>{row['amount_ton']:.4f} TON</code>", parse_mode="HTML")
    except Exception:
        pass

@dp.callback_query(F.data.startswith("adm_rej_"))
async def reject_withdraw(callback: CallbackQuery):
    perms = await get_admin_permissions(callback.from_user.id)
    if not perms or not perms.get("can_manage_withdrawals"): return
    w_id = int(callback.data.split("_")[2])
    async with db_pool.acquire() as conn:
        row = await conn.fetchrow("SELECT user_id, amount_ton, status FROM withdrawals WHERE id = $1", w_id)
        if not row or row["status"] != "PENDING": return await callback.answer("⚠️ منفذ مسبقاً", show_alert=True)
        await conn.execute("UPDATE withdrawals SET status = 'REJECTED' WHERE id = $1", w_id)
    await callback.answer("❌ تم الرفض")
    try:
        await bot.send_message(row["user_id"], f"❌ تم رفض طلب السحب <b>{row['amount_ton']:.4f} TON</b>.", parse_mode="HTML")
    except Exception:
        pass

async def web_handler(request):
    return web.Response(text=MINI_APP_HTML, content_type="text/html")

async def main():
    await init_db()
    print("OLK Cyber Session Engine LIVE...")
    app = web.Application()
    app.router.add_get("/", web_handler)
    app.router.add_get("/tonconnect-manifest.json", api_manifest)
    app.router.add_get("/api/force_channels", api_force_channels)
    app.router.add_get("/api/get_user", api_get_user)
    app.router.add_get("/api/get_tasks", api_get_tasks)
    app.router.add_get("/api/get_referrals", api_get_referrals)
    app.router.add_post("/api/save_wallet", api_save_wallet)
    app.router.add_post("/api/redeem_promo", api_redeem_promo)
    app.router.add_post("/api/claim_ad_reward", api_claim_ad_reward)
    app.router.add_post("/api/start_mining_session", api_start_mining_session)
    app.router.add_post("/api/claim_session_rewards", api_claim_session_rewards)
    app.router.add_post("/api/upgrade_rig_ton_direct", api_upgrade_rig_ton_direct)
    app.router.add_post("/api/upgrade_rig_olk", api_upgrade_rig_olk)
    app.router.add_post("/api/convert", api_convert)
    app.router.add_post("/api/withdraw", api_withdraw)
    app.router.add_post("/api/verify_channel_task", api_verify_channel_task)
    app.router.add_post("/api/verify_group_task", api_verify_group_task)
    app.router.add_post("/api/verify_bot_task", api_verify_bot_task)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", int(os.environ.get("PORT", 8080))).start()
    await dp.start_polling(bot, allowed_updates=["message", "callback_query", "chat_member"])

if __name__ == "__main__":
    asyncio.run(main())
