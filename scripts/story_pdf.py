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
    ims = [Image.open(f).convert("RGB") for f in files]
    ims[0].save(OUT, save_all=True, append_images=ims[1:], resolution=150)
    print("wrote", OUT, len(ims), "pages", [im.size for im in ims])

asyncio.run(main())
