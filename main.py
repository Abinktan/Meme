import html
import logging
import os
import re
from pathlib import Path

from telegram import BotCommand, InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.error import BadRequest
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
)

logging.basicConfig(
    format="%(asctime)s %(name)s %(levelname)s %(message)s",
    level=logging.INFO,
)
log = logging.getLogger("bot")

BASE = Path(__file__).parent

# kunci perintah -> (nama file, label tombol, judul)
DOCS = {
    "fase": ("phases.md", "📋 Fase", "Fase Proyek"),
    "dependensi": ("dependencies.md", "🔗 Dependensi", "Dependensi & Jalur Kritis"),
    "risiko": ("risks.md", "⚠️ Risiko", "Daftar Risiko"),
    "pertanyaan": ("open-questions.md", "❓ Pertanyaan", "Pertanyaan Terbuka"),
}

WELCOME = (
    "🎬 <b>Proyek Video Animasi Berseri</b>\n"
    "Serial pendek untuk TikTok, Reels, Shorts, dan Facebook.\n\n"
    "Pilih menu di bawah ini 👇"
)


# ---------- Tampilan ----------

def menu_keyboard() -> InlineKeyboardMarkup:
    keys = list(DOCS.items())
    rows = []
    for i in range(0, len(keys), 2):
        rows.append(
            [InlineKeyboardButton(label, callback_data=f"doc:{k}") for k, (_, label, _) in keys[i : i + 2]]
        )
    return InlineKeyboardMarkup(rows)


def back_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Kembali ke menu", callback_data="menu")]])


def esc(text: str) -> str:
    return html.escape(text, quote=False)


def inline(text: str) -> str:
    """Ubah format inline Markdown menjadi HTML Telegram."""
    t = esc(text)
    t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", t)  # link -> teks saja
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    t = re.sub(r"`([^`]+)`", r"<code>\1</code>", t)
    t = re.sub(r"(?<!\w)\*(?!\s)(.+?)(?<!\s)\*(?!\w)", r"<i>\1</i>", t)
    return t


def md_to_html(md: str) -> str:
    out = []
    table_header = None
    for raw in md.splitlines():
        line = raw.rstrip()

        # tabel -> daftar per baris
        if line.lstrip().startswith("|"):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if all(set(c) <= set("-: ") for c in cells):
                continue
            if table_header is None:
                table_header = cells
                continue
            heads, vals = table_header, cells
            number = ""
            if heads and heads[0] in ("#", "No", "no"):
                number = f"{vals[0]}. "
                heads, vals = heads[1:], vals[1:]
            out.append(f"▫️ <b>{number}{inline(vals[0])}</b>")
            for head, cell in zip(heads[1:], vals[1:]):
                if cell:
                    out.append(f"      <i>{esc(head)}:</i> {inline(cell)}")
            out.append("")
            continue
        table_header = None

        if not line.strip():
            if out and out[-1] != "":
                out.append("")
            continue
        if re.fullmatch(r"-{3,}", line.strip()):
            continue

        m = re.match(r"^(#{1,3})\s+(.*)", line)
        if m:
            level, title = len(m.group(1)), inline(m.group(2))
            if level == 1:
                out.append(f"🎬 <b>{title}</b>")
            elif level == 2:
                out.append(f"\n🔹 <b>{title}</b>")
            else:
                out.append(f"\n<b>{title}</b>")
            continue

        m = re.match(r"^\s*-\s+\[( |x)\]\s+(.*)", line)
        if m:
            box = "☑️" if m.group(1) == "x" else "⬜"
            out.append(f"{box} {inline(m.group(2))}")
            continue

        m = re.match(r"^\s*[-*]\s+(.*)", line)
        if m:
            out.append(f"• {inline(m.group(1))}")
            continue

        m = re.match(r"^\s*(\d+)\.\s+(.*)", line)
        if m:
            out.append(f"{m.group(1)}. {inline(m.group(2))}")
            continue

        if line.startswith(">"):
            out.append(f"<i>{inline(line.lstrip('> '))}</i>")
            continue

        out.append(inline(line))

    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def split_text(text: str, size: int = 3800):
    parts, current = [], ""
    for line in text.splitlines(keepends=True):
        if len(current) + len(line) > size and current:
            parts.append(current)
            current = ""
        current += line
    if current.strip():
        parts.append(current)
    return parts


def find_file(name: str):
    """Cari file di repo (di folder docs/ atau langsung di folder utama)."""
    matches = [p for p in BASE.rglob(name) if ".git" not in p.parts]
    matches.sort(key=lambda p: len(p.parts))
    return matches[0] if matches else None


async def safe_send(message, text: str, markup=None):
    try:
        await message.reply_text(
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=markup,
            disable_web_page_preview=True,
        )
    except BadRequest:
        plain = html.unescape(re.sub(r"<[^>]+>", "", text))
        await message.reply_text(plain, reply_markup=markup)


async def send_menu(message):
    await safe_send(message, WELCOME, menu_keyboard())


async def send_doc(message, key: str):
    filename, _, title = DOCS[key]
    path = find_file(filename)
    if path is None:
        await safe_send(
            message,
            f"File <code>{esc(filename)}</code> tidak ditemukan di repo.",
            back_keyboard(),
        )
        return
    body = md_to_html(path.read_text(encoding="utf-8"))
    parts = split_text(body)
    for i, part in enumerate(parts):
        last = i == len(parts) - 1
        await safe_send(message, part, back_keyboard() if last else None)


# ---------- Handler ----------

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await send_menu(update.message)


async def ping(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("🏓 pong, bot hidup!")


def make_doc_handler(key: str):
    async def handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
        await send_doc(update.message, key)

    return handler


async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data or ""
    if data == "menu":
        await send_menu(query.message)
    elif data.startswith("doc:") and data[4:] in DOCS:
        await send_doc(query.message, data[4:])


async def post_init(app: Application):
    commands = [BotCommand("start", "Tampilkan menu")]
    commands += [BotCommand(k, title) for k, (_, _, title) in DOCS.items()]
    commands.append(BotCommand("ping", "Cek bot hidup"))
    await app.bot.set_my_commands(commands)


def main():
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        raise SystemExit("Variabel TELEGRAM_BOT_TOKEN belum diisi di Railway (tab Variables).")

    app = Application.builder().token(token).post_init(post_init).build()
    app.add_handler(CommandHandler(["start", "help", "menu"], start))
    app.add_handler(CommandHandler("ping", ping))
    for key in DOCS:
        app.add_handler(CommandHandler(key, make_doc_handler(key)))
    app.add_handler(CallbackQueryHandler(on_button))

    log.info("Bot berjalan (polling)...")
    app.run_polling()


if __name__ == "__main__":
    main()
