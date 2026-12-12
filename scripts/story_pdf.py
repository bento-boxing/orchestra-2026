"""Render the website's Story chapters, plus the Studio's Live view, into one PDF (one page each).

    cd web && npm run dev            # in another terminal
    uv run --with playwright --with pillow python -m playwright install --with-deps chromium-headless-shell
    uv run --with playwright --with pillow python scripts/story_pdf.py http://localhost:5173/ deck/trial-run.pdf /tmp/story_shots

The Live page shows the last jury run with scripts/live_jury.sh (web/public/live/events.jsonl).
"""
import asyncio, sys
from pathlib import Path
from playwright.async_api import async_playwright
from PIL import Image

URL, OUT, SHOTS = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
SHOTS.mkdir(parents=True, exist_ok=True)

async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch()
        pg = await b.new_page(viewport={"width": 1600, "height": 900}, device_scale_factor=1.5)
        await pg.goto(URL, wait_until="networkidle")
        await pg.wait_for_timeout(2500)
        ids = await pg.eval_on_selector_all("main section[id]", "els => els.map(e => e.id)")
        print("chapters:", ids)
        files = []
        for i, cid in enumerate(ids):
            el = pg.locator(f"section#{cid}")
            # scroll through the chapter so scroll-triggered animations finish
            h = await el.evaluate("e => e.getBoundingClientRect().height")
            top = await el.evaluate("e => e.getBoundingClientRect().top + window.scrollY")
            y = top
            while y < top + h:
                await pg.evaluate(f"window.scrollTo(0, {y})"); await pg.wait_for_timeout(500); y += 600
            await pg.evaluate(f"window.scrollTo(0, {top})"); await pg.wait_for_timeout(2500)
            f = SHOTS / f"{i:02d}-{cid}.png"
            await el.screenshot(path=str(f), animations="disabled")
            files.append(f)
        # Live run: the Studio's Live view on the last real live jury (web/public/live/events.jsonl)
        await pg.goto(URL + "#/studio", wait_until="networkidle"); await pg.wait_for_timeout(1500)
        await pg.get_by_role("button", name="Live").first.click(); await pg.wait_for_timeout(4000)
        f = SHOTS / "99-live.png"
        await pg.screenshot(path=str(f), full_page=True, animations="disabled")
        files.append(f)
        await b.close()
    write_pdf(files)


PAGE_W, PAGE_H = 2400, 1500  # one page size for every page: 16:10 landscape (1600 x 1000 CSS px at 1.5x)
MAX_SHRINK = 0.7             # a chapter up to ~1.4 pages tall is scaled to fit; taller ones are split


def blank_row(im: Image.Image, target: int, span: int) -> int:
    """Row nearest `target` where the image is one flat colour, so a split doesn't cut through content."""
    g = im.convert("L")
    w = g.width
    for d in range(0, span):
        for y in (target - d, target + d):
            if 0 < y < g.height:
                row = g.crop((w // 8, y, w * 7 // 8, y + 1)).getextrema()
                if row[1] - row[0] <= 6:
                    return y
    return target


def close(a, b, tol=12) -> bool:
    return all(abs(x - y) <= tol for x, y in zip(a, b))


def trim(im: Image.Image) -> Image.Image:
    """Cut the strip of page background a chapter screenshot can carry at its bottom edge."""
    bg = im.getpixel((2, 2))
    y = im.height - 1
    while y > im.height // 2 and not close(im.getpixel((2, y)), bg):
        y -= 1
    return im.crop((0, 0, im.width, y + 1))


def pieces(im: Image.Image) -> list[Image.Image]:
    if im.height * (PAGE_W / im.width) <= PAGE_H / MAX_SHRINK:
        return [im]
    n = -(-im.height // PAGE_H)
    out, top = [], 0
    for k in range(1, n):
        cut = blank_row(im, im.height * k // n, im.height // (3 * n))
        out.append(im.crop((0, top, im.width, cut))); top = cut
    out.append(im.crop((0, top, im.width, im.height)))
    return out


def on_page(im: Image.Image) -> Image.Image:
    # The chapter's own background: the commonest colour down its left edge, read before resizing
    # (resampling shifts edge pixels, which showed up as a darker border).
    edge = [im.getpixel((4, y)) for y in range(0, im.height, 7)]
    bg = max(set(edge), key=edge.count)
    s = min(PAGE_W / im.width, PAGE_H / im.height)
    im = im.resize((round(im.width * s), round(im.height * s)), Image.LANCZOS)
    page = Image.new("RGB", (PAGE_W, PAGE_H), bg)
    page.paste(im, ((PAGE_W - im.width) // 2, (PAGE_H - im.height) // 2))
    return page


def write_pdf(files: list[Path]) -> None:
    pages = [on_page(p) for f in files for p in pieces(trim(Image.open(f).convert("RGB")))]
    pages[0].save(OUT, save_all=True, append_images=pages[1:], resolution=150, quality=88)
    print("wrote", OUT, len(pages), "pages, all", f"{PAGE_W}x{PAGE_H}")


if __name__ == "__main__":
    if len(sys.argv) > 4 and sys.argv[4] == "--from-shots":
        write_pdf(sorted(SHOTS.glob("*.png")))
    else:
        asyncio.run(main())
