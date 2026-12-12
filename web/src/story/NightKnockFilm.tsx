import { useEffect, useRef, useState } from "react";

/**
 * The Night Knock as a 21 s clip, rendered from the HyperFrames project in film/night-knock.
 * Plays once, muted, when it scrolls into view; reduced-motion readers get the still and a play button.
 * Until the clip is rendered (or if it fails to load) the farmhouse still stands in.
 */
const SRC = "/film/night-knock.mp4";
const POSTER = "/gen/case-farmhouse.jpg";

export function NightKnockFilm() {
  const ref = useRef<HTMLVideoElement>(null);
  const [failed, setFailed] = useState(false);
  const [ended, setEnded] = useState(false);

  useEffect(() => {
    const v = ref.current;
    if (!v || failed) return;
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const io = new IntersectionObserver(
      ([e]) => {
        if (e.isIntersecting && v.paused && !v.ended) v.play().catch(() => {});
        if (!e.isIntersecting && !v.paused) v.pause();
      },
      { threshold: 0.6 },
    );
    io.observe(v);
    return () => io.disconnect();
  }, [failed]);

  if (failed) {
    return (
      <figure className="film visual-wide">
        <img src={POSTER} alt="The Hendricks farmhouse at 2 a.m. in a blizzard, one window lit" />
      </figure>
    );
  }

  const replay = () => {
    const v = ref.current;
    if (!v) return;
    v.currentTime = 0;
    setEnded(false);
    v.play().catch(() => {});
  };

  return (
    <figure className="film visual-wide">
      <video
        ref={ref}
        src={SRC}
        poster={POSTER}
        muted
        playsInline
        preload="metadata"
        controls={window.matchMedia("(prefers-reduced-motion: reduce)").matches}
        onError={() => setFailed(true)}
        onEnded={() => setEnded(true)}
        aria-label="Animated map of the night: Mateo's car in the ditch at 1:52, his walk past a dark empty house to the Hendricks porch, Dale's 911 call at 2:11:04, the shot through the deadbolted door at 2:11:47, the deputies at 2:31."
      />
      {ended && (
        <button type="button" className="film-replay" onClick={replay}>
          Play again
        </button>
      )}
    </figure>
  );
}
