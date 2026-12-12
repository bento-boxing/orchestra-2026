"""Build the pitch deck as a PDF from the site's real data.

    uv run --with reportlab --with matplotlib --with pillow --with imageio-ffmpeg python deck/make_deck.py

Writes deck/trial-run.pdf. Numbers come from web/public/data/*.json and the playbook text from
web/src/story/playbookContent.ts; film stills come from web/public/film/night-knock.mp4.
PDF cannot play animation, so the film appears as still frames.
"""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
from pathlib import Path

import imageio_ffmpeg
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from PIL import Image, ImageEnhance
from reportlab.lib.colors import HexColor
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph
from reportlab.lib.styles import ParagraphStyle

ROOT = Path(__file__).resolve().parent.parent
PUB = ROOT / "web/public"
OUT = ROOT / "deck/trial-run.pdf"
W, H = 960, 540
NIGHT, FROST, SLATE, ACCENT, INK = "#0d1420", "#e8eef5", "#8a9bb3", "#f2b84b", "#1b2636"

metrics = json.loads((PUB / "data/metrics.json").read_text())
jury = json.loads((PUB / "data/jury.json").read_text())
case = json.loads((ROOT / "data/storm_lake/case/night_knock.json").read_text())
facts = json.loads((ROOT / "data/storm_lake/results/playbook/playbook_facts.json").read_text())
titles = {a["id"]: a["title"] for a in case["arguments"]}
tmp = Path(tempfile.mkdtemp())


def clean(s: str) -> str:
    return s.replace("−", "-")


def playbook() -> dict:
    """Pull the five points a side out of playbookContent.ts (the site's single source)."""
    ts = (ROOT / "web/src/story/playbookContent.ts").read_text()
    body = ts[ts.index("export const PLAYBOOK"):]
    sides = []
    for m in re.finditer(r'side: "(\w+)",\s*aim: "([^"]+)",\s*points: \[(.*?)\]', body, re.S):
        pts = re.findall(r'"((?:[^"\\]|\\.)*)"', m.group(3))
        sides.append({"side": m.group(1), "aim": m.group(2), "points": pts})
    head = re.search(r'headline: "([^"]+)"', body).group(1)
    return {"headline": head, "sides": sides}


def film_stills(times: list[float]) -> list[Path]:
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    out = []
    for i, t in enumerate(times):
        p = tmp / f"still{i}.jpg"
        subprocess.run([ff, "-loglevel", "error", "-y", "-ss", str(t), "-i", str(PUB / "film/night-knock.mp4"),
                        "-frames:v", "1", "-q:v", "3", str(p)], check=True)
        out.append(p)
    return out


def darken(path: Path, f: float = 0.35) -> ImageReader:
    im = ImageEnhance.Brightness(Image.open(path).convert("RGB")).enhance(f)
    return ImageReader(im)


def cover(c, img: ImageReader, x, y, w, h):
    iw, ih = img.getSize()
    s = max(w / iw, h / ih)
    dw, dh = iw * s, ih * s
    c.saveState()
    p = c.beginPath(); p.rect(x, y, w, h); c.clipPath(p, stroke=0, fill=0)
    c.drawImage(img, x + (w - dw) / 2, y + (h - dh) / 2, dw, dh)
    c.restoreState()


def bg(c, color=NIGHT):
    c.setFillColor(HexColor(color)); c.rect(0, 0, W, H, stroke=0, fill=1)


def kicker(c, text, x=60, y=H - 70):
    c.setFillColor(HexColor(ACCENT)); c.setFont("Helvetica-Bold", 13)
    c.drawString(x, y, text.upper())


def para(c, text, x, y_top, w, size=20, color=FROST, font="Helvetica", leading=None):
    st = ParagraphStyle("p", fontName=font, fontSize=size, leading=leading or size * 1.3, textColor=HexColor(color))
    p = Paragraph(clean(text), st)
    _, h = p.wrap(w, H)
    p.drawOn(c, x, y_top - h)
    return y_top - h


def head(c, text, x=60, y_top=H - 90, w=840, size=40):
    return para(c, text, x, y_top, w, size=size, font="Times-Roman", leading=size * 1.15)


def footer(c, n):
    c.setFillColor(HexColor(SLATE)); c.setFont("Helvetica", 9)
    c.drawString(60, 22, "Trial Run  ·  simulated jurors, fictional case")
    c.drawRightString(W - 60, 22, str(n))


def chart_votes() -> Path:
    v = facts["verdicts"]["juror_final_votes"]
    rows = [("Manslaughter", v["B"]["share"], ACCENT), ("Not guilty", v["C"]["share"], FROST), ("Murder", v["A"]["share"], SLATE)]
    fig, ax = plt.subplots(figsize=(6, 2.6), dpi=200)
    fig.patch.set_facecolor(NIGHT); ax.set_facecolor(NIGHT)
    for i, (lab, sh, col) in enumerate(rows):
        ax.barh(i, sh * 100, color=col, height=0.6)
        ax.text(sh * 100 + 1.5, i, f"{round(sh * 100)}%", va="center", color=FROST, fontsize=14)
    ax.set_yticks(range(3), [r[0] for r in rows], color=FROST, fontsize=13)
    ax.invert_yaxis(); ax.set_xlim(0, 85); ax.set_xticks([])
    for s in ax.spines.values(): s.set_visible(False)
    ax.tick_params(length=0)
    p = tmp / "votes.png"; fig.tight_layout(); fig.savefig(p, facecolor=NIGHT); plt.close(fig)
    return p


def chart_args() -> Path:
    rows = []
    for a in facts["arguments"]:
        own = a["share_moved_toward_guilty"] if a["side"] == "prosecution" else a["share_moved_toward_not_guilty"]
        rows.append((f'{a["id"]}  {titles[a["id"]]}', own * 100, a["side"]))
    rows.sort(key=lambda r: r[1])
    fig, ax = plt.subplots(figsize=(8.4, 4.4), dpi=200)
    fig.patch.set_facecolor(NIGHT); ax.set_facecolor(NIGHT)
    for i, (lab, v, side) in enumerate(rows):
        ax.barh(i, v, color=ACCENT if side == "prosecution" else FROST, height=0.65)
        ax.text(v + 1, i, f"{round(v)}%", va="center", color=FROST, fontsize=9)
    ax.set_yticks(range(len(rows)), [r[0] for r in rows], color=FROST, fontsize=9)
    ax.set_xlim(0, 105); ax.set_xticks([])
    for s in ax.spines.values(): s.set_visible(False)
    ax.tick_params(length=0)
    p = tmp / "args.png"; fig.tight_layout(); fig.savefig(p, facecolor=NIGHT); plt.close(fig)
    return p


def main() -> None:
    c = canvas.Canvas(str(OUT), pagesize=(W, H))
    c.setTitle("Trial Run")
    n = 0
    juries, cost, wall = metrics["juries_simulated"], metrics["cost_usd_total"], metrics.get("wall_clock_minutes", 32)
    stills = film_stills([3, 9, 15])
    v = facts["verdicts"]; hung = v["hung_juries"]; ji = facts["judge_instruction"]

    # 1 Title
    n += 1; bg(c); cover(c, darken(PUB / "gen/hero-thousand.jpg", 0.3), 0, 0, W, H)
    kicker(c, "Trial Run", y=H - 150)
    head(c, "Give your case a trial run.", y_top=H - 170, size=64)
    para(c, f"Test your argument on {juries} simulated juries from Storm Lake, Iowa, before the one that counts. See who it moves.",
         60, H - 270, 700, size=22)

    c.showPage()
    # 2 Problem
    n += 1; bg(c); kicker(c, "The problem")
    head(c, "Lawyers get one jury. Mock trials buy them two or three more, at a price.")
    for i, (t, lines, col) in enumerate([
        ("A mock trial today", ["1-3 juries", "Weeks to recruit and run", "$150k-$300k per study"], SLATE),
        ("Trial Run", [f"{juries} juries", f"{wall} minutes, run in parallel", f"${cost:,.2f} in AI costs"], ACCENT)]):
        x = 60 + i * 440
        c.setFillColor(HexColor(INK)); c.roundRect(x, 90, 400, 250, 10, stroke=0, fill=1)
        c.setFillColor(HexColor(col)); c.setFont("Helvetica-Bold", 18); c.drawString(x + 30, 300, t)
        c.setFillColor(HexColor(FROST))
        for j, line in enumerate(lines):
            c.setFont("Times-Roman", 34 if j == 0 else 20)
            c.drawString(x + 30, 245 - j * 50, line)
    footer(c, n); c.showPage()

    # 3 Case
    n += 1; bg(c); kicker(c, "The case")
    head(c, case["title"], size=44)
    para(c, "A blizzard night outside Storm Lake. Someone knocks at a farmhouse door. Dale Hendricks, 68 and alone, "
            "fires through it and kills Mateo, a young man stranded in the storm. Murder, manslaughter, or self-defense?",
         60, H - 160, 620, size=20)
    for i, s in enumerate(stills):
        cover(c, ImageReader(str(s)), 60 + i * 290, 70, 270, 152)
    para(c, "Stills from the case film. Fictional case: the town is real, the people are not.", 60, 62, 840, size=11, color=SLATE)
    footer(c, n); c.showPage()

    # 4 Jurors
    n += 1; bg(c); kicker(c, "The jurors")
    head(c, f"{metrics['juror_agents']:,} AI jurors, drawn the way the county draws its jury pool.", size=28)
    for i, j in enumerate(jury["jurors"][:12]):
        col, row = i % 6, i // 6
        x, y = 60 + col * 143, 280 - row * 160
        img = PUB / f"gen/juror-{j['resident_id']}.jpg"
        if img.exists():
            cover(c, ImageReader(str(img)), x, y, 120, 120)
        c.setFillColor(HexColor(FROST)); c.setFont("Helvetica-Bold", 10); c.drawString(x, y - 14, f"{j['name']}, {j['age']}")
        c.setFillColor(HexColor(SLATE)); c.setFont("Helvetica", 9); c.drawString(x, y - 27, j["occupation"][:26])
    para(c, "Each juror is a synthetic Storm Lake resident built from census and survey data, played by Claude Haiku 5.5. "
            "Names and portraits are generated.", 60, 64, 840, size=11, color=SLATE)
    footer(c, n); c.showPage()

    # 5 How it runs
    n += 1; bg(c); kicker(c, "How a trial runs")
    head(c, "Every juror reads the case and gives a verdict and a reason at every step.", size=34)
    steps = [("Gut reaction", "Before any evidence"), ("Evidence", "Witnesses, the 911 call, the crime lab"),
             ("15 arguments", "7 prosecution, 8 defense, one at a time"),
             ("Deliberation", "Jurors take turns, up to 9 rounds; the judge pushes a stuck jury once")]
    for i, (t, d) in enumerate(steps):
        x = 60 + i * 215
        c.setFillColor(HexColor(INK)); c.roundRect(x, 170, 195, 170, 10, stroke=0, fill=1)
        c.setFillColor(HexColor(ACCENT)); c.setFont("Times-Roman", 34); c.drawString(x + 18, 295, str(i + 1))
        c.setFillColor(HexColor(FROST)); c.setFont("Helvetica-Bold", 16); c.drawString(x + 18, 265, t)
        para(c, d, x + 18, 255, 165, size=12, color=SLATE)
    para(c, f"{juries} juries, {metrics['deliberation_turns']:,} lines of deliberation, {wall} minutes, ${cost:,.2f}.",
         60, 140, 840, size=18)
    footer(c, n); c.showPage()

    # 6 Results
    n += 1; bg(c); kicker(c, "What happened")
    head(c, f"{hung['n']} of {juries} juries hung. {hung['majority_verdict'].get('B', 0)} of those leaned manslaughter.", size=36)
    c.drawImage(ImageReader(str(chart_votes())), 60, 110, 480, 208)
    para(c, "Every juror's final vote", 60, 335, 400, size=13, color=SLATE)
    y = 320
    for big, small in [(str(hung["strong_majority"]), "hung juries were one or two votes short of a verdict"),
                       (f"{ji['reached_verdict_after_instruction']} of {ji['juries_given']}",
                        "juries reached a verdict after the judge told them to keep trying")]:
        c.setFillColor(HexColor(ACCENT)); c.setFont("Times-Roman", 40); c.drawString(600, y - 40, big)
        para(c, small, 600, y - 52, 300, size=14)
        y -= 130
    footer(c, n); c.showPage()

    # 7 Arguments
    n += 1; bg(c); kicker(c, "What moved jurors")
    head(c, "Share of jurors who moved toward the arguing side", size=30)
    c.drawImage(ImageReader(str(chart_args())), 60, 50, 680, 356)
    para(c, "<font color='%s'>Prosecution</font>  ·  <font color='%s'>Defense</font><br/><br/>"
            "The doorknob is the strongest argument in the trial. “He never looked” is the prosecution's best." % (ACCENT, FROST),
         760, 380, 160, size=13)
    footer(c, n); c.showPage()

    # 8 Playbook
    pb = playbook()
    n += 1; bg(c); kicker(c, "The playbook")
    head(c, pb["headline"], size=34)
    for i, s in enumerate(pb["sides"]):
        x = 60 + i * 440
        c.setFillColor(HexColor(ACCENT)); c.setFont("Helvetica-Bold", 16); c.drawString(x, 372, s["side"])
        y = para(c, s["aim"], x, 364, 400, size=13, color=SLATE)
        for p in s["points"][:5]:
            y = para(c, "• " + p, x, y - 9, 400, size=13)
    footer(c, n); c.showPage()

    # 9 Live
    q = facts["persuasive_moments"]["toward_guilty"]["top"][1]
    n += 1; bg(c); cover(c, darken(PUB / "gen/delib-room.jpg", 0.25), 0, 0, W, H); kicker(c, "Watch a jury think")
    head(c, "In the Studio, a jury deliberates live: about 2 minutes and 9 cents per jury.", size=34)
    quote = q["quote"].rstrip(" …")
    quote = quote[: quote.rfind(".") + 1]
    para(c, "“" + quote + "”", 60, 330, 760, size=17, font="Times-Italic")
    para(c, f"A simulated juror, round {q['round']}. The juror listening moved from not guilty to manslaughter.", 60, 110, 760,
         size=12, color=SLATE)
    footer(c, n); c.showPage()

    # 10 Limits
    n += 1; bg(c); kicker(c, "What to take with a grain of salt")
    head(c, "Read the majorities, not the hang rate.", size=36)
    y = H - 170
    for t in [f"Our juries hung {round(v['hang_rate']['share'] * 100)}% of the time. Real juries hang about 6%. AI jurors hold out longer than people do.",
              "Simulated jurors and a fictional case: a rehearsal tool, not a prediction of a real verdict.",
              "Jury selection advice uses views and attitudes only, never race, sex, religion or other protected traits.",
              "Next: calibrate against real verdicts, and let lawyers test their own arguments live."]:
        y = para(c, "• " + t, 60, y - 14, 820, size=19)
    footer(c, n); c.showPage()

    # 11 Close
    n += 1; bg(c); cover(c, darken(PUB / "gen/case-farmhouse.jpg", 0.3), 0, 0, W, H)
    kicker(c, "Trial Run", y=H - 200)
    head(c, "Know your jury before you meet it.", y_top=H - 220, size=56)
    c.showPage()
    c.save()
    print(f"wrote {OUT} ({n} slides)")


if __name__ == "__main__":
    main()
