import logging
import os
from pathlib import Path

from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes

logging.basicConfig(
    format="%(asctime)s %(name)s %(levelname)s %(message)s",
    level=logging.INFO,
)
log = logging.getLogger("bot")

BASE = Path(__file__).parent

# Perintah -> file dokumen di repo
DOCS = {
    "fase": "docs/phases.md",
    "dependensi": "docs/dependencies.md",
    "risiko": "docs/risks.md",
    "pertanyaan": "docs/open-questions.md",
}

HELP = (
    "Bot proyek video animasi berseri\n\n"
    "/fase - fase proyek\n"
    "/dependensi - dependensi dan jalur kritis\n"
    "/risiko - daftar risiko\n"
    "/pertanyaan - pertanyaan terbuka\n"
    "/ping - cek bot hidup"
)


def split_text(text: str, size: int = 4000):
    """Pecah teks agar muat di batas 4096 karakter Telegram."""
    parts, current = [], ""
    for line in text.splitlines(keepends=True):
        if len(current) + len(line) > size:
            parts.append(current)
            current = ""
        current += line
    if current.strip():
        parts.append(current)
    return parts


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(HELP)


async def ping(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("pong")


def make_doc_handler(rel_path: str):
    async def handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
        path = BASE / rel_path
        if not path.exists():
            await update.message.reply_text(f"File {rel_path} tidak ditemukan di repo.")
            return
        for part in split_text(path.read_text(encoding="utf-8")):
            await update.message.reply_text(part)

    return handler


def main():
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        raise SystemExit("Variabel TELEGRAM_BOT_TOKEN belum diisi di Railway (tab Variables).")

    app = Application.builder().token(token).build()
    app.add_handler(CommandHandler(["start", "help"], start))
    app.add_handler(CommandHandler("ping", ping))
    for command, rel_path in DOCS.items():
        app.add_handler(CommandHandler(command, make_doc_handler(rel_path)))

    log.info("Bot berjalan (polling)...")
    app.run_polling()


if __name__ == "__main__":
    main()
