import logging
import os
from datetime import datetime
from io import BytesIO
from zoneinfo import ZoneInfo

import httpx
from PIL import Image, ImageDraw, ImageFont
from telegram import ReplyKeyboardMarkup, ReplyKeyboardRemove, Update
from telegram.ext import (Application, CommandHandler, ContextTypes,
                          ConversationHandler, MessageHandler, filters)

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)

GOLD, SILVER, MESSAGE = range(3)
TITLES = {
    "default": "TODAY'S RATE",
    "afternoon": "TODAY'S AFTERNOON RATE",
    "evening": "TODAY'S EVENING RATE",
}
SERIF, SANS = "DejaVuSerif-Bold.ttf", "DejaVuSans-Bold.ttf"

def inr(n):
    s = str(n)
    head, tail = s[:-3], s[-3:]
    parts = []
    while head:
        parts.insert(0, head[-2:])
        head = head[:-2]
    return "₹" + ",".join(parts + [tail])

def make_poster(gold, silver, title):
    img = Image.open("template.jpg").convert("RGB")
    W, H = img.width / 1066, img.height / 1599
    draw = ImageDraw.Draw(img)
    today = datetime.now(ZoneInfo("Asia/Kolkata")).strftime("%A, %d %B %Y")

    # text, area to erase (left, top, right, bottom), font, size, colour
    fields = [
        (title, (325, 550, 741, 604), SERIF, 39, "#4A0508"),
        (today, (300, 630, 766, 666), SANS, 26, "#FBE7B2"),
        (inr(gold), (90, 828, 492, 910), SERIF, 74, "#FFFFFF"),
        (inr(gold * 8), (110, 984, 472, 1038), SERIF, 46, "#F5C542"),
        (inr(silver), (573, 828, 976, 910), SERIF, 74, "#FFFFFF"),
        (inr(silver * 1000), (590, 984, 960, 1038), SERIF, 46, "#E8E4EC"),
    ]
    for text, (l, t, r, b), path, size, colour in fields:
        box = (int(l * W), int(t * H), int(r * W), int(b * H))
        draw.rectangle(box, fill=img.getpixel((box[0], box[1])))
        px = int(size * W)
        font = ImageFont.truetype(path, px)
        while draw.textlength(text, font=font) > box[2] - box[0]:
            px -= 1
            font = ImageFont.truetype(path, px)
        draw.text(((box[0] + box[2]) / 2, (box[1] + box[3]) / 2), text,
                  font=font, fill=colour, anchor="mm")

    out = BytesIO()
    img.save(out, "JPEG", quality=95)
    out.seek(0)
    return out

def read_price(update):
    text = update.message.text.replace(",", "").strip()
    return int(text) if text.isdecimal() else 0

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.clear()
    await update.message.reply_text("Gold 22K price per gram?",
                                    reply_markup=ReplyKeyboardRemove())
    return GOLD

async def get_gold(update: Update, context: ContextTypes.DEFAULT_TYPE):
    price = read_price(update)
    if not price:
        await update.message.reply_text("Send a whole number, e.g. 11655")
        return GOLD
    context.user_data["gold"] = price
    await update.message.reply_text("Silver price per gram?")
    return SILVER

async def get_silver(update: Update, context: ContextTypes.DEFAULT_TYPE):
    price = read_price(update)
    if not price:
        await update.message.reply_text("Send a whole number, e.g. 165")
        return SILVER
    context.user_data["silver"] = price
    keyboard = ReplyKeyboardMarkup(
        [["Default", "Afternoon", "Evening"]],
        resize_keyboard=True, one_time_keyboard=True)
    await update.message.reply_text("Which message?", reply_markup=keyboard)
    return MESSAGE

async def get_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    title = TITLES.get(update.message.text.strip().lower())
    if not title:
        await update.message.reply_text("Choose Default, Afternoon or Evening")
        return MESSAGE
    poster = make_poster(context.user_data["gold"],
                         context.user_data["silver"], title)
    await update.message.reply_photo(poster,
                                     reply_markup=ReplyKeyboardRemove())
    return ConversationHandler.END

async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.clear()
    await update.message.reply_text("Cancelled. Send hi to restart.",
                                    reply_markup=ReplyKeyboardRemove())
    return ConversationHandler.END

async def keep_alive(context: ContextTypes.DEFAULT_TYPE):
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            await client.get(os.environ["RENDER_EXTERNAL_URL"])
    except httpx.HTTPError as e:
        logging.warning("Keep-alive failed: %s", e)

app = Application.builder().token(os.environ["BOT_TOKEN"]).build()
is_cancel = filters.Regex(r"(?i)^\s*cancel\s*$")
is_hi = filters.Regex(r"(?i)^\s*hi\s*$")
typed = filters.TEXT & ~filters.COMMAND & ~is_cancel & ~is_hi

app.add_handler(ConversationHandler(
    entry_points=[MessageHandler(is_hi, start)],
    states={
        GOLD: [MessageHandler(typed, get_gold)],
        SILVER: [MessageHandler(typed, get_silver)],
        MESSAGE: [MessageHandler(typed, get_message)],
    },
    fallbacks=[CommandHandler("cancel", cancel),
               MessageHandler(is_cancel, cancel)],
    allow_reentry=True,
))

app.job_queue.run_repeating(keep_alive, interval=600, first=60)
app.run_webhook(
    listen="0.0.0.0",
    port=int(os.environ.get("PORT", 10000)),
    url_path="telegram",
    webhook_url=os.environ["RENDER_EXTERNAL_URL"] + "/telegram",
    secret_token=os.environ["WEBHOOK_SECRET"],
)