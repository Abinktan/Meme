"""Pembuat video teks beranimasi (9:16) tanpa layanan eksternal.

Hanya butuh Pillow dan imageio-ffmpeg (ffmpeg sudah terbawa lewat pip).
Satu baris naskah = satu adegan.
"""
import subprocess
from pathlib import Path

import imageio_ffmpeg
from PIL import Image, ImageDraw, ImageFont, ImageOps

W, H = 720, 1280
FPS = 24
SCENE_SECONDS = 2.8
FADE_IN = 0.5
FADE_OUT = 0.35
MARGIN = 70

# (warna atas, warna bawah, warna teks)
PALETTES = [
    ((255, 94, 98), (255, 195, 113), (255, 255, 255)),
    ((67, 198, 172), (25, 22, 84), (255, 255, 255)),
    ((142, 45, 226), (74, 0, 224), (255, 255, 255)),
    ((255, 214, 165), (253, 147, 194), (60, 30, 60)),
    ((17, 153, 142), (56, 239, 125), (20, 40, 30)),
]

FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
]


def load_font(size: int):
    for path in FONT_CANDIDATES:
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default(size)


def ease_out(t: float) -> float:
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


def gradient_bg(top, bottom):
    grad = Image.linear_gradient("L").resize((W, H))
    return ImageOps.colorize(grad, black=top, white=bottom).convert("RGB")


def text_layer(text, color):
    """Gambar teks di layer transparan, ukuran font menyesuaikan panjang teks."""
    max_width = W - 2 * MARGIN
    for size in (84, 72, 62, 54, 46, 40):
        font = load_font(size)
        lines = wrap_text(text, font, max_width)
        if len(lines) <= 7 or size == 40:
            break
    line_h = int(size * 1.3)
    total_h = line_h * len(lines)
    y = (H - total_h) // 2

    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    shadow = (0, 0, 0, 90)
    for line in lines:
        x = (W - font.getlength(line)) / 2
        draw.text((x + 3, y + 4), line, font=font, fill=shadow, stroke_width=2, stroke_fill=shadow)
        draw.text((x, y), line, font=font, fill=color + (255,), stroke_width=2, stroke_fill=color + (255,))
        y += line_h
    return layer


def render_video(scenes, out_path):
    """Buat video mp4 dari daftar teks adegan. Mengembalikan out_path."""
    out_path = str(out_path)
    frames_per_scene = int(SCENE_SECONDS * FPS)
    total_frames = frames_per_scene * len(scenes)

    cmd = [
        imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
        "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart", out_path,
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)

    try:
        frame_no = 0
        for idx, text in enumerate(scenes):
            top, bottom, color = PALETTES[idx % len(PALETTES)]
            bg = gradient_bg(top, bottom)
            layer = text_layer(text, color)
            alpha = layer.getchannel("A")

            for f in range(frames_per_scene):
                t = f / FPS
                # masuk: geser naik + fade in, keluar: fade out
                if t < FADE_IN:
                    k = ease_out(t / FADE_IN)
                    opacity, dy = k, int((1 - k) * 60)
                elif t > SCENE_SECONDS - FADE_OUT:
                    opacity, dy = max(0.0, (SCENE_SECONDS - t) / FADE_OUT), 0
                else:
                    opacity, dy = 1.0, 0

                frame = bg.copy()
                if opacity > 0:
                    a = alpha.point(lambda v, o=opacity: int(v * o))
                    frame.paste(layer, (0, dy), a)

                # bilah progres di bawah
                frame_no += 1
                bar_w = int(W * frame_no / total_frames)
                ImageDraw.Draw(frame).rectangle([0, H - 14, bar_w, H], fill=color)

                proc.stdin.write(frame.tobytes())
        proc.stdin.close()
        if proc.wait() != 0:
            raise RuntimeError("ffmpeg gagal membuat video")
    except Exception:
        proc.kill()
        raise
    return out_path
