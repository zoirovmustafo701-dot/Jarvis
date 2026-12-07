import asyncio
import json
import os
import secrets
from datetime import datetime, timedelta
from pathlib import Path
from aiohttp import web
import aiohttp
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

# 🛡️ БЕЗОПАСНОСТЬ: Берем токены из переменных окружения
BOT_TOKEN = os.environ.get("BOT_TOKEN")
if not BOT_TOKEN:
    raise ValueError("❌ ОШИБКА: BOT_TOKEN не найден!")

# ✅ Твой реальный Telegram ID
ADMIN_ID = 6141071010 

PAY_PHONE = "+992931580081"
PAY_WALLET = "Душанбе Сити (Dushanbe City)"
PAY_PRICE = "30 сомони (3$)"
DB_FILE = Path("plus_keys.json")

# --- БАЗА ДАННЫХ ---
def load_db() -> dict:
    if DB_FILE.exists():
        try:
            data = json.loads(DB_FILE.read_text(encoding="utf-8"))
            if "keys" not in data:
                data["keys"] = {}
            return data
        except:
            pass
    data = {"keys": {}}
    save_db(data)
    return data

def save_db(data: dict) -> None:
    DB_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

def create_one_time_key(user_id: int) -> tuple[str, str]:
    db = load_db()
    key = "JPLUS-" + secrets.token_hex(4).upper()
    expires_at = (datetime.now() + timedelta(days=30)).isoformat()
    db["keys"][key] = {
        "user_id": user_id,
        "used": False,
        "expires_at": expires_at,
    }
    save_db(db)
    return key, datetime.fromisoformat(expires_at).strftime("%d.%m.%Y %H:%M")

# --- ОБРАБОТЧИКИ TELEGRAM ---
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        f"Здравствуйте! Подписка JARVIS PLUS на 1 месяц стоит {PAY_PRICE}.\n"
        f"Переведите {PAY_PRICE} на номер {PAY_PHONE} ({PAY_WALLET}) и отправьте сюда фото или файл чека.\n"
        f"После проверки администратором вам придёт личный одноразовый ключ на 30 дней."
    )

async def handle_receipt(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.message
    user = msg.from_user
    caption = msg.caption or msg.text or "(без комментария)"
    
    if ADMIN_ID == 0:
        await msg.reply_text("Ошибка конфигурации: Администратор не назначен.")
        return

    keyboard = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("✅ Разрешить PLUS (30 дней)", callback_data=f"allow:{user.id}"),
                InlineKeyboardButton("❌ Отклонить", callback_data=f"deny:{user.id}"),
            ]
        ]
    )
    info_text = (
        f"Новый чек ({PAY_PRICE}):\n"
        f"Имя: {user.full_name}\n"
        f"Username: @{user.username or 'нет'}\n"
        f"ID: {user.id}\n"
        f"Комментарий: {caption}"
    )

    try:
        if msg.photo:
            await context.bot.send_photo(chat_id=ADMIN_ID, photo=msg.photo[-1].file_id, caption=info_text, reply_markup=keyboard)
        elif msg.document:
            await context.bot.send_document(chat_id=ADMIN_ID, document=msg.document.file_id, caption=info_text, reply_markup=keyboard)
        else:
            await context.bot.send_message(chat_id=ADMIN_ID, text=info_text, reply_markup=keyboard)
        await msg.reply_text("Чек отправлен администратору. Ожидайте подтверждения оплаты.")
    except Exception as e:
        await msg.reply_text(f"Ошибка отправки админу: {e}")

async def on_decision(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    
    if query.from_user.id != ADMIN_ID:
        await query.answer("⛔ Доступ запрещен", show_alert=True)
        return

    action, raw_uid = query.data.split(":", 1)
    target_uid = int(raw_uid)

    if action == "allow":
        key, exp_str = create_one_time_key(target_uid)
        try:
            await context.bot.send_message(
                chat_id=target_uid,
                text=(f"Оплата {PAY_PRICE} подтверждена! Подключён JARVIS PLUS на 1 месяц (до {exp_str}).\n"
                      f"Ваш личный одноразовый ключ для сайта:\n{key}"),
            )
            if query.message.caption is not None:
                await query.edit_message_caption(caption=query.message.caption + f"\n\n✅ ВЫДАН КЛЮЧ: {key}")
            else:
                await query.edit_message_text(text=(query.message.text or "") + f"\n\n✅ ВЫДАН КЛЮЧ: {key}")
        except Exception as e:
            await query.answer(f"Ошибка: {e}")
    else:
        try:
            await context.bot.send_message(chat_id=target_uid, text=f"Чек отклонён. Оплата не прошла.")
            if query.message.caption is not None:
                await query.edit_message_caption(caption=query.message.caption + "\n\n❌ ОТКЛОНЕНО")
            else:
                await query.edit_message_text(text=(query.message.text or "") + "\n\n❌ ОТКЛОНЕНО")
        except Exception as e:
            await query.answer(f"Ошибка: {e}")

# --- HTTP СЕРВЕР И ПРОВЕРКА КЛЮЧЕЙ ---
async def verify_http(request: web.Request) -> web.Response:
    headers = {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Methods": "POST, OPTIONS",
        "Access-Control-Allow-Headers": "Content-Type",
    }
    if request.method == "OPTIONS":
        return web.Response(status=204, headers=headers)

    try:
        data = await request.json()
    except:
        return web.json_response({"ok": False, "error": "Invalid JSON"}, headers=headers, status=400)

    code = str(data.get("code", "")).strip().upper()
    db = load_db()
    rec = db.get("keys", {}).get(code)

    if not rec:
        return web.json_response({"ok": False, "error": "Ключ не найден."}, headers=headers)
    if rec.get("used"):
        return web.json_response({"ok": False, "error": "Ключ уже использован."}, headers=headers)
    if datetime.fromisoformat(rec["expires_at"]) <= datetime.now():
        return web.json_response({"ok": False, "error": "Срок действия истёк."}, headers=headers)

    rec["used"] = True
    rec["activated_at"] = datetime.now().isoformat()
    save_db(db)
    return web.json_response({"ok": True, "expires_at": rec["expires_at"]}, headers=headers)

async def healthcheck(request: web.Request) -> web.Response:
    return web.Response(text="JARVIS Bot is Alive!", status=200)

# --- 🚀 АВТО-ПИНГ (САМОПРОВЕРКА) ---
async def self_ping():
    """Каждые 10 минут бот пингует сам себя, чтобы Render не засыпал."""
    url = os.environ.get("RENDER_EXTERNAL_URL")
    if not url:
        print("⚠️ RENDER_EXTERNAL_URL не найден. Авто-пинг отключен (работает только локально).")
        return
    
    print(f"🔄 Авто-пинг активирован для: {url}")
    while True:
        await asyncio.sleep(600) # Ждем 10 минут (600 секунд)
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url) as response:
                    print(f"🔄 Самопроверка прошла: HTTP {response.status}")
        except Exception as e:
            print(f"❌ Ошибка самопроверки: {e}")

# --- ЗАПУСК ---
async def main() -> None:
    # 1. Запускаем фоновую задачу авто-пинга
    asyncio.create_task(self_ping())

    # 2. Настраиваем Telegram бота
    app = ApplicationBuilder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.PHOTO | filters.Document.ALL | (filters.TEXT & ~filters.COMMAND), handle_receipt))
    app.add_handler(CallbackQueryHandler(on_decision))

    # ⚠️ ВАЖНО: Удаляем вебхуки, чтобы избежать ошибки 409 Conflict
    await app.bot.delete_webhook(drop_pending_updates=True)

    # 3. Настраиваем HTTP сервер (aiohttp)
    web_app = web.Application()
    web_app.router.add_route("*", "/verify", verify_http)
    web_app.router.add_get("/", healthcheck) # Для UptimeRobot
    
    runner = web.AppRunner(web_app)
    await runner.setup()
    
    port = int(os.environ.get("PORT", 8765))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    print(f"✅ HTTP сервер запущен на порту {port}")

    # 4. Запускаем бота
    await app.initialize()
    await app.start()
    await app.updater.start_polling()
    print("✅ JARVIS Bot успешно запущен!")
    
    # Держим программу запущенной вечно
    await asyncio.Event().wait()

if __name__ == "__main__":
    asyncio.run(main())
