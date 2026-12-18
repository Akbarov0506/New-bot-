import os, io, json, base64, asyncio
from anthropic import Anthropic
from docx import Document
from docx.shared import Inches
from PIL import Image
from telegram import Update
from telegram.ext import (ApplicationBuilder, CommandHandler,
                          MessageHandler, ContextTypes, filters)

TOKEN = os.environ["TELEGRAM_TOKEN"]
ALLOWED = {int(x) for x in os.getenv("ALLOWED_USERS", "").split(",") if x.strip()}
MODEL = "claude-sonnet-5-5"
BATCH = 4
client = Anthropic()

PROMPT = """Rasmlardagi barcha misol va masalalarni o'qi va ularni test savollariga aylantir.
Qoidalar:
- Til: rasmdagi til bilan bir xil (o'zbek/rus).
- Har bir savol uchun 4 ta variant: 1 ta to'g'ri, 3 ta ishonarli noto'g'ri.
- Formulalarni oddiy matn/Unicode bilan yoz (x², √, π, a/b), LaTeX ishlatma.
- To'g'ri javobni o'zing hisoblab tekshir.
- Agar masalaga chizma/grafik/shakl tegishli bo'lsa, "rasm" maydoniga o'sha masala turgan
  rasm raqamini (1 dan boshlab, yuborilgan tartibda) va "chizma" maydoniga shaklning
  atrofidagi to'rtburchakni [x1, y1, x2, y2] ko'rinishida yoz. Koordinatalar 0 dan 1000 gacha,
  (0,0) rasmning chap-yuqori burchagi. Chizma bo'lmasa "chizma": null.
- Shart noaniq yoki o'qib bo'lmasa, "ogohlantirish" maydoniga yoz.
Faqat JSON qaytar, boshqa matn yo'q:
[{"savol": "...", "variantlar": ["A", "B", "C", "D"], "togri": 0, "yechim": "qisqa yechim",
  "rasm": 1, "chizma": null, "ogohlantirish": ""}]"""


def ask_claude(images, offset):
    content = [{"type": "image",
                "source": {"type": "base64", "media_type": "image/jpeg",
                           "data": base64.b64encode(b).decode()}} for b in images]
    content.append({"type": "text", "text": PROMPT})
    r = client.messages.create(model=MODEL, max_tokens=8000,
                               messages=[{"role": "user", "content": content}])
    t = r.content[0].text
    qs = json.loads(t[t.index("["): t.rindex("]") + 1])
    for q in qs:
        q["rasm"] = offset + int(q.get("rasm") or 1) - 1
    return qs


def crop(img_bytes, box):
    x1, y1, x2, y2 = [float(v) for v in box]
    if not (x2 > x1 and y2 > y1):
        return None
    pad = 30
    x1, y1 = max(0, x1 - pad), max(0, y1 - pad)
    x2, y2 = min(1000, x2 + pad), min(1000, y2 + pad)
    im = Image.open(io.BytesIO(img_bytes)).convert("RGB")
    W, H = im.size
    im = im.crop((int(x1 * W / 1000), int(y1 * H / 1000),
                  int(x2 * W / 1000), int(y2 * H / 1000)))
    out = io.BytesIO()
    im.save(out, "PNG")
    out.seek(0)
    return out


def build_docx(qs, imgs):
    d = Document()
    d.add_heading("Test", 0)
    for i, q in enumerate(qs, 1):
        d.add_paragraph(f"{i}. {q['savol']}")
        if q.get("chizma"):
            try:
                pic = crop(imgs[q["rasm"]], q["chizma"])
                if pic:
                    d.add_picture(pic, width=Inches(3))
            except Exception:
                pass
        for L, v in zip("ABCD", q["variantlar"]):
            d.add_paragraph(f"    {L}) {v}")
    d.add_page_break()
    d.add_heading("Javoblar kaliti", 1)
    for i, q in enumerate(qs, 1):
        line = f"{i}. {'ABCD'[q['togri']]} — {q.get('yechim', '')}"
        if q.get("ogohlantirish"):
            line += f"  ⚠ {q['ogohlantirish']}"
        d.add_paragraph(line)
    buf = io.BytesIO()
    d.save(buf)
    buf.seek(0)
    buf.name = "test.docx"
    return buf


def allowed(update):
    return not ALLOWED or update.effective_user.id in ALLOWED


async def start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        f"Sizning ID'ingiz: {update.effective_user.id}\n"
        "Rasmlarni yuboring (istalgancha), keyin /tayyor yozing.\n"
        "/tozala — yuborilgan rasmlarni o'chiradi.")


async def photo(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not allowed(update):
        return
    f = await update.message.photo[-1].get_file()
    ctx.user_data.setdefault("imgs", []).append(bytes(await f.download_as_bytearray()))
    n = len(ctx.user_data["imgs"])
    if n % 5 == 0:
        await update.message.reply_text(f"{n} ta rasm qabul qilindi. Tugagach /tayyor.")


async def clear(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    ctx.user_data["imgs"] = []
    await update.message.reply_text("Tozalandi.")


async def ready(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not allowed(update):
        return
    imgs = ctx.user_data.get("imgs", [])
    if not imgs:
        await update.message.reply_text("Avval rasm yuboring.")
        return
    await update.message.reply_text(f"{len(imgs)} ta rasm o'qilmoqda, kuting...")
    qs = []
    try:
        for i in range(0, len(imgs), BATCH):
            qs += await asyncio.to_thread(ask_claude, imgs[i:i + BATCH], i)
        buf = build_docx(qs, imgs)
    except Exception as e:
        await update.message.reply_text(f"Xatolik: {e}")
        return
    ctx.user_data["imgs"] = []
    await update.message.reply_document(buf, caption=f"{len(qs)} ta savol tayyor.")


app = ApplicationBuilder().token(TOKEN).build()
app.add_handler(CommandHandler("start", start))
app.add_handler(CommandHandler("tayyor", ready))
app.add_handler(CommandHandler("tozala", clear))
app.add_handler(MessageHandler(filters.PHOTO, photo))
app.run_polling()
  
