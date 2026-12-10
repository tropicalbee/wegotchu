import { useCallback, useEffect, useRef, useState } from "react";

const BEAT_MS = 420;
const HOLD_MS = 6000;
const FIRST_HOLD_MS = 2500;

function prefersReducedMotion() {
  return typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

/**
 * Opens on the finished run, then replays beats 0..last and holds the finished run again.
 * Stays finished under reduced motion; pauses off-screen and in hidden tabs.
 */
export function useRunPlayer(last: number, beatMs: (beat: number) => number = () => BEAT_MS) {
  const [beat, setBeat] = useState(last);
  const [first, setFirst] = useState(true);
  const [paused, setPaused] = useState(() => prefersReducedMotion());
  const [visible, setVisible] = useState(true);
  const stageRef = useRef<HTMLElement>(null);

  useEffect(() => {
    const node = stageRef.current;
    if (!node || typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver(([entry]) => setVisible(entry.isIntersecting), {
      threshold: 0.2,
    });
    observer.observe(node);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    const onVisibility = () => setVisible(document.visibilityState === "visible");
    document.addEventListener("visibilitychange", onVisibility);
    return () => document.removeEventListener("visibilitychange", onVisibility);
  }, []);

  useEffect(() => {
    if (paused || !visible) return;
    const delay = beat < last ? beatMs(beat) : first ? FIRST_HOLD_MS : HOLD_MS;
    const timer = window.setTimeout(() => {
      setFirst(false);
      setBeat((b) => (b >= last ? 0 : b + 1));
    }, delay);
    return () => window.clearTimeout(timer);
  }, [beat, beatMs, first, last, paused, visible]);

  const toggle = useCallback(() => {
    setPaused((p) => {
      if (!p) setBeat(last);
      return !p;
    });
  }, [last]);

  return { beat, paused, toggle, stageRef };
}
