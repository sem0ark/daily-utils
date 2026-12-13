import { useEffect } from "react";
import type { ReaderStore } from "../reader/types";

const AUTOSCROLL_PAUSE_MS = 3000;
const reducedMotion = () => typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;

export function useAutoScroll(store: ReaderStore, scroller: React.RefObject<HTMLDivElement | null>): void {
  useEffect(() => {
    const el = scroller.current;
    if (!el) return;
    let lastManual = -Infinity;
    const manual = () => {
      lastManual = Date.now();
    };
    const keys = (e: KeyboardEvent) => {
      if (["PageUp", "PageDown", "Home", "End", "ArrowUp", "ArrowDown"].includes(e.key)) manual();
    };
    el.addEventListener("wheel", manual, { passive: true });
    el.addEventListener("touchmove", manual, { passive: true });
    el.addEventListener("pointerdown", manual);
    el.addEventListener("keydown", keys);

    let lastId: string | null = null;
    const unsubscribe = store.subscribe(() => {
      const id = store.getSnapshot().playback.activeElementId;
      if (!id || id === lastId) return;
      lastId = id;
      if (Date.now() - lastManual < AUTOSCROLL_PAUSE_MS) return;
      const target = el.querySelector<SVGElement>(`[data-target="${CSS.escape(id)}"]`);
      if (!target) return;
      const r = target.getBoundingClientRect();
      const v = el.getBoundingClientRect();
      if (r.top >= v.top && r.bottom <= v.bottom) return;
      target.scrollIntoView({ block: "center", behavior: reducedMotion() ? "auto" : "smooth" });
    });
    return () => {
      unsubscribe();
      el.removeEventListener("wheel", manual);
      el.removeEventListener("touchmove", manual);
      el.removeEventListener("pointerdown", manual);
      el.removeEventListener("keydown", keys);
    };
  }, [store, scroller]);
}
