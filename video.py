"""Pembuat video kartun sederhana (9:16) dari naskah dialog.

Karakter digambar lewat kode: mulut bergerak saat bicara, berkedip, bernapas,
ada gelembung dialog dengan efek ketik. Hanya butuh Pillow dan imageio-ffmpeg.

Format naskah (satu baris = satu adegan), contoh:
    Dian: "Put, boleh aku bicara sesuatu?"
    Puput: "Bicara apa?"
    Dian menggenggam tangan Puput. "Maukah kamu menjadi istriku?"
Awalan nomor dan waktu seperti "3 15-22 detik" otomatis dibaca sebagai durasi.
"""
import math
import re
import subprocess
from functools import lru_cache
from pathlib import Path

import imageio_ffmpeg
from PIL import Image, ImageDraw, ImageFont

W, H = 720, 1280
FPS = 24
FLOOR_Y = 1040
BASE_Y = 1110
MAX_SCENES = 14
MAX_CAST = 4
MAX_TOTAL = 90.0

SLOTS = {1: [360], 2: [190, 530], 3: [120, 360, 600], 4: [90, 270, 450, 630]}
SCALES = {1: 1.15, 2: 1.0, 3: 0.82, 4: 0.68}

SKIN = [(255, 224, 189), (241, 194, 125), (224, 172, 105), (198, 134, 66)]
HAIR = [(50, 35, 30), (30, 30, 38), (120, 70, 30), (205, 160, 70), (110, 40, 45)]
SHIRT = [(231, 76, 60), (52, 152, 219), (155, 89, 182), (241, 196, 15), (46, 204, 113), (230, 126, 34)]
PANTS = [(52, 73, 94), (44, 62, 80), (90, 70, 60)]

NARRATION = {"narator", "narrator", "narasi", "scene", "adegan", "suasana", "visual",
             "teks", "judul", "catatan", "note", "suara", "sfx", "musik", "hook", "cta", "penutup"}
TITLE_F = {"ibu", "bu", "mama", "bunda", "nenek", "mbak", "tante"}
TITLE_M = {"pak", "bapak", "ayah", "papa", "kakek", "mas", "om", "abang"}
TITLE_RE = "Ibu|Bu|Pak|Bapak|Mama|Papa|Ayah|Bunda|Kak|Mbak|Mas|Nenek|Kakek|Om|Tante|Abang"
STOP_FIRST = {"tiba", "lalu", "kemudian", "akhirnya", "tapi", "namun", "saat", "ketika", "sementara",
              "setelah", "sebelum", "dan", "karena", "maka", "jadi", "semua", "semuanya", "suasana"}
SPEECH_VERBS = ("berkata|bilang|berteriak|bertanya|menjawab|ujar|teriak|tanya|jawab|berbisik|"
                "membentak|menyahut|mengatakan|memanggil|menangis|tertawa|bergumam|menyela")

CHAR_MAP = str.maketrans({"\u201c": '"', "\u201d": '"', "\u201e": '"', "\u2018": "'", "\u2019": "'",
                          "\u2013": "-", "\u2014": "-", "\u2026": "...", "\u00a0": " "})
PREFIX = re.compile(r"^\s*(?:\d{1,2}[.)]?\s+)?(\d+)\s*-\s*(\d+)\s*(?:detik|dtk|sec|s)\b[:.\s]*", re.I)
NAME_COLON = re.compile(r"^([A-Z][\w']*(?:\s+[A-Z][\w']*){0,2})\s*:\s*(.+)$")


# ---------------------------------------------------------------- Naskah

def sanitize(s: str) -> str:
    s = s.translate(CHAR_MAP)
    return "".join(ch for ch in s if ord(ch) < 0x250).strip()


def parse_line(text, known):
    """-> (speaker | None, dialogue | None, caption | None)"""
    m = NAME_COLON.match(text)
    if m:
        name, rest = m.group(1), m.group(2).strip()
        notes = re.findall(r"\(([^)]*)\)", rest)
        rest = re.sub(r"\([^)]*\)", "", rest)
        quoted = re.findall(r'"([^"]+)"', rest)
        dialogue = " ".join(q.strip() for q in quoted) if quoted else rest.strip().strip('"').strip()
        caption = " ".join(n.strip() for n in notes) or None
        if name.lower() in NARRATION:
            return None, None, dialogue
        return name, dialogue, caption

    if '"' in text:
        first = text.index('"')
        pre = text[:first].strip()
        quoted = re.findall(r'"([^"]+)"', text) or [text[first + 1:]]
        dialogue = " ".join(q.strip() for q in quoted)
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", pre) if s.strip()]
        speaker, caption_parts = None, sentences
        if sentences:
            last = sentences[-1]
            cand = re.match(r"^([A-Z][\w']*(?:\s+[A-Z][\w']*)?)", last)
            if cand and cand.group(1).split()[0].lower() in STOP_FIRST:
                cand = None
            if cand:
                speaker = cand.group(1)
            else:
                for name in sorted(known, key=len, reverse=True):
                    mm = re.search(rf"(?:\b({TITLE_RE})\s+)?\b{re.escape(name)}\b", last)
                    if mm:
                        speaker = (mm.group(1) + " " if mm.group(1) else "") + name
                        break
            intro = last.rstrip().endswith((":", ",")) or re.search(rf"\b({SPEECH_VERBS})", last, re.I)
            caption_parts = sentences[:-1] if intro else sentences
        caption = " ".join(caption_parts) or None
        return speaker, dialogue, caption

    return None, None, text


def mood_of(text):
    if not text:
        return "normal"
    if "?!" in text or "!?" in text or (sum(c.isupper() for c in text) > 6 and text.upper() == text):
        return "shock"
    if "!" in text:
        return "excited"
    if "..." in text:
        return "sad"
    return "normal"


def parse_script(text: str):
    """Ubah naskah jadi daftar adegan. Melempar ValueError bila naskah bermasalah."""
    lines = [sanitize(raw) for raw in text.splitlines()]
    parsed = []
    for line in lines:
        if not line:
            continue
        start = end = None
        m = PREFIX.match(line)
        if m:
            start, end = int(m.group(1)), int(m.group(2))
            line = line[m.end():].strip()
        else:
            line = re.sub(r"^\d{1,2}[.)]\s+", "", line)
        if line:
            parsed.append((line, start, end))
    if not parsed:
        raise ValueError("Naskahnya kosong.")
    if len(parsed) > MAX_SCENES:
        raise ValueError(f"Terlalu banyak adegan ({len(parsed)}). Maksimal {MAX_SCENES}.")

    known = set()
    for line, _, _ in parsed:
        m = NAME_COLON.match(line)
        if m and m.group(1).lower() not in NARRATION:
            known.add(m.group(1))

    scenes, order = [], []
    for line, start, end in parsed:
        speaker, dialogue, caption = parse_line(line, known)
        if speaker and not dialogue:
            speaker, caption = None, caption or line
        if speaker:
            key = speaker.lower()
            if key not in order:
                order.append(key)
        scenes.append({"speaker": speaker, "text": (dialogue or "")[:220] or None,
                       "caption": (caption or "")[:160] or None, "start": start, "end": end})

    allowed = set(order[:MAX_CAST])
    for sc in scenes:
        if sc["speaker"] and sc["speaker"].lower() not in allowed:
            sc["caption"] = f'{sc["speaker"]}: {sc["text"]}'[:160]
            sc["speaker"], sc["text"] = None, None
        sc["key"] = sc["speaker"].lower() if sc["speaker"] else None
        sc["mood"] = mood_of(sc["text"])
        body = (sc["text"] or "") + (sc["caption"] or "")
        if sc["start"] is not None and sc["end"] is not None and sc["end"] > sc["start"]:
            d = sc["end"] - sc["start"]
        else:
            d = 1.8 + 0.065 * len(body)
        d = min(9.0, max(2.5, d, 1.5 + 0.045 * len(body)))
        sc["duration"] = d

    total = sum(sc["duration"] for sc in scenes)
    if total > MAX_TOTAL:
        factor = MAX_TOTAL / total
        for sc in scenes:
            sc["duration"] = max(2.0, sc["duration"] * factor)
    return scenes


def build_cast(scenes):
    names = {}
    for sc in scenes:
        if sc["speaker"] and sc["key"] not in names:
            names[sc["key"]] = sc["speaker"]
    cast = []
    for i, (key, name) in enumerate(names.items()):
        first = next((idx for idx, sc in enumerate(scenes) if re.search(
            rf"\b{re.escape(name)}\b", " ".join(filter(None, [sc["caption"], sc["text"], sc["speaker"]])), re.I)), 0)
        first_word = name.split()[0].lower()
        if first_word in TITLE_F:
            style = "bun"
        elif first_word in TITLE_M:
            style = "short"
        else:
            style = "short" if i % 2 == 0 else "long"
        cast.append({
            "key": key, "name": name, "i": i, "first": first, "style": style,
            "skin": SKIN[(i + 1) % len(SKIN)], "hair": HAIR[(i * 2 + 1) % len(HAIR)],
            "shirt": SHIRT[(i * 2) % len(SHIRT)], "pants": PANTS[i % len(PANTS)],
            "phase": i * 1.7,
        })
    return cast


# ---------------------------------------------------------------- Gambar

@lru_cache(maxsize=64)
def load_font(size: int):
    for path in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                 "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf"):
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default(size)


def ease_out(t):
    t = max(0.0, min(1.0, t))
    return 1 - (1 - t) ** 3


def wrap_text(text, font, max_width):
    lines, current = [], ""
    for word in text.split():
        trial = f"{current} {word}".strip()
        if font.getlength(trial) <= max_width or not current:
            current = trial
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def make_background():
    sky = Image.linear_gradient("L").resize((W, FLOOR_Y + 60))
    top, bottom = (120, 195, 255), (255, 238, 215)
    bg = Image.new("RGB", (W, H), (112, 190, 108))
    gradient = Image.merge("RGB", [sky.point(lambda v, a=top[i], b=bottom[i]: int(a + (b - a) * v / 255)) for i in range(3)])
    bg.paste(gradient, (0, 0))
    d = ImageDraw.Draw(bg)
    d.ellipse([(560, 70), (680, 190)], fill=(255, 236, 130))
    d.ellipse([(-250, 880), (520, 1300)], fill=(160, 218, 148))
    d.ellipse([(260, 930), (1020, 1340)], fill=(138, 204, 128))
    d.rectangle([(0, FLOOR_Y), (W, H)], fill=(112, 190, 108))
    d.rectangle([(0, FLOOR_Y), (W, FLOOR_Y + 12)], fill=(92, 166, 90))
    return bg


def draw_clouds(d, g):
    for i, (y, speed, sz) in enumerate([(150, 14, 1.0), (330, 9, 0.8), (240, 20, 0.6)]):
        x = (i * 260 + g * speed) % (W + 400) - 200
        for dx, dy, r in ((0, 0, 38), (40, -12, 46), (86, 0, 36), (40, 14, 34)):
            cx, cy = x + dx * sz, y + dy * sz
            d.ellipse([cx - r * sz, cy - r * sz * 0.7, cx + r * sz, cy + r * sz * 0.7], fill=(255, 255, 255))


def character_layer(c, t, speaking, mood, look, scale, reaction):
    """Gambar satu karakter (2x lalu diperkecil agar halus). -> (layer, ox, oy)"""
    f = 2 * scale
    cw, ch = int(420 * f), int(580 * f)
    layer = Image.new("RGBA", (cw, ch), (235, 242, 250, 0))
    d = ImageDraw.Draw(layer)
    ox, oy = cw / 2, ch - 20 * f

    def P(x, y):
        return (ox + x * f, oy + y * f)

    def circle(x, y, r, fill):
        d.ellipse([P(x - r, y - r), P(x + r, y + r)], fill=fill)

    def ell(x, y, rx, ry, fill):
        d.ellipse([P(x - rx, y - ry), P(x + rx, y + ry)], fill=fill)

    skin, hair, shirt, pants = c["skin"], c["hair"], c["shirt"], c["pants"]
    dark = (45, 35, 40)
    sleeve = tuple(int(v * 0.86) for v in shirt)
    ph = c["phase"]
    bob = math.sin(t * 2.2 + ph) * 3
    if speaking:
        bob = -abs(math.sin(t * 7 + ph)) * 6

    # kaki dan sepatu
    for sx in (-31, 31):
        d.rounded_rectangle([P(sx - 19, -118), P(sx + 19, -6)], radius=int(10 * f), fill=pants)
        ell(sx + (4 if sx > 0 else -4), -6, 30, 13, (60, 45, 45))

    hy = -388 + bob

    # rambut panjang di belakang badan (terlihat sebagai helai di samping bahu)
    if c["style"] == "long":
        d.rounded_rectangle([P(-104, hy - 60), P(104, hy + 175)], radius=int(46 * f), fill=hair)

    # badan
    d.rounded_rectangle([P(-72, -312 + bob), P(72, -105 + bob)], radius=int(38 * f), fill=shirt)
    d.rectangle([P(-18, -340 + bob), P(18, -300 + bob)], fill=skin)

    # lengan
    sway = math.sin(t * 1.6 + ph) * 4
    arms = [((-70, -285 + bob), (-95, -150 + bob + sway))]
    if speaking:
        s = math.sin(t * 6 + ph)
        arms.append(((70, -285 + bob), (120 + 8 * s, -285 - 38 * (0.5 + 0.5 * s) + bob)))
    else:
        arms.append(((70, -285 + bob), (95, -150 + bob - sway)))
    for (sx, sy), (hx, hy_) in arms:
        d.line([P(sx, sy), P(hx, hy_)], fill=sleeve, width=int(34 * f))
        circle(sx, sy, 17, sleeve)
        circle(hx, hy_, 20, skin)

    # kepala
    if c["style"] == "bun":
        circle(0, hy - 100, 38, hair)
    circle(-93, hy + 5, 16, skin)
    circle(93, hy + 5, 16, skin)
    circle(0, hy, 95, skin)
    if c["style"] == "short":
        d.chord([P(-100, hy - 102), P(100, hy + 10)], 180, 360, fill=hair)
    else:
        d.chord([P(-102, hy - 102), P(102, hy + 30)], 180, 360, fill=hair)

    # mata
    big = mood == "shock" or reaction == "shock"
    er = 23 if big else 20
    blinking = (t + ph) % 3.6 < 0.14
    for sx in (-36, 36):
        if blinking:
            d.line([P(sx - 14, hy - 2), P(sx + 14, hy - 2)], fill=dark, width=int(5 * f))
        else:
            circle(sx, hy - 2, er, (255, 255, 255))
            pr = 8 if big else 10
            circle(sx + look * 6, hy - 2, pr, dark)
            circle(sx + look * 6 + 3, hy - 6, 3, (255, 255, 255))

    # alis
    lift = {"excited": 8, "shock": 16}.get(mood, 0)
    if reaction == "shock":
        lift = 14
    for sgn in (-1, 1):
        if mood == "sad":
            p1, p2 = (sgn * 52, hy - 24), (sgn * 20, hy - 38)
        else:
            p1, p2 = (sgn * 52, hy - 28 - lift), (sgn * 20, hy - 30 - lift)
        d.line([P(*p1), P(*p2)], fill=dark, width=int(7 * f))

    # pipi merona dan mulut
    ell(-58, hy + 30, 16, 10, (255, 160, 170))
    ell(58, hy + 30, 16, 10, (255, 160, 170))
    my = hy + 52
    if speaking:
        amp = 1.5 if mood in ("shock", "excited") else 1.0
        o = abs(math.sin(t * 13 + ph)) * (0.45 + 0.55 * abs(math.sin(t * 4.7)))
        mw, mh = 28 + 8 * o, 6 + 28 * o * amp
        ell(0, my, mw, mh, (140, 30, 50))
        if mh > 18:
            ell(0, my + mh * 0.45, mw * 0.6, mh * 0.35, (235, 105, 115))
    elif reaction == "shock":
        ell(0, my + 4, 15, 19, (140, 30, 50))
    elif mood == "sad":
        d.arc([P(-22, my + 2), P(22, my + 30)], 200, 340, fill=dark, width=int(5 * f))
    else:
        d.arc([P(-26, my - 22), P(26, my + 8)], 20, 160, fill=dark, width=int(5 * f))

    return layer.reduce(2), ox / 2, oy / 2


def draw_partial(draw, lines, font, cx, y, lh, color, count):
    remaining = count
    for line in lines:
        if remaining <= 0:
            break
        w = font.getlength(line)
        draw.text((cx - w / 2, y), line[:remaining], font=font, fill=color)
        remaining -= len(line) + 1
        y += lh


def build_overlay(sc, head_x, head_top):
    """Gelembung dialog dan banner narasi untuk satu adegan (digambar 2x)."""
    S = 2
    layer = Image.new("RGBA", (W * S, H * S), (255, 255, 255, 0))
    d = ImageDraw.Draw(layer)
    info = {"cap": None, "bubble": None}

    def rect(x0, y0, x1, y1, r, fill):
        d.rounded_rectangle([(x0 * S, y0 * S), (x1 * S, y1 * S)], radius=r * S, fill=fill)

    y_cursor = 50
    if sc["caption"]:
        font = load_font(34)
        lines = wrap_text(sc["caption"], font, W - 80 - 48)
        lh = 44
        h = len(lines) * lh + 36
        rect(40, 50, W - 40, 50 + h, 26, (35, 35, 60, 255))
        info["cap"] = {"lines": lines, "font": font, "y": 50 + 18, "lh": lh}
        y_cursor = 50 + h + 25

    if sc["text"] and head_x is not None:
        bottom = max(380, min(610, head_top - 45))
        avail = bottom - y_cursor
        for size in (48, 44, 40, 36, 32, 28):
            font = load_font(size)
            lines = wrap_text(sc["text"], font, 584)
            lh = int(size * 1.28)
            h = len(lines) * lh + 52
            if h <= avail:
                break
        tw = max(font.getlength(line) for line in lines)
        bw = max(160, min(W - 60, int(tw + 60)))
        x0 = int(min(max(head_x - bw / 2, 30), W - 30 - bw))
        x1 = x0 + bw
        y1 = bottom
        y0 = y1 - h
        tail_x = min(max(head_x, x0 + 45), x1 - 45)
        tip = (head_x, max(head_top - 10, y1 + 25))
        tail = [((tail_x - 22) * S, (y1 - 6) * S), ((tail_x + 22) * S, (y1 - 6) * S), (tip[0] * S, tip[1] * S)]
        outline = (55, 55, 80, 255)
        d.rounded_rectangle([((x0 - 4) * S, (y0 - 4) * S), ((x1 + 4) * S, (y1 + 4) * S)], radius=34 * S, fill=outline)
        d.polygon(tail, fill=outline)
        d.line(tail + [tail[0]], fill=outline, width=8 * S, joint="curve")
        rect(x0, y0, x1, y1, 30, (255, 255, 255, 255))
        d.polygon(tail, fill=(255, 255, 255, 255))
        info["bubble"] = {"lines": lines, "font": font, "lh": lh, "cx": (x0 + x1) / 2, "y": y0 + 26}

    return layer.reduce(S), info


def render_video(scenes, out_path):
    """Buat video mp4 dari hasil parse_script(). Mengembalikan out_path."""
    out_path = str(out_path)
    cast = build_cast(scenes)
    n = len(cast)
    slots = SLOTS.get(n, [])
    scale = SCALES.get(n, 1.0)
    bg = make_background()
    total_frames = sum(max(1, int(sc["duration"] * FPS)) for sc in scenes)

    cmd = [
        imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
        "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart", out_path,
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    try:
        frame_no = 0
        for idx, sc in enumerate(scenes):
            dur = sc["duration"]
            frames = max(1, int(dur * FPS))
            visible = [c for c in cast if c["first"] <= idx]
            speaker = next((c for c in cast if c["key"] == sc["key"]), None) if sc["key"] else None
            head_x = slots[speaker["i"]] if speaker else None
            head_top = BASE_Y - 480 * scale
            overlay, info = build_overlay(sc, head_x, head_top)
            alone = n == 0  # tidak ada karakter: tampilkan teks besar di tengah
            text_len = len(sc["text"] or "")
            type_time = max(0.3, min(dur * 0.6, text_len * 0.035))

            for f in range(frames):
                t = f / FPS
                frame = bg.copy()
                d = ImageDraw.Draw(frame)
                draw_clouds(d, frame_no / FPS)

                order = sorted(visible, key=lambda c: c is speaker)
                for c in order:
                    cx = slots[c["i"]]
                    if c["first"] == idx and idx > 0:
                        cx += (1 - ease_out(t / 0.6)) * (700 if cx > 360 else -700)
                    is_sp = c is speaker
                    look = 0 if (is_sp or not speaker) else (1 if head_x > cx else -1)
                    reaction = "shock" if (speaker and not is_sp and sc["mood"] == "shock") else None
                    speaking = is_sp and t < dur * 0.85
                    layer, ox, oy = character_layer(c, t, speaking, sc["mood"] if is_sp else "normal",
                                                    look, scale, reaction)
                    frame.paste(layer, (int(cx - ox), int(BASE_Y - oy)), layer)
                    tag = load_font(30)
                    tw = tag.getlength(c["name"])
                    d.text((cx - tw / 2, BASE_Y + 16), c["name"], font=tag, fill=(255, 255, 255),
                           stroke_width=3, stroke_fill=(45, 60, 45))

                if alone:
                    font = load_font(56)
                    lines = wrap_text(sc["caption"] or sc["text"] or "", font, W - 140)
                    y = (H - len(lines) * 74) // 2
                    for line in lines:
                        w = font.getlength(line)
                        d.text(((W - w) / 2, y), line, font=font, fill=(255, 255, 255),
                               stroke_width=3, stroke_fill=(40, 60, 90))
                        y += 74
                else:
                    frame.paste(overlay, (0, 0), overlay)
                    d = ImageDraw.Draw(frame)
                    if info["cap"]:
                        cinfo = info["cap"]
                        draw_partial(d, cinfo["lines"], cinfo["font"], W / 2, cinfo["y"], cinfo["lh"],
                                     (255, 255, 255), 10 ** 6)
                    if info["bubble"]:
                        b = info["bubble"]
                        count = int(text_len * min(1.0, t / type_time)) + 1
                        draw_partial(d, b["lines"], b["font"], b["cx"], b["y"], b["lh"], (30, 30, 50), count)

                fade = max(0.0, 1 - t / 0.2) if idx == 0 else 0.0
                if fade > 0:
                    frame = Image.blend(frame, Image.new("RGB", (W, H), (20, 20, 30)), fade)

                frame_no += 1
                ImageDraw.Draw(frame).rectangle([0, H - 12, int(W * frame_no / total_frames), H],
                                                fill=(255, 255, 255))
                proc.stdin.write(frame.tobytes())
        proc.stdin.close()
        if proc.wait() != 0:
            raise RuntimeError("ffmpeg gagal membuat video")
    except Exception:
        proc.kill()
        raise
    return out_path
