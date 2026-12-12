"""Telegram digital shop starter. Python 3.10+, python-telegram-bot 21+."""
import asyncio
import logging
import os
from aiohttp import web
from dotenv import load_dotenv
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler,
                          ContextTypes)
import database
from payment import create_payment, verify_payment

load_dotenv()
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger(__name__)
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
MERCHANT_ID = os.getenv("ZARINPAL_MERCHANT_ID", "").strip()
BASE_URL = os.getenv("BASE_URL", "").strip().rstrip("/")
SANDBOX = os.getenv("ZARINPAL_SANDBOX", "true").lower() in {"1", "true", "yes", "on"}
ADMIN_IDS = {int(x.strip()) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip().isdigit()}
DB_PATH = os.getenv("DB_PATH", "shop.sqlite3")


def is_admin(user_id: int) -> bool:
    return user_id in ADMIN_IDS


def callback_url() -> str:
    if not BASE_URL.startswith("https://"):
        raise RuntimeError("BASE_URL must be a publicly reachable HTTPS URL")
    return f"{BASE_URL}/callback"

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    keyboard = [[InlineKeyboardButton("🛍 مشاهده محصولات", callback_data="products")]]
    await update.message.reply_text("به فروشگاه خوش آمدید. برای دیدن محصولات دکمه زیر را بزنید.", reply_markup=InlineKeyboardMarkup(keyboard))

async def show_products(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    products = database.list_products(DB_PATH)
    if not products:
        await query.edit_message_text("فعلاً محصولی موجود نیست.")
        return
    keyboard = [[InlineKeyboardButton(f"{p['title']} — {p['price_toman']:,} تومان", callback_data=f"buy:{p['id']}")] for p in products]
    await query.edit_message_text("یک محصول انتخاب کنید:", reply_markup=InlineKeyboardMarkup(keyboard))

async def begin_purchase(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    try:
        product_id = int(query.data.split(":", 1)[1])
        product = database.get_product(DB_PATH, product_id)
        if not product or not product["active"]:
            await query.edit_message_text("این محصول در دسترس نیست.")
            return
        if not MERCHANT_ID:
            raise RuntimeError("ZARINPAL_MERCHANT_ID تنظیم نشده است")
        order_id = database.create_order(DB_PATH, product_id, query.from_user.id, query.message.chat_id)
        result = await create_payment(MERCHANT_ID, product["price_toman"],
                                      f"خرید {product['title']} | سفارش {order_id}",
                                      callback_url(), SANDBOX)
        database.set_payment_request(DB_PATH, order_id, result["authority"])
        url = result["payment_url"]
        keyboard = InlineKeyboardMarkup([[InlineKeyboardButton("پرداخت امن زرین‌پال", url=url)]])
        await query.edit_message_text("برای تکمیل خرید وارد درگاه شوید. پس از بازگشت، نتیجه بررسی و محصول تحویل می‌شود.", reply_markup=keyboard)
    except Exception as exc:
        log.exception("Could not create payment")
        await query.edit_message_text(f"ساخت درخواست پرداخت ناموفق بود. لطفاً بعداً تلاش کنید. {exc if is_admin(query.from_user.id) else ''}")

async def help_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("این دستور فقط برای مدیر است.")
        return
    await update.message.reply_text(
        "دستورها (مقادیر را با | جدا کنید):\n"
        "/addproduct قیمت_تومان|عنوان|file|TELEGRAM_FILE_ID\n"
        "/addproduct قیمت_تومان|عنوان|link|https://example.com\n"
        "/editproduct شناسه|قیمت_تومان|عنوان|file یا link|مقدار|active یا inactive\n"
        "/products برای دیدن شناسه‌ها\n"
        "شناسه فایل را از ابزار مشابه بگیرید؛ لینک باید HTTPS باشد.")

async def admin_products(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("این دستور فقط برای مدیر است.")
        return
    rows = database.list_products(DB_PATH, include_inactive=True)
    if not rows:
        await update.message.reply_text("محصولی ثبت نشده است.")
        return
    await update.message.reply_text("\n".join(f"#{p['id']} | {p['title']} | {p['price_toman']:,} تومان | {'فعال' if p['active'] else 'غیرفعال'}" for p in rows))

async def add_product(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("این دستور فقط برای مدیر است.")
        return
    raw = " ".join(context.args)
    parts = raw.split("|", 2)
    try:
        price = int(parts[0].strip())
        title, kind, value = [x.strip() for x in parts[1].split("|", 2)]
        if price <= 0 or kind not in {"file", "link"} or not title or not value:
            raise ValueError()
        if kind == "link" and not value.startswith("https://"):
            raise ValueError("لینک باید با https:// شروع شود")
        product_id = database.add_product(DB_PATH, title, price, kind, value)
        await update.message.reply_text(f"محصول ثبت شد؛ شناسه: {product_id}")
    except (ValueError, IndexError) as exc:
        await update.message.reply_text("قالب نادرست است. از /helpadmin راهنما بگیرید." + (f" ({exc})" if str(exc) else ""))

async def edit_product(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("این دستور فقط برای مدیر است.")
        return
    try:
        product_id, price, title, kind, value, active = [x.strip() for x in " ".join(context.args).split("|", 5)]
        if kind not in {"file", "link"} or active not in {"active", "inactive"} or int(price) <= 0 or not title or not value:
            raise ValueError()
        if kind == "link" and not value.startswith("https://"):
            raise ValueError("لینک باید HTTPS باشد")
        database.edit_product(DB_PATH, int(product_id), title, int(price), kind, value, active == "active")
        await update.message.reply_text("محصول به‌روزرسانی شد.")
    except (ValueError, IndexError) as exc:
        await update.message.reply_text("قالب: /editproduct شناسه|قیمت|عنوان|file یا link|مقدار|active یا inactive" + (f" ({exc})" if str(exc) else ""))

async def health(request: web.Request) -> web.Response:
    return web.Response(text="ok")

async def payment_callback(request: web.Request) -> web.Response:
    """Zarinpal return_url endpoint. Verify with the merchant API; never trust Status alone."""
    authority = request.query.get("Authority", "")
    status = request.query.get("Status", "")
    if not authority:
        return web.Response(text="درخواست نامعتبر است.", status=400)
    order = database.find_order_by_authority(DB_PATH, authority)
    if not order:
        return web.Response(text="سفارش پیدا نشد.", status=404)
    if order["state"] == "delivered":
        return web.Response(text="پرداخت قبلاً تأیید و محصول تحویل شده است.")
    if status.lower() != "ok":
        database.mark_cancelled(DB_PATH, order["id"])
        return web.Response(text="پرداخت لغو شد یا ناموفق بود. می‌توانید از ربات دوباره خرید کنید.")
    # Compare-and-set prevents parallel/replayed callback requests from delivering twice.
    if not database.claim_verification(DB_PATH, order["id"]):
        state = database.get_order(DB_PATH, order["id"])["state"]
        return web.Response(text="درخواست در حال بررسی است یا قبلاً رسیدگی شده: " + state)
    try:
        verified = await verify_payment(MERCHANT_ID, order["amount_toman"], authority, SANDBOX)
        if not verified["success"]:
            database.set_order_state(DB_PATH, order["id"], "failed")
            return web.Response(text="تأیید پرداخت انجام نشد. اگر مبلغ کسر شده با پشتیبانی تماس بگیرید.")
        # Reserve delivery before sending: duplicate callbacks cannot send another copy.
        database.mark_paid_and_claim_delivery(DB_PATH, order["id"], verified.get("ref_id", ""))
        product = database.get_product(DB_PATH, order["product_id"])
        try:
            if product["delivery_type"] == "file":
                await request.app["bot"].send_document(chat_id=order["chat_id"], document=product["delivery_value"], caption=f"خرید موفق — {product['title']}")
            else:
                await request.app["bot"].send_message(chat_id=order["chat_id"], text=f"خرید موفق — {product['title']}\n{product['delivery_value']}", disable_web_page_preview=True)
            database.mark_delivered(DB_PATH, order["id"])
            return web.Response(text="پرداخت تأیید شد و محصول در تلگرام ارسال شد. می‌توانید به ربات بازگردید.")
        except Exception:
            log.exception("Delivery failed for order %s", order["id"])
            database.mark_delivery_error(DB_PATH, order["id"])
            return web.Response(text="پرداخت تأیید شد، اما ارسال خودکار ناموفق بود. با پشتیبانی فروشگاه تماس بگیرید.", status=500)
    except Exception:
        database.set_order_state(DB_PATH, order["id"], "pending")
        log.exception("Verification failed for order %s", order["id"])
        return web.Response(text="خطای موقت در بررسی پرداخت. لطفاً این صفحه را بعداً دوباره باز کنید.", status=502)

async def main() -> None:
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN را در فایل .env تنظیم کنید")
    if not BASE_URL:
        raise RuntimeError("BASE_URL را در فایل .env تنظیم کنید")
    database.init_db(DB_PATH)
    # Seed is intentionally inactive until the owner replaces placeholder delivery details.
    if not database.list_products(DB_PATH, include_inactive=True):
        database.add_product(DB_PATH, "نمونه محصول (قبل از فروش ویرایش شود)", 1000,
                             "link", "https://example.com/replace-me", active=False)
    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("helpadmin", help_admin))
    app.add_handler(CommandHandler("products", admin_products))
    app.add_handler(CommandHandler("addproduct", add_product))
    app.add_handler(CommandHandler("editproduct", edit_product))
    app.add_handler(CallbackQueryHandler(show_products, pattern=r"^products$"))
    app.add_handler(CallbackQueryHandler(begin_purchase, pattern=r"^buy:\d+$"))
    runner = web.AppRunner(web.Application())
    runner.app["bot"] = app.bot
    runner.app.router.add_get("/health", health)
    runner.app.router.add_get("/callback", payment_callback)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", int(os.getenv("PORT", "8080")))
    await site.start()
    log.info("Callback server listening on port %s; public callback: %s/callback", os.getenv("PORT", "8080"), BASE_URL)
    async with app:
        await app.start()
        await app.updater.start_polling()
        try:
            await asyncio.Event().wait()
        finally:
            await app.updater.stop()
            await app.stop()
            await runner.cleanup()

if __name__ == "__main__":
    asyncio.run(main())
