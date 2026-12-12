import { useEffect, useState } from "react";
import type { AppData } from "../data";
import { Hero } from "./Hero";
import { Town } from "./Town";
import { CaseChapter } from "./CaseChapter";
import { Jury } from "./Jury";
import { Deliberation } from "./Deliberation";
import { Results } from "./Results";
import { Playbook } from "./Playbook";
import { YourTurn } from "./YourTurn";

const CHAPTERS = [
  { id: "idea", label: "The idea", tone: "snow" },
  { id: "town", label: "Storm Lake", tone: "snow" },
  { id: "case", label: "The case", tone: "night" },
  { id: "jury", label: "The jury", tone: "snow" },
  { id: "deliberation", label: "Deliberation", tone: "snow" },
  { id: "results", label: "Results", tone: "night" },
  { id: "playbook", label: "Playbook", tone: "night" },
  { id: "your-turn", label: "Your turn", tone: "night" },
] as const;

/** Story mode: the pitch. PageDown / PageUp (what presentation clickers send) and ← → jump chapter by chapter. */
export function Story({ data }: { data: AppData }) {
  const [active, setActive] = useState<string>(CHAPTERS[0].id);

  useEffect(() => {
    const io = new IntersectionObserver(
      (entries) => {
        for (const e of entries) if (e.isIntersecting) setActive(e.target.id);
      },
      { rootMargin: "-45% 0px -50% 0px" },
    );
    CHAPTERS.forEach((c) => {
      const el = document.getElementById(c.id);
      if (el) io.observe(el);
    });
    return () => io.disconnect();
  }, []);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (t.closest("input, textarea, select, [contenteditable]")) return;
      const forward = ["PageDown", "ArrowRight"].includes(e.key);
      const back = ["PageUp", "ArrowLeft"].includes(e.key);
      if (!forward && !back) return;
      e.preventDefault();
      const i = CHAPTERS.findIndex((c) => c.id === active);
      const next = CHAPTERS[Math.max(0, Math.min(CHAPTERS.length - 1, i + (forward ? 1 : -1)))];
      document.getElementById(next.id)?.scrollIntoView({ block: "start" });
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [active]);

  const tone = CHAPTERS.find((c) => c.id === active)?.tone;

  return (
    <>
      <nav className={`rail ${tone === "night" ? "on-night" : ""}`} aria-label="Chapters">
        {CHAPTERS.map((c) => (
          <a key={c.id} href={`#${c.id}`} aria-current={active === c.id} onClick={(e) => {
            e.preventDefault();
            document.getElementById(c.id)?.scrollIntoView({ block: "start" });
          }}>
            {c.label}
          </a>
        ))}
      </nav>
      <main>
        <Hero data={data} />
        <Town data={data} />
        <CaseChapter />
        <Jury data={data} />
        <Deliberation data={data} />
        <Results data={data} />
        <Playbook />
        <YourTurn />
      </main>
    </>
  );
}
