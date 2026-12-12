import { useEffect, useRef, useState } from "react";
import type { Source } from "./data";

/** Position on the leaning track: −100 (not guilty) at 0%, +100 (guilty) at 100%. */
export const pos = (leaning: number) => `${(leaning + 100) / 2}%`;

export function LeanTrack({ value, showEnds = false }: { value: number; showEnds?: boolean }) {
  return (
    <div className="lean">
      <div
        className="lean-track"
        role="meter"
        aria-valuemin={-100}
        aria-valuemax={100}
        aria-valuenow={value}
        aria-label={`Leaning ${value > 0 ? "guilty" : value < 0 ? "not guilty" : "undecided"}, ${Math.abs(value)} of 100`}
      >
        <span className={`lean-dot ${value > 0 ? "g" : value < 0 ? "ng" : "mid"}`} style={{ left: pos(value) }} />
      </div>
      {showEnds && (
        <div className="lean-ends">
          <span>Not guilty</span>
          <span>Guilty</span>
        </div>
      )}
    </div>
  );
}

/** The wordmark: "trial run" in Newsreader SemiBold, the i dotted with the kitchen light. */
export function Logo() {
  return (
    <span className="logo" aria-hidden="true">
      tr<span className="logo-i">ı</span>al run
    </span>
  );
}

/**
 * A slot for an image we have not made yet. `brief` says what goes there, `source` where it comes from
 * (a real photo, a fal.ai render, an ElevenLabs clip). Swap the whole element for the asset when it lands.
 */
export function Visual({
  brief,
  source,
  ratio = "16 / 9",
  className = "",
  compact = false,
}: {
  brief: string;
  source?: string;
  ratio?: string;
  className?: string;
  compact?: boolean;
}) {
  return (
    <figure className={`ph ${compact ? "compact" : ""} ${className}`} style={{ aspectRatio: ratio }} aria-hidden="true">
      {compact ? (
        <figcaption>{brief}</figcaption>
      ) : (
        <figcaption>
          <span>{brief}</span>
          {source && <small>{source}</small>}
        </figcaption>
      )}
    </figure>
  );
}

/** A scene image, cropped to the slot. Generated scenes live in public/gen, real photos in public/photos. */
export function Shot({ src, alt, ratio = "16 / 9", className = "" }: { src: string; alt: string; ratio?: string; className?: string }) {
  return <img className={`scene ${className}`} src={src} alt={alt} style={{ aspectRatio: ratio }} loading="lazy" />;
}

/** Marks anything that is hand-written sample data rather than engine output. Disappears once source is "engine". */
export function SampleTag({ source, children }: { source: Source; children?: React.ReactNode }) {
  if (source !== "sample") return null;
  return <span className="sample-tag">{children ?? "Sample run: placeholder until the engine writes real runs"}</span>;
}

export function Delta({ d }: { d: number }) {
  if (!d) return null;
  return <span className={`delta ${d > 0 ? "g" : "ng"}`}>{d > 0 ? `+${d}` : `−${Math.abs(d)}`}</span>;
}

/** The night's snow. The page's only ambient motion; off when reduced motion is requested. */
export function Snowfall() {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const canvas = ref.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    let w = 0;
    let h = 0;
    const resize = () => {
      const dpr = window.devicePixelRatio || 1;
      w = canvas.clientWidth;
      h = canvas.clientHeight;
      canvas.width = w * dpr;
      canvas.height = h * dpr;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    };
    resize();
    window.addEventListener("resize", resize);
    const flakes = Array.from({ length: 160 }, () => ({
      x: Math.random() * w,
      y: Math.random() * h,
      r: 0.6 + Math.random() * 2,
      vy: 0.4 + Math.random() * 1.1,
      vx: 1.2 + Math.random() * 1.8, // the wind out of the northwest
    }));
    let raf = 0;
    const draw = () => {
      ctx.clearRect(0, 0, w, h);
      ctx.fillStyle = "rgba(255, 255, 255, 0.7)";
      for (const f of flakes) {
        if (!reduce) {
          f.x += f.vx;
          f.y += f.vy;
          if (f.y > h) f.y = -4;
          if (f.x > w) f.x = -4;
        }
        ctx.beginPath();
        ctx.arc(f.x, f.y, f.r, 0, Math.PI * 2);
        ctx.fill();
      }
      if (!reduce) raf = requestAnimationFrame(draw);
    };
    draw();
    return () => {
      cancelAnimationFrame(raf);
      window.removeEventListener("resize", resize);
    };
  }, []);
  return <canvas ref={ref} className="snowfall" aria-hidden="true" style={{ width: "100%", height: "100%" }} />;
}

/**
 * True once the element has been at least `threshold` in view; stays true. Reduced-motion readers get true at once,
 * so anything keyed on it shows its finished state without animating.
 */
export function useSeen<T extends Element>(threshold = 0.35) {
  const ref = useRef<T>(null);
  const [seen, setSeen] = useState(
    () => typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches,
  );
  useEffect(() => {
    if (seen || !ref.current) return;
    const io = new IntersectionObserver(([e]) => e.isIntersecting && setSeen(true), { threshold });
    io.observe(ref.current);
    return () => io.disconnect();
  }, [seen, threshold]);
  return [ref, seen] as const;
}
