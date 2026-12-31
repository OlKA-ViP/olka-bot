import asyncio
import asyncpg
import time
import os
import json
import base64
import html
import hmac
import hashlib
import secrets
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

def _env_int(default, *names):
    for n in names:
        v = os.getenv(n)
        if v:
            try:
                return int(float(v))
            except ValueError:
                pass
    return default

ADSGRAM_BLOCK_ID = os.getenv("ADSGRAM_BLOCK_ID", "68506").strip()
try:
    AD_REWARD_OLK = float(os.getenv("AD_REWARD_OLK", "7.0"))
except ValueError:
    AD_REWARD_OLK = 7.0
AD_COOLDOWN_S = _env_int(40, "AD_COOLDOWN_S", "AD_COOLDOWN_SECONDS")
AD_SESSION_TTL = _env_int(600, "AD_WEBHOOK_TTL_SECONDS", "AD_WEBHOOK_TTL_S", "AD_WEBHOOK_TTL")
AD_MIN_WATCH_S = _env_int(5, "AD_MIN_WATCH_S")
AD_WEBHOOK_SECRET = os.getenv("AD_WEBHOOK_SECRET", "").strip()
AD_REQUIRE_WEBHOOK = os.getenv("AD_REQUIRE_WEBHOOK", "0") == "1"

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
<script src="https://sad.adsgram.ai/js/sad.min.js"></script>
  <script src="https://unpkg.com/@tonconnect/ui@latest/dist/tonconnect-ui.min.js"></script>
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
      </div>

      <div class="cyber-promo-capsule">
        <div class="cyber-promo-label">
          <span id="t-ad-title">شاهد إعلاناً واربح</span>
          <span style="font-size:11px; color:var(--text-muted);">+AD_REWARD_PLACEHOLDER OLK • AD_COOLDOWN_PLACEHOLDERs</span>
        </div>
        <button class="btn-main-action" id="btn-watch-ad" onclick="watchAd()">
          <i class="fa-solid fa-circle-play"></i> <span id="t-ad-btn">مشاهدة الإعلان</span>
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
        dir: "rtl",
        btnLang: "EN",
        olkBal: "رصيد OLK الأساسي:",
        tonBal: "رصيد TON (Gram):",
        miningEarnings: "أرباح جلسة التعدين الحالية:",
        btnMine: "تشغيل جلسة التعدين",
        btnClaimAnytime: "المطالبة بالأرباح الآن",
        btnClaimReady: "اكتملت 8 ساعات! طالب بالأرباح",
        statusReady: "متوقف (جاهز لبدء جلسة جديدة)",
        statusActive: "جلسة التعدين نشطة الآن",
        statusClaim: "اكتملت الجلسة! طالب بأرباحك الآن",
        plansTitle: "باقات أجهزة التعدين",
        swapTitle: "صرافة OLK إلى TON",
        swapReceive: "ستحصل على:",
        btnSwap: "تحويل الآن إلى رصيد TON",
        withdrawTitle: "سحب TON إلى محفظتك",
        destWalletLbl: "عنوان محفظة السحب (TON / Gram):",
        memoLbl: "Memo / Tag <span style='color:var(--gold-neon); font-size:10px;'>(إختياري)</span>:",
        memoPlaceholder: "ادخل الـ Memo إن وجد...",
        btnUseConnected: "استخدام المربوطة ⚡",
        minWithdraw: "الحد الأدنى:",
        btnWithdraw: "سحب TON",
        frensTitle: "شبكة التعدين التشاركية",
        frensDesc: "شارك رابط جهازك واحصل على {REF} OLK فور قيام صديقك بالاشتراك في القناة الإجبارية وتشغيل أول جلسة تعدين!",
        btnCopyInvite: "نسخ رابط الدعوة الخاص بي",
        totalInvitesLbl: "إجمالي الإحالات",
        totalRefEarningsLbl: "أرباح الإحالات",
        invitedFriendsLbl: "الأصدقاء المدعوون",
        promoBtn: "تفعيل",
        subtabChannels: "القنوات",
        subtabGroups: "المجموعات",
        subtabBots: "البوتات",
        channelsTitle: "قنوات تيليجرام",
        groupsTitle: "مجموعات تيليجرام",
        botsTitle: "بوتات تيليجرام",
        navMining: "التعدين",
        navRigs: "الأجهزة",
        navWallet: "المحفظة",
        navFrens: "الأصدقاء",
        navTasks: "المهام",
        btnConnect: "اتصال",
        btnConnected: "متصل ✅",
        btnJoin: "انضمام",
        btnVerify: "تحقق",
        btnClaimReward: "استلام",
        btnStartBot: "دخول البوت",
        btnDone: "مكتملة ✅",
        lockTitle: "📢 خطوة أخيرة للتفعيل!",
        lockJoinMandatory: "انضم للقناة الإجبارية",
        lockVerify: "تحقق وتفعيل الآن",
        bannedTitle: "⛔ تم حظر هذا الحساب!"
      },
      en: {
        dir: "ltr",
        btnLang: "عربي",
        olkBal: "Main OLK Balance:",
        tonBal: "TON (Gram) Balance:",
        miningEarnings: "Current Session Rewards:",
        btnMine: "Start Mining Session",
        btnClaimAnytime: "Claim Rewards Now",
        btnClaimReady: "Completed! Claim Rewards",
        statusReady: "Idle (Ready to Start)",
        statusActive: "Mining Session Active",
        statusClaim: "Completed! Claim your rewards",
        plansTitle: "Mining Rig Bundles",
        swapTitle: "Swap OLK to TON",
        swapReceive: "You will receive:",
        btnSwap: "Convert to TON Balance",
        withdrawTitle: "Withdraw TON to Wallet",
        destWalletLbl: "Destination Wallet (TON / Gram):",
        memoLbl: "Memo / Tag <span style='color:var(--gold-neon); font-size:10px;'>(Optional)</span>:",
        memoPlaceholder: "Enter Memo if required...",
        btnUseConnected: "Use Connected ⚡",
        minWithdraw: "Minimum:",
        btnWithdraw: "Withdraw TON",
        frensTitle: "Collaborative Mining Network",
        frensDesc: "Share your referral link and get {REF} OLK once your invited friend joins the mandatory channel and runs their first session!",
        btnCopyInvite: "Copy My Invite Link",
        totalInvitesLbl: "Total Invites",
        totalRefEarningsLbl: "Referral Earnings",
        invitedFriendsLbl: "Invited Friends",
        promoBtn: "APPLY",
        subtabChannels: "Channels",
        subtabGroups: "Groups",
        subtabBots: "Bots",
        channelsTitle: "Telegram Channels",
        groupsTitle: "Telegram Groups",
        botsTitle: "Telegram Bots",
        navMining: "Mining",
        navRigs: "Rigs",
        navWallet: "Wallet",
        navFrens: "Frens",
        navTasks: "Tasks",
        btnConnect: "Connect",
        btnConnected: "Connected ✅",
        btnJoin: "Join",
        btnVerify: "Verify",
        btnClaimReward: "Claim",
        btnStartBot: "Open Bot",
        btnDone: "Completed ✅",
        lockTitle: "📢 One Last Step!",
        lockJoinMandatory: "Join Mandatory Channel",
        lockVerify: "Verify & Activate",
        bannedTitle: "⛔ Account Suspended!"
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

    const adText = {
      ar: { title: "شاهد إعلاناً واربح", btn: "مشاهدة الإعلان", wait: "انتظر", loading: "جارٍ التحميل...",
            ok: "🎉 تمت إضافة", fail: "❌ لم يكتمل الإعلان أو لا يوجد إعلان متاح حالياً.",
            pending: "⏳ بانتظار تأكيد الإعلان، ستضاف المكافأة قريباً." },
      en: { title: "Watch an ad & earn", btn: "Watch Ad", wait: "Wait", loading: "Loading...",
            ok: "🎉 Added", fail: "❌ Ad not completed or no ad available right now.",
            pending: "⏳ Waiting for confirmation, your reward will arrive shortly." }
    };
    let adCooldownEnd = 0, adBusy = false, adController = null;

    function renderAdButton() {
      const t = adText[currentLang] || adText.ar;
      const left = Math.max(0, Math.ceil((adCooldownEnd - Date.now()) / 1000));
      document.getElementById("t-ad-title").innerText = t.title;
      document.getElementById("t-ad-btn").innerText = adBusy ? t.loading : (left ? `${t.wait} ${left}s` : t.btn);
      document.getElementById("btn-watch-ad").disabled = adBusy || left > 0;
    }
    function setAdCooldown(sec) { adCooldownEnd = Date.now() + (sec || 0) * 1000; renderAdButton(); }

    async function adPost(path, extra) {
      const res = await fetch(path, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ initData: rawInitData, fingerprint: currentFingerprint, ...extra })
      });
      return res.json();
    }

    async function watchAd() {
      if (adBusy || Date.now() < adCooldownEnd) return;
      const t = adText[currentLang] || adText.ar;
      adBusy = true; renderAdButton();
      try {
        if (!window.Adsgram) { alert(t.fail); return; }
        const start = await adPost("/api/ad/start", {});
        if (!start.ok) {
          if (start.cooldown_left) setAdCooldown(start.cooldown_left); else alert(start.msg || t.fail);
          return;
        }
        adController = adController || window.Adsgram.init({ blockId: ADSGRAM_BLOCK_ID_PLACEHOLDER });
        await adController.show();
        let data = null;
        for (let i = 0; i < 6; i++) {
          data = await adPost("/api/ad/claim", { nonce: start.nonce });
          if (!data.pending) break;
          await new Promise(r => setTimeout(r, 2000));
        }
        if (data.ok) {
          appOlk = data.olk_balance;
          document.getElementById("olk-bal-val").innerText = appOlk.toFixed(2) + " OLK";
          setAdCooldown(data.cooldown_left);
          alert(`${t.ok} +${data.reward} OLK`);
        } else {
          alert(data.pending ? t.pending : (data.msg || t.fail));
        }
      } catch (e) {
        alert(t.fail);
      } finally {
        adBusy = false; renderAdButton();
      }
    }

    async function loadAdStatus() {
      try {
        const res = await fetch(`/api/ad/status?initData=${encodeURIComponent(rawInitData)}`);
        const d = await res.json();
        if (d.ok) setAdCooldown(d.cooldown_left);
      } catch (e) {}
    }
    setInterval(renderAdButton, 1000);

    function toggleLanguage() {
      applyLanguage(currentLang === "ar" ? "en" : "ar");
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

    let appOlk = 0.0;
    let appTon = 0.0;
    let speed = 0.21;
    let minerLevel = 1;
    let connectedWallet = null;

    let sessionActive = false;
    let sessionStartTs = 0;
    let currentUnclaimed = 0.0;

    const EIGHT_HOURS_SEC = 8 * 3600;

    const tonConnectUI = new TON_CONNECT_UI.TonConnectUI({
      manifestUrl: window.location.origin + '/tonconnect-manifest.json'
    });

    tonConnectUI.onStatusChange(async (wallet) => {
      const t = i18n[currentLang];
      if (wallet) {
        if (wallet.account.chain && String(wallet.account.chain) !== "-239") {
          alert(currentLang === "ar"
            ? "⚠️ تحذير: شبكة Testnet التجريبية غير مقبولة نهائياً! يرجى تحويل المحفظة إلى شبكة TON الرئيسية (Mainnet)."
            : "⚠️ Error: Testnet is blocked! Please switch your wallet to Mainnet.");
          tonConnectUI.disconnect();
          return;
        }

        try {
          connectedWallet = TON_CONNECT_UI.toUserFriendlyAddress(wallet.account.address);
        } catch(e) {
          connectedWallet = wallet.account.address;
        }
        document.getElementById("wallet-addr-text").innerText = connectedWallet.slice(0, 4) + '...' + connectedWallet.slice(-4);
        const b = document.getElementById("wallet-badge-btn");
        b.innerText = t.btnConnected;
        b.classList.add("connected");

        await fetch("/api/save_wallet", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            initData: rawInitData,
            address: connectedWallet,
            fingerprint: currentFingerprint,
            chain: wallet.account.chain
          })
        });
      } else {
        connectedWallet = null;
        document.getElementById("wallet-addr-text").innerText = currentLang === "ar" ? "اضغط لربط المحفظة مباشرة" : "Click to connect wallet";
        const b = document.getElementById("wallet-badge-btn");
        b.innerText = t.btnConnect;
        b.classList.remove("connected");
      }
    });

    function handleWalletClick() {
      if (tonConnectUI.connected) {
        tonConnectUI.disconnect();
      } else {
        tonConnectUI.openModal();
      }
    }

    function useConnectedWalletAsDest() {
      if (!connectedWallet) {
        alert(currentLang === "ar" ? "❌ لم تقم بربط محفظة بعد!" : "❌ No connected wallet found!");
        return;
      }
      document.getElementById("custom-wallet-input").value = connectedWallet;
    }

    async function redeemPromoCode() {
      const code = document.getElementById("promo-code-input").value.trim();
      if (!code) {
        alert(currentLang === "ar" ? "يرجى كتابة رمز الكود أولاً" : "Please enter code first");
        return;
      }
      try {
        const res = await fetch("/api/redeem_promo", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ initData: rawInitData, code: code, fingerprint: currentFingerprint })
        });
        const data = await res.json();
        alert(data.msg);
        if (data.ok) {
          appOlk = data.olk_balance;
          document.getElementById("olk-bal-val").innerText = appOlk.toFixed(2) + " OLK";
          document.getElementById("promo-code-input").value = "";
        }
      } catch (e) {
        alert("Server error");
      }
    }

    async function loadData() {
      try {
        const res = await fetch(`/api/get_user?initData=${encodeURIComponent(rawInitData)}&fp=${currentFingerprint}`);
        const data = await res.json();

        if (typeof data.referral_reward === "number") referralReward = data.referral_reward;
        if (typeof data.min_withdraw_ton === "number") minWithdrawTon = data.min_withdraw_ton;
        updateDynamicEconomyTexts();

        if (data.maintenance) {
          document.getElementById("maintenance-overlay").style.display = "flex";
          return;
        } else {
          document.getElementById("maintenance-overlay").style.display = "none";
        }

        if (data.banned) {
          document.getElementById("ban-reason-text").innerText = (currentLang === "ar" ? "سبب الحظر: " : "Reason: ") + (data.ban_reason || "");
          document.getElementById("banned-overlay").style.display = "flex";
          return;
        }
        if (data.need_sub) {
          await renderForceChannels();
          document.getElementById("channel-lock-overlay").style.display = "flex";
          return;
        } else {
          document.getElementById("channel-lock-overlay").style.display = "none";
        }

        if (data.ok) {
          appOlk = data.olk_balance;
          appTon = data.ton_balance;
          speed = data.mining_speed || 0.21;
          minerLevel = data.miner_level || 1;
          sessionStartTs = data.session_start_timestamp || 0;
          sessionActive = data.session_active || false;

          document.getElementById("olk-bal-val").innerText = appOlk.toFixed(2) + " OLK";
          document.getElementById("ton-bal-val").innerText = appTon.toFixed(4) + " TON";
          document.getElementById("speed-display").innerText = speed.toFixed(2) + " TH/s";

          if (data.saved_wallet) {
            connectedWallet = data.saved_wallet;
            document.getElementById("wallet-addr-text").innerText = connectedWallet.slice(0, 4) + '...' + connectedWallet.slice(-4);
            const b = document.getElementById("wallet-badge-btn");
            b.innerText = i18n[currentLang].btnConnected;
            b.classList.add("connected");
          }
          evaluateSessionState();
          loadTasks();
          loadReferralsData();
          loadAdStatus();
        }
      } catch (e) {
        console.error("Load failed", e);
      }
    }

    async function loadReferralsData() {
      try {
        const res = await fetch(`/api/get_referrals?initData=${encodeURIComponent(rawInitData)}`);
        const data = await res.json();
        if (data.ok) {
          if (typeof data.referral_reward === "number") {
            referralReward = data.referral_reward;
            updateDynamicEconomyTexts();
          }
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
            row.style.display = "flex";
            row.style.justifyContent = "space-between";
            row.style.alignItems = "center";
            row.style.background = "#081324";
            row.style.border = "1px solid var(--card-border)";
            row.style.borderRadius = "10px";
            row.style.padding = "8px 12px";

            const statusBadge = ref.is_active
              ? `<span style="color:var(--green-neon); font-size:11px; font-weight:800;">+${refBadgeVal} OLK ✅</span>`
              : `<span style="color:#eab308; font-size:11px; font-weight:700;">${currentLang === "ar" ? "قيد التفعيل" : "Pending"} ⏳</span>`;

            row.innerHTML = `
              <div style="display:flex; align-items:center; gap:8px;">
                <i class="fa-solid fa-circle-user" style="font-size:18px; color:var(--cyan-neon);"></i>
                <div style="display:flex; flex-direction:column;">
                  <span style="font-size:12px; font-weight:800; color:#fff;">${ref.name || 'User'}</span>
                  <span style="font-size:10px; color:var(--text-muted); direction:ltr; text-align:left;">${ref.username ? '@' + ref.username : 'ID: ' + ref.user_id}</span>
                </div>
              </div>
              <div>${statusBadge}</div>
            `;
            listEl.appendChild(row);
          });
        }
      } catch (e) {
        console.error("Referrals load failed", e);
      }
    }

    function switchTasksSubtab(target, btn) {
      document.querySelectorAll(".tasks-subtab-btn").forEach(b => b.classList.remove("active"));
      document.querySelectorAll(".tasks-view-content").forEach(c => c.classList.remove("active"));
      btn.classList.add("active");
      document.getElementById("subtab-" + target).classList.add("active");
    }

    async function loadTasks() {
      try {
        const t = i18n[currentLang];
        const res = await fetch(`/api/get_tasks?initData=${encodeURIComponent(rawInitData)}`);
        const data = await res.json();

        const container = document.getElementById("dynamic-tasks-list");
        container.innerHTML = "";
        if (!data.tasks || data.tasks.length === 0) {
          container.innerHTML = `<div style="font-size:12px; color:var(--text-muted); text-align:center;">${currentLang === "ar" ? "لا توجد قنوات حالياً." : "No channels available."}</div>`;
        } else {
          data.tasks.forEach(task => {
            const isDone = data.completed_ids.includes(task.id);
            const countText = task.max_users > 0 ? ` (${task.current_completions || 0}/${task.max_users})` : '';
            const div = document.createElement("div");
            div.className = "plan-card";
            div.innerHTML = `
              <div>
                <div class="plan-info-title">${task.title}</div>
                <div class="plan-info-sub" style="color:var(--gold-neon);">+${task.reward} OLK <span style="color:#94a3b8; font-size:10px;">${countText}</span></div>
              </div>
              <div style="display:flex; gap:6px;">
                <button class="btn-buy-plan" onclick="window.open('${task.link}', '_blank')">${t.btnJoin}</button>
                ${isDone
                  ? `<button class="btn-buy-plan" style="background:#475569; cursor:default;" disabled>${t.btnDone}</button>`
                  : `<button class="btn-buy-plan" style="background:#10b981;" onclick="verifyTask(${task.id})">${t.btnVerify}</button>`
                }
              </div>
            `;
            container.appendChild(div);
          });
        }

        const groupContainer = document.getElementById("dynamic-groups-list");
        groupContainer.innerHTML = "";
        if (!data.group_tasks || data.group_tasks.length === 0) {
          groupContainer.innerHTML = `<div style="font-size:12px; color:var(--text-muted); text-align:center;">${currentLang === "ar" ? "لا توجد مجموعات حالياً." : "No groups available."}</div>`;
        } else {
          data.group_tasks.forEach(task => {
            const isDone = (data.completed_group_ids || []).includes(task.id);
            const countText = task.max_users > 0 ? ` (${task.current_completions || 0}/${task.max_users})` : '';
            const div = document.createElement("div");
            div.className = "plan-card";
            div.innerHTML = `
              <div>
                <div class="plan-info-title">${task.title}</div>
                <div class="plan-info-sub" style="color:var(--green-neon);">+${task.reward} OLK <span style="color:#94a3b8; font-size:10px;">${countText}</span></div>
              </div>
              <div style="display:flex; gap:6px;">
                <button class="btn-buy-plan" onclick="window.open('${task.link}', '_blank')">${t.btnJoin}</button>
                ${isDone
                  ? `<button class="btn-buy-plan" style="background:#475569; cursor:default;" disabled>${t.btnDone}</button>`
                  : `<button class="btn-buy-plan" style="background:#10b981;" onclick="verifyGroupTask(${task.id})">${t.btnVerify}</button>`
                }
              </div>
            `;
            groupContainer.appendChild(div);
          });
        }

        const botContainer = document.getElementById("dynamic-bot-tasks-list");
        botContainer.innerHTML = "";
        if (!data.bot_tasks || data.bot_tasks.length === 0) {
          botContainer.innerHTML = `<div style="font-size:12px; color:var(--text-muted); text-align:center;">${currentLang === "ar" ? "لا توجد بوتات حالياً." : "No bots available."}</div>`;
        } else {
          data.bot_tasks.forEach(task => {
            const isDone = (data.completed_bot_ids || []).includes(task.id);
            const countText = task.max_users > 0 ? ` (${task.current_completions || 0}/${task.max_users})` : '';
            const div = document.createElement("div");
            div.className = "plan-card";
            div.innerHTML = `
              <div>
                <div class="plan-info-title">${task.title}</div>
                <div class="plan-info-sub" style="color:var(--cyan-neon);">+${task.reward} OLK <span style="color:#94a3b8; font-size:10px;">${countText}</span></div>
              </div>
              <div style="display:flex; gap:6px;">
                <button class="btn-buy-plan" onclick="window.open('${task.link}', '_blank')">${t.btnStartBot}</button>
                ${isDone
                  ? `<button class="btn-buy-plan" style="background:#475569; cursor:default;" disabled>${t.btnDone}</button>`
                  : `<button class="btn-buy-plan" style="background:#0284c7;" onclick="verifyBotTask(${task.id})">${t.btnClaimReward}</button>`
                }
              </div>
            `;
            botContainer.appendChild(div);
          });
        }

      } catch (e) {
        console.error("Tasks load failed", e);
      }
    }

    function evaluateSessionState() {
      const t = i18n[currentLang];
      const now = Math.floor(Date.now() / 1000);
      const elapsed = sessionActive ? Math.max(0, now - sessionStartTs) : 0;

      const btn = document.getElementById("btn-session-control");
      const dot = document.getElementById("mining-status-dot");
      const statusText = document.getElementById("mining-status-text");

      if (sessionActive) {
        dot.classList.add("active");
        btn.classList.add("claim-state");
        btn.disabled = false;

        if (elapsed >= EIGHT_HOURS_SEC) {
          statusText.innerText = t.statusClaim;
          btn.innerHTML = `<i class="fa-solid fa-hand-holding-dollar"></i> ${t.btnClaimReady}`;
        } else {
          statusText.innerText = t.statusActive;
          btn.innerHTML = `<i class="fa-solid fa-hand-holding-dollar"></i> ${t.btnClaimAnytime}`;
        }
      } else {
        dot.classList.remove("active");
        statusText.innerText = t.statusReady;
        btn.classList.remove("claim-state");
        btn.disabled = false;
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
      const now = Math.floor(Date.now() / 1000);
      const elapsed = Math.max(0, now - sessionStartTs);

      if (elapsed < EIGHT_HOURS_SEC) {
        const remaining = EIGHT_HOURS_SEC - elapsed;
        const h = String(Math.floor(remaining / 3600)).padStart(2, '0');
        const m = String(Math.floor((remaining % 3600) / 60)).padStart(2, '0');
        const s = String(remaining % 60).padStart(2, '0');
        document.getElementById("session-timer-text").innerText = `${h}:${m}:${s}`;

        const pct = ((elapsed / EIGHT_HOURS_SEC) * 100).toFixed(1);
        document.getElementById("session-progress-fill").style.width = `${pct}%`;

        currentUnclaimed = elapsed * (speed * 0.000030 * 10 * 1.2);
        document.getElementById("unclaimed-counter").innerText = currentUnclaimed.toFixed(6);
      } else {
        document.getElementById("session-timer-text").innerText = "00:00:00";
        document.getElementById("session-progress-fill").style.width = "100%";
        currentUnclaimed = EIGHT_HOURS_SEC * (speed * 0.000030 * 10 * 1.2);
        document.getElementById("unclaimed-counter").innerText = currentUnclaimed.toFixed(6);
        evaluateSessionState();
      }
    }, 1000);

    async function handleMiningAction() {
      const btn = document.getElementById("btn-session-control");
      btn.disabled = true;

      if (sessionActive) {
        try {
          const res = await fetch("/api/claim_session_rewards", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ initData: rawInitData, fingerprint: currentFingerprint })
          });
          const data = await res.json();
          if (data.ok) {
            appOlk = data.olk_balance;
            document.getElementById("olk-bal-val").innerText = appOlk.toFixed(2) + " OLK";
            sessionActive = false;
            sessionStartTs = 0;
            currentUnclaimed = 0;
            evaluateSessionState();
            alert(`🎉 +${data.claimed.toFixed(4)} OLK! تم جمع الأرباح بنجاح.`);
          } else {
            alert(data.msg || "Error");
            btn.disabled = false;
          }
        } catch (err) {
          alert("Server error");
          btn.disabled = false;
        }
      } else {
        try {
          const res = await fetch("/api/start_mining_session", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ initData: rawInitData, fingerprint: currentFingerprint })
          });
          const data = await res.json();
          if (data.ok) {
            sessionActive = true;
            sessionStartTs = data.session_start_timestamp;
            evaluateSessionState();
            alert(currentLang === "ar" ? "🚀 تم تشغيل جهاز التعدين بنجاح! يمكنك جمع الأرباح متى أردت." : "🚀 Mining started successfully! You can claim anytime.");
          } else {
            alert(data.msg || "Error starting session");
            btn.disabled = false;
          }
        } catch (err) {
          alert("Server connection error");
          btn.disabled = false;
        }
      }
    }

    async function purchasePlan(costTon, speedGain) {
      if (!connectedWallet) {
        alert(currentLang === "ar" ? "❌ يرجى ربط محفظتك أولاً للدفع المباشر!" : "❌ Please connect your wallet first to proceed!");
        handleWalletClick();
        return;
      }

      const nanoTons = Math.round(costTon * 1e9).toString();
      const transaction = {
        validUntil: Math.floor(Date.now() / 1000) + 360,
        messages: [{
          address: "PROJECT_TON_WALLET_PLACEHOLDER",
          amount: nanoTons
        }]
      };

      try {
        const result = await tonConnectUI.sendTransaction(transaction);
        if (result) {
          const res = await fetch("/api/upgrade_rig_ton_direct", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              initData: rawInitData,
              cost_ton: costTon,
              fingerprint: currentFingerprint
            })
          });
          const data = await res.json();
          if (data.ok) {
            speed = data.mining_speed;
            document.getElementById("speed-display").innerText = speed.toFixed(2) + " TH/s";
            alert(currentLang === "ar"
              ? `🎉 تم الدفع بنجاح وترقية جهاز التعدين! السرعة الجديدة: ${speed.toFixed(2)} TH/s`
              : `🎉 Payment successful! New speed: ${speed.toFixed(2)} TH/s`);
          } else {
            alert(data.msg || "حدث خطأ أثناء حفظ الترقية");
          }
        }
      } catch (e) {
        alert(currentLang === "ar" ? "❌ تم إلغاء عملية الدفع من المحفظة." : "❌ Payment canceled in wallet.");
      }
    }

    async function purchasePlanWithOlk(costOlk, speedGain) {
      if (appOlk < costOlk) {
        alert(currentLang === "ar"
          ? `⚠️ رصيدك من OLK غير كافٍ! يلزمك ${costOlk.toLocaleString()} OLK للمتابعة.`
          : `⚠️ Insufficient OLK balance! You need ${costOlk.toLocaleString()} OLK.`);
        return;
      }

      const confirmMsg = currentLang === "ar"
        ? `هل تريد ترقية الجهاز بمقدار +${speedGain} TH/s مقابل ${costOlk.toLocaleString()} OLK؟`
        : `Upgrade rig by +${speedGain} TH/s for ${costOlk.toLocaleString()} OLK?`;

      if (!confirm(confirmMsg)) return;

      try {
        const res = await fetch("/api/upgrade_rig_olk", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            initData: rawInitData,
            cost_olk: costOlk,
            fingerprint: currentFingerprint
          })
        });
        const data = await res.json();
        if (data.ok) {
          appOlk = data.olk_balance;
          speed = data.mining_speed;
          document.getElementById("olk-bal-val").innerText = appOlk.toFixed(2) + " OLK";
          document.getElementById("speed-display").innerText = speed.toFixed(2) + " TH/s";
          alert(currentLang === "ar"
            ? `🎉 تم خصم ${costOlk.toLocaleString()} OLK وترقية جهاز التعدين بنجاح! السرعة الآن: ${speed.toFixed(2)} TH/s`
            : `🎉 Upgraded successfully! Current speed: ${speed.toFixed(2)} TH/s`);
        } else {
          alert(data.msg || "حدث خطأ أثناء الترقية");
        }
      } catch (e) {
        alert("Server error");
      }
    }

    function calcSwap() {
      const v = parseFloat(document.getElementById("swap-folk-input").value) || 0;
      document.getElementById("swap-preview").innerText = (v / 13000).toFixed(4) + " TON";
    }

    function setMaxSwap() {
      document.getElementById("swap-folk-input").value = Math.floor(appOlk);
      calcSwap();
    }

    async function executeSwap() {
      const amt = parseFloat(document.getElementById("swap-folk-input").value) || 0;
      if (amt <= 0 || amt > appOlk) {
        alert(currentLang === "ar" ? "⚠️ يرجى إدخال كمية OLK صالحة!" : "⚠️ Invalid OLK amount!");
        return;
      }
      const res = await fetch("/api/convert", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ initData: rawInitData, amount: amt, fingerprint: currentFingerprint })
      });
      const data = await res.json();
      if (data.ok) {
        appOlk = data.olk_balance;
        appTon = data.ton_balance;
        document.getElementById("olk-bal-val").innerText = appOlk.toFixed(2) + " OLK";
        document.getElementById("ton-bal-val").innerText = appTon.toFixed(4) + " TON";
        document.getElementById("swap-folk-input").value = "";
        calcSwap();
        alert(currentLang === "ar" ? `✅ تم التحويل بنجاح!` : `✅ Converted successfully!`);
      } else {
        alert(data.msg);
      }
    }

    async function submitWithdraw() {
      const amt = parseFloat(document.getElementById("withdraw-amt-input").value) || 0;
      if (amt < minWithdrawTon || amt > appTon) {
        alert(currentLang === "ar" ? `⚠️ المبلغ غير صالح! الحد الأدنى هو ${minWithdrawTon} TON` : `⚠️ Invalid amount! Minimum is ${minWithdrawTon} TON`);
        return;
      }

      let destWallet = document.getElementById("custom-wallet-input").value.trim();
      if (!destWallet && connectedWallet) {
        destWallet = connectedWallet;
      }

      if (!destWallet) {
        alert(currentLang === "ar" ? "❌ يرجى كتابة عنوان محفظة السحب أو ربط محفظتك أولاً!" : "❌ Please enter a destination wallet address or connect your wallet!");
        return;
      }

      const memoVal = document.getElementById("custom-memo-input").value.trim();

      const res = await fetch("/api/withdraw", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          initData: rawInitData,
          address: destWallet,
          memo: memoVal,
          amount_ton: amt,
          fingerprint: currentFingerprint
        })
      });
      const data = await res.json();
      if (data.ok) {
        appTon = data.remaining_ton;
        document.getElementById("ton-bal-val").innerText = appTon.toFixed(4) + " TON";
        document.getElementById("withdraw-amt-input").value = "";
        document.getElementById("custom-memo-input").value = "";
        alert(currentLang === "ar" ? `✅ تم إرسال طلب السحب بنجاح إلى المحفظة:\n${destWallet}` : `✅ Withdrawal request submitted to:\n${destWallet}`);
      } else {
        alert(data.msg);
      }
    }

    function switchTab(name, el) {
      document.querySelectorAll(".page-tab").forEach(t => t.classList.remove("active"));
      document.querySelectorAll(".nav-btn").forEach(b => b.classList.remove("active"));
      document.getElementById("tab-" + name).classList.add("active");
      if (el) el.classList.add("active");
      if (tg?.HapticFeedback) tg.HapticFeedback.impactOccurred("light");
    }

    function copyInvite() {
      const link = `https://t.me/OlkaVip_bot?start=${userId}`;
      navigator.clipboard.writeText(link);
      alert(currentLang === "ar" ? "✅ تم نسخ رابط الدعوة الخاص بك!" : "✅ Invite link copied!");
    }

    async function verifyTask(taskId) {
      const res = await fetch("/api/verify_channel_task", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ initData: rawInitData, task_id: taskId, fingerprint: currentFingerprint })
      });
      const data = await res.json();
      alert(data.msg);
      if (data.ok) {
        appOlk += data.reward;
        document.getElementById("olk-bal-val").innerText = appOlk.toFixed(2) + " OLK";
        loadTasks();
      }
    }

    async function verifyGroupTask(taskId) {
      const res = await fetch("/api/verify_group_task", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ initData: rawInitData, task_id: taskId, fingerprint: currentFingerprint })
      });
      const data = await res.json();
      alert(data.msg);
      if (data.ok) {
        appOlk += data.reward;
        document.getElementById("olk-bal-val").innerText = appOlk.toFixed(2) + " OLK";
        loadTasks();
      }
    }

    async function verifyBotTask(taskId) {
      const res = await fetch("/api/verify_bot_task", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ initData: rawInitData, task_id: taskId, fingerprint: currentFingerprint })
      });
      const data = await res.json();
      alert(data.msg);
      if (data.ok) {
        appOlk += data.reward;
        document.getElementById("olk-bal-val").innerText = appOlk.toFixed(2) + " OLK";
        loadTasks();
      }
    }

    applyLanguage("ar");
    loadData();
  </script>
</body>
</html>
"""

MINI_APP_HTML = (MINI_APP_HTML_TEMPLATE
    .replace("PROJECT_TON_WALLET_PLACEHOLDER", PROJECT_TON_WALLET)
    .replace("ADSGRAM_BLOCK_ID_PLACEHOLDER", json.dumps(ADSGRAM_BLOCK_ID).replace("<", ""))
    .replace("AD_REWARD_PLACEHOLDER", f"{AD_REWARD_OLK:g}")
    .replace("AD_COOLDOWN_PLACEHOLDER", str(AD_COOLDOWN_S)))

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
        await conn.execute("""
        CREATE TABLE IF NOT EXISTS system_settings (
            key TEXT PRIMARY KEY,
            value TEXT
        );
        """)

        await conn.execute("""
        INSERT INTO system_settings (key, value)
        VALUES
            ('maintenance_mode', '0'),
            ('referral_reward', $1),
            ('min_withdraw_ton', $2)
        ON CONFLICT (key) DO NOTHING;
        """, str(DEFAULT_REFERRAL_REWARD), str(DEFAULT_MIN_WITHDRAW_TON))

        await conn.execute("""
        CREATE TABLE IF NOT EXISTS force_channels (
            id SERIAL PRIMARY KEY,
            chat_id TEXT UNIQUE NOT NULL,
            link TEXT NOT NULL,
            created_at BIGINT DEFAULT 0
        );
        """)

        existing_fc = await conn.fetchval("SELECT COUNT(*) FROM force_channels")
        if existing_fc == 0 and INITIAL_MANDATORY_CHANNEL:
            await conn.execute("""
                INSERT INTO force_channels (chat_id, link, created_at)
                VALUES ($1, $2, $3)
                ON CONFLICT (chat_id) DO NOTHING
            """, INITIAL_MANDATORY_CHANNEL, INITIAL_MANDATORY_CHANNEL_LINK, int(time.time()))

        await conn.execute("""
        CREATE TABLE IF NOT EXISTS users (
            user_id BIGINT PRIMARY KEY,
            username TEXT,
            first_name TEXT,
            phone_number TEXT,
            olk_balance DOUBLE PRECISION DEFAULT 0.0,
            ton_balance DOUBLE PRECISION DEFAULT 0.0,
            last_claim BIGINT DEFAULT 0,
            referred_by BIGINT DEFAULT NULL,
            ref_reward_claimed INTEGER DEFAULT 0,
            mining_speed DOUBLE PRECISION DEFAULT 0.21,
            miner_level INTEGER DEFAULT 1,
            last_mining_timestamp BIGINT DEFAULT 0,
            session_start_timestamp BIGINT DEFAULT 0,
            session_active INTEGER DEFAULT 0,
            tasks_completed TEXT DEFAULT '[]',
            group_tasks_completed TEXT DEFAULT '[]',
            bot_tasks_completed TEXT DEFAULT '[]',
            saved_wallet TEXT DEFAULT NULL,
            ip_address TEXT DEFAULT NULL,
            device_fingerprint TEXT DEFAULT NULL,
            is_banned INTEGER DEFAULT 0,
            ban_reason TEXT DEFAULT NULL,
            activated_miner INTEGER DEFAULT 0,
            is_whitelisted INTEGER DEFAULT 0
        );
        """)

        await conn.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS last_ad_ts BIGINT DEFAULT 0")
        await conn.execute("""
        CREATE TABLE IF NOT EXISTS ad_views (
            nonce TEXT PRIMARY KEY,
            user_id BIGINT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            reward DOUBLE PRECISION DEFAULT 0,
            source TEXT,
            created_at BIGINT NOT NULL,
            rewarded_at BIGINT
        );
        CREATE INDEX IF NOT EXISTS idx_ad_views_user ON ad_views (user_id, created_at DESC);
        """)

        await conn.execute("""
            UPDATE users SET mining_speed = 0.21 WHERE miner_level = 1;
        """)

        await conn.execute("""
        CREATE TABLE IF NOT EXISTS bot_admins (
            user_id BIGINT PRIMARY KEY,
            can_manage_withdrawals INTEGER DEFAULT 1,
            can_manage_tasks INTEGER DEFAULT 0,
            can_broadcast INTEGER DEFAULT 0,
            can_ban_users INTEGER DEFAULT 0,
            created_at BIGINT DEFAULT 0
        );
        """)

        await conn.execute("""
        CREATE TABLE IF NOT EXISTS promo_codes (
            id SERIAL PRIMARY KEY,
            code TEXT UNIQUE,
            reward DOUBLE PRECISION DEFAULT 100.0,
            max_uses INTEGER DEFAULT 0,
            current_uses INTEGER DEFAULT 0,
            created_at BIGINT DEFAULT 0,
            is_active INTEGER DEFAULT 1
        );
        """)

        await conn.execute("""
        CREATE TABLE IF NOT EXISTS promo_claims (
            user_id BIGINT,
            code_id INTEGER,
            claimed_at BIGINT,
            PRIMARY KEY (user_id, code_id)
        );
        """)

        await conn.execute("""
        CREATE TABLE IF NOT EXISTS dynamic_tasks (
            id SERIAL PRIMARY KEY,
            title TEXT,
            channel_id TEXT,
            link TEXT,
            reward DOUBLE PRECISION DEFAULT 10.0,
            max_users INTEGER DEFAULT 0,
            current_completions INTEGER DEFAULT 0,
            is_active INTEGER DEFAULT 1
        );
        """)

        await conn.execute("""
        CREATE TABLE IF NOT EXISTS dynamic_group_tasks (
            id SERIAL PRIMARY KEY,
            title TEXT,
            group_id TEXT,
            link TEXT,
            reward DOUBLE PRECISION DEFAULT 10.0,
            max_users INTEGER DEFAULT 0,
            current_completions INTEGER DEFAULT 0,
            is_active INTEGER DEFAULT 1
        );
        """)

        await conn.execute("""
        CREATE TABLE IF NOT EXISTS dynamic_bot_tasks (
            id SERIAL PRIMARY KEY,
            title TEXT,
            link TEXT,
            reward DOUBLE PRECISION DEFAULT 10.0,
            max_users INTEGER DEFAULT 0,
            current_completions INTEGER DEFAULT 0,
            is_active INTEGER DEFAULT 1
        );
        """)

        await conn.execute("""
        CREATE TABLE IF NOT EXISTS withdrawals (
            id SERIAL PRIMARY KEY,
            user_id BIGINT,
            amount_ton DOUBLE PRECISION,
            wallet_address TEXT,
            memo TEXT DEFAULT NULL,
            status TEXT DEFAULT 'PENDING',
            created_at BIGINT DEFAULT 0
        );
        """)

        await conn.execute("""
        DO $$
        BEGIN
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
        if val is None:
            return default
        try:
            return float(str(val).replace(",", "."))
        except ValueError:
            return default

async def set_setting_value(key: str, value: str) -> None:
    async with db_pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO system_settings (key, value) VALUES ($1, $2)
            ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value
        """, key, value)

async def get_referral_reward() -> float:
    return await get_setting_float("referral_reward", DEFAULT_REFERRAL_REWARD)

async def get_min_withdraw_ton() -> float:
    return await get_setting_float("min_withdraw_ton", DEFAULT_MIN_WITHDRAW_TON)

async def is_maintenance_active():
    async with db_pool.acquire() as conn:
        val = await conn.fetchval("SELECT value FROM system_settings WHERE key = 'maintenance_mode'")
        return str(val) == "1"

async def get_admin_permissions(user_id: int):
    if user_id == SUPER_ADMIN_ID:
        return {
            "is_super": True,
            "can_manage_withdrawals": True,
            "can_manage_tasks": True,
            "can_broadcast": True,
            "can_ban_users": True
        }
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

    if ip:
        banned_ip = await conn.fetchval(
            "SELECT 1 FROM users WHERE ip_address = $1 AND is_banned = 1 LIMIT 1",
            ip
        )
        if banned_ip:
            return True, "محظور: تم اكتشاف شبكة إنترنت مرتبطة بحساب مخالف سابقاً (IP Banned)"

    if fp:
        multi_fp = await conn.fetchval(
            "SELECT user_id FROM users WHERE device_fingerprint = $1 AND user_id != $2 AND is_whitelisted = 0 LIMIT 1",
            fp, user_id
        )
        if multi_fp:
            return True, "كشف استنساخ أو تعدد حسابات من نفس الجهاز (Anti-Hardware Clone)"

    if wallet:
        multi_wallet = await conn.fetchval(
            "SELECT user_id FROM users WHERE saved_wallet = $1 AND user_id != $2 AND is_whitelisted = 0 LIMIT 1",
            wallet, user_id
        )
        if multi_wallet:
            return True, "كشف ربط نفس المحفظة في أكثر من حساب (Anti-Multi Wallet)"

    return False, ""

async def check_user_channel_subscribed(user_id: int) -> bool:
    channels = await get_force_channels()
    if not channels:
        return True
    for ch in channels:
        target = _parse_chat_target(ch["chat_id"])
        try:
            member = await bot.get_chat_member(chat_id=target, user_id=user_id)
            if member.status in ["left", "kicked"]:
                return False
        except Exception as e:
            print(f"[SUB CHECK ERROR] chat={target} user={user_id}: {e}")
            return False
    return True

@dp.chat_member()
async def on_user_leave_chat(event: ChatMemberUpdated):
    try:
        old_status = event.old_chat_member.status
        new_status = event.new_chat_member.status

        if old_status in ["member", "administrator", "creator"] and new_status in ["left", "kicked"]:
            user_id = event.from_user.id
            chat_id_str = str(event.chat.id)
            chat_username = f"@{event.chat.username}" if event.chat.username else ""

            async with db_pool.acquire() as conn:
                c_task = await conn.fetchrow(
                    "SELECT id, reward, title FROM dynamic_tasks WHERE channel_id = $1 OR (channel_id = $2 AND $2 != '')",
                    chat_id_str, chat_username
                )
                if c_task:
                    u_row = await conn.fetchrow("SELECT tasks_completed, olk_balance FROM users WHERE user_id = $1", user_id)
                    if u_row and u_row["tasks_completed"]:
                        completed = json.loads(u_row["tasks_completed"])
                        if c_task["id"] in completed:
                            completed.remove(c_task["id"])
                            deduct_amount = c_task["reward"]
                            new_balance = max(0.0, u_row["olk_balance"] - deduct_amount)

                            await conn.execute(
                                "UPDATE users SET olk_balance = $1, tasks_completed = $2 WHERE user_id = $3",
                                new_balance, json.dumps(completed), user_id
                            )
                            await conn.execute(
                                "UPDATE dynamic_tasks SET current_completions = GREATEST(0, current_completions - 1) WHERE id = $1",
                                c_task["id"]
                            )

                            try:
                                await bot.send_message(
                                    chat_id=user_id,
                                    text=(
                                        f"⚠️ <b>تنبيه بخصم نقاط:</b>\n\n"
                                        f"لقد قمت بمغادرة القناة: <b>{html.escape(c_task['title'])}</b>\n"
                                        f"🔻 تم خصم المكافأة (<b>-{deduct_amount:.0f} OLK</b>) من رصيدك.\n"
                                        f"💰 رصيدك الحالي: <b>{new_balance:.2f} OLK</b>"
                                    ),
                                    parse_mode="HTML"
                                )
                            except Exception:
                                pass
                            return

                g_task = await conn.fetchrow(
                    "SELECT id, reward, title FROM dynamic_group_tasks WHERE group_id = $1 OR (group_id = $2 AND $2 != '')",
                    chat_id_str, chat_username
                )
                if g_task:
                    u_row = await conn.fetchrow("SELECT group_tasks_completed, olk_balance FROM users WHERE user_id = $1", user_id)
                    if u_row and u_row["group_tasks_completed"]:
                        completed_g = json.loads(u_row["group_tasks_completed"])
                        if g_task["id"] in completed_g:
                            completed_g.remove(g_task["id"])
                            deduct_amount = g_task["reward"]
                            new_balance = max(0.0, u_row["olk_balance"] - deduct_amount)

                            await conn.execute(
                                "UPDATE users SET olk_balance = $1, group_tasks_completed = $2 WHERE user_id = $3",
                                new_balance, json.dumps(completed_g), user_id
                            )
                            await conn.execute(
                                "UPDATE dynamic_group_tasks SET current_completions = GREATEST(0, current_completions - 1) WHERE id = $1",
                                g_task["id"]
                            )

                            try:
                                await bot.send_message(
                                    chat_id=user_id,
                                    text=(
                                        f"⚠️ <b>تنبيه بخصم نقاط:</b>\n\n"
                                        f"لقد قمت بمغادرة المجموعة: <b>{html.escape(g_task['title'])}</b>\n"
                                        f"🔻 تم خصم المكافأة (<b>-{deduct_amount:.0f} OLK</b>) من رصيدك.\n"
                                        f"💰 رصيدك الحالي: <b>{new_balance:.2f} OLK</b>"
                                    ),
                                    parse_mode="HTML"
                                )
                            except Exception:
                                pass
    except Exception as e:
        print(f"Error handling chat member update: {e}")

async def api_manifest(request):
    return web.json_response(TON_MANIFEST)

async def api_force_channels(request):
    channels = await get_force_channels()
    return web.json_response({"ok": True, "channels": channels})

async def api_save_wallet(request):
    try:
        data = await request.json()
        tg_user = validate_telegram_data(data.get("initData", ""))
        if not tg_user:
            return web.json_response({"ok": False, "msg": "طلب غير مصرح به من متصفح خارجي"})

        user_id = tg_user["id"]
        address = str(data.get("address", "")).strip()
        chain = str(data.get("chain", "-239"))

        if chain != "-239":
            return web.json_response({"ok": False, "msg": "Testnet is blocked! Mainnet only."})

        friendly_address = raw_to_user_friendly(address)
        fp = str(data.get("fingerprint", ""))
        client_ip = request.headers.get("X-Forwarded-For", request.remote)

        async with db_pool.acquire() as conn:
            is_fraud, reason = await check_multi_account_fraud(conn, user_id, fp, client_ip, friendly_address)
            if is_fraud:
                await conn.execute("UPDATE users SET is_banned = 1, ban_reason = $1 WHERE user_id = $2", reason, user_id)
                return web.json_response({"ok": False, "msg": reason})

            await conn.execute("UPDATE users SET saved_wallet = $1, device_fingerprint = $2, ip_address = $3 WHERE user_id = $4",
                               friendly_address, fp, client_ip, user_id)

        return web.json_response({"ok": True, "address": friendly_address})
    except Exception as e:
        return web.json_response({"ok": False, "msg": str(e)})

async def api_redeem_promo(request):
    try:
        data = await request.json()
        tg_user = validate_telegram_data(data.get("initData", ""))
        if not tg_user:
            return web.json_response({"ok": False, "msg": "طلب غير مصرح به من متصفح خارجي"})

        user_id = tg_user["id"]
        code = str(data.get("code", "")).strip().upper()
        now = int(time.time())

        if not code:
            return web.json_response({"ok": False, "msg": "يرجى إدخال الرمز"})

        async with db_pool.acquire() as conn:
            promo = await conn.fetchrow("SELECT * FROM promo_codes WHERE code = $1 AND is_active = 1", code)
            if not promo:
                return web.json_response({"ok": False, "msg": "الرمز الترويجي غير صحيح أو ملغى"})

            if promo["max_uses"] > 0 and promo["current_uses"] >= promo["max_uses"]:
                return web.json_response({"ok": False, "msg": "عذراً، وصل هذا الكود للحد الأقصى من المستفيدين وأصبح غير متاح"})

            already_claimed = await conn.fetchval("SELECT 1 FROM promo_claims WHERE user_id = $1 AND code_id = $2", user_id, promo["id"])
            if already_claimed:
                return web.json_response({"ok": False, "msg": "لقد قمت باستخدام هذا الرمز مسبقاً"})

            await conn.execute("INSERT INTO promo_claims (user_id, code_id, claimed_at) VALUES ($1, $2, $3)", user_id, promo["id"], now)
            await conn.execute("UPDATE promo_codes SET current_uses = current_uses + 1 WHERE id = $1", promo["id"])
            await conn.execute("UPDATE users SET olk_balance = olk_balance + $1 WHERE user_id = $2", promo["reward"], user_id)

            new_bal = await conn.fetchval("SELECT olk_balance FROM users WHERE user_id = $1", user_id)

        return web.json_response({"ok": True, "olk_balance": new_bal, "msg": f"تم تفعيل الرمز بنجاح! +{promo['reward']:.0f} OLK"})
    except Exception as e:
        return web.json_response({"ok": False, "msg": str(e)})

async def api_get_referrals(request):
    try:
        init_data = request.query.get("initData", "")
        tg_user = validate_telegram_data(init_data)
        if not tg_user:
            return web.json_response({"ok": False, "msg": "Unauthorized"})

        user_id = tg_user["id"]
        referral_reward = await get_referral_reward()
        async with db_pool.acquire() as conn:
            rows = await conn.fetch("""
                SELECT user_id, username, first_name, ref_reward_claimed
                FROM users
                WHERE referred_by = $1
                ORDER BY user_id DESC
            """, user_id)

            referrals = []
            active_count = 0
            for r in rows:
                is_active = bool(r["ref_reward_claimed"] == 1)
                if is_active:
                    active_count += 1
                referrals.append({
                    "user_id": r["user_id"],
                    "username": r["username"] or "",
                    "name": r["first_name"] or "User",
                    "is_active": is_active
                })

            earned_olk = active_count * referral_reward

        return web.json_response({
            "ok": True,
            "total_count": len(rows),
            "active_count": active_count,
            "earned_olk": earned_olk,
            "referral_reward": referral_reward,
            "referrals": referrals
        })
    except Exception as e:
        return web.json_response({"ok": False, "msg": str(e)})

async def api_get_tasks(request):
    try:
        init_data = request.query.get("initData", "")
        tg_user = validate_telegram_data(init_data)
        if not tg_user:
            return web.json_response({"ok": False, "msg": "Unauthorized"})

        user_id = tg_user["id"]
        async with db_pool.acquire() as conn:
            rows = await conn.fetch("""
                SELECT id, title, channel_id, link, reward, max_users, current_completions
                FROM dynamic_tasks
                WHERE is_active = 1 AND (max_users = 0 OR current_completions < max_users)
                ORDER BY id DESC
            """)
            tasks = [dict(r) for r in rows]

            group_rows = await conn.fetch("""
                SELECT id, title, group_id, link, reward, max_users, current_completions
                FROM dynamic_group_tasks
                WHERE is_active = 1 AND (max_users = 0 OR current_completions < max_users)
                ORDER BY id DESC
            """)
            group_tasks = [dict(r) for r in group_rows]

            bot_rows = await conn.fetch("""
                SELECT id, title, link, reward, max_users, current_completions
                FROM dynamic_bot_tasks
                WHERE is_active = 1 AND (max_users = 0 OR current_completions < max_users)
                ORDER BY id DESC
            """)
            bot_tasks = [dict(r) for r in bot_rows]

            u_row = await conn.fetchrow("SELECT tasks_completed, group_tasks_completed, bot_tasks_completed FROM users WHERE user_id = $1", user_id)
            completed_ids = json.loads(u_row["tasks_completed"]) if u_row and u_row["tasks_completed"] else []
            completed_group_ids = json.loads(u_row["group_tasks_completed"]) if u_row and u_row["group_tasks_completed"] else []
            completed_bot_ids = json.loads(u_row["bot_tasks_completed"]) if u_row and u_row["bot_tasks_completed"] else []

        return web.json_response({
            "ok": True,
            "tasks": tasks,
            "group_tasks"
