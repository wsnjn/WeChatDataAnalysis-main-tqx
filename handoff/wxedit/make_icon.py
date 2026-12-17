"""Generate a simple app icon (green chat bubble + pencil) as multi-size .ico."""
import os
import sys

from PIL import Image, ImageDraw, ImageFont

OUT = r"D:\weflow\wxedit\icon.ico"
GREEN = (7, 193, 96)
DARK = (4, 150, 75)
WHITE = (255, 255, 255)


def rounded(size):
    scale = 4
    w = size * scale
    img = Image.new("RGBA", (w, w), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    r = int(w * 0.22)
    d.rounded_rectangle([0, 0, w - 1, w - 1], radius=r, fill=GREEN)
    # 对话气泡
    bx0, by0 = int(w * 0.14), int(w * 0.17)
    bx1, by1 = int(w * 0.86), int(w * 0.66)
    d.rounded_rectangle([bx0, by0, bx1, by1], radius=int(w * 0.10), fill=WHITE)
    # 气泡尾巴
    d.polygon([(int(w * 0.30), by1 - 2), (int(w * 0.42), by1 - 2), (int(w * 0.30), int(w * 0.80))], fill=WHITE)
    # 气泡里的三个点
    cy = (by0 + by1) // 2
    for i, dx in enumerate((-0.16, 0.0, 0.16)):
        cx = int(w * (0.5 + dx))
        rr = int(w * 0.035)
        d.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], fill=GREEN)
    # 右下角铅笔
    px, py = int(w * 0.72), int(w * 0.72)
    d.rounded_rectangle([px - int(w * 0.05), py - int(w * 0.14), px + int(w * 0.05), py + int(w * 0.12)],
                        radius=int(w * 0.02), fill=DARK)
    d.polygon([(px - int(w * 0.05), py + int(w * 0.12)), (px + int(w * 0.05), py + int(w * 0.12)),
               (px, py + int(w * 0.22))], fill=(250, 200, 60))
    return img.resize((size, size), Image.LANCZOS)


def main() -> None:
    sizes = [256, 128, 64, 48, 32, 16]
    imgs = [rounded(s) for s in sizes]
    imgs[0].save(OUT, format="ICO", sizes=[(s, s) for s in sizes])
    png = OUT.replace(".ico", ".png")
    imgs[0].save(png)
    print("icon ->", OUT, os.path.getsize(OUT), "bytes; png ->", png)


if __name__ == "__main__":
    main()
