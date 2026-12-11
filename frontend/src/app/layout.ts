import { useEffect, useState } from "react";

export type Layout = "phone" | "tablet" | "desktop";

/** Phone under 768px, tablet up to 1279px, desktop from 1280px. */
export function layoutFor(widthPx: number): Layout {
  return widthPx < 768 ? "phone" : widthPx < 1280 ? "tablet" : "desktop";
}

function current(): Layout {
  if (typeof window.matchMedia !== "function") return layoutFor(window.innerWidth);
  if (window.matchMedia("(min-width: 1280px)").matches) return "desktop";
  return window.matchMedia("(min-width: 768px)").matches ? "tablet" : "phone";
}

export function useLayout(): Layout {
  const [layout, setLayout] = useState<Layout>(current);
  useEffect(() => {
    if (typeof window.matchMedia !== "function") return;
    const queries = [window.matchMedia("(min-width: 768px)"), window.matchMedia("(min-width: 1280px)")];
    const changed = () => setLayout(current());
    queries.forEach((query) => query.addEventListener("change", changed));
    return () => queries.forEach((query) => query.removeEventListener("change", changed));
  }, []);
  return layout;
}
