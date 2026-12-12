import { memo, useCallback, useEffect, useRef, useState } from "react";
import type { Manifest } from "../contracts";
import { useStoreSelector } from "../useStoreSelector";
import { HighlightOverlay } from "../highlight/HighlightOverlay";
import type { ReaderRunner, ReaderStore } from "../reader/types";

/** The subset of pdfjs-dist used here (lets tests and the mock harness supply fakes). */
export interface PdfPageLike {
  getViewport(o: { scale: number }): { width: number; height: number };
  render(o: { canvasContext: CanvasRenderingContext2D; viewport: { width: number; height: number } }): {
    promise: Promise<unknown>;
    cancel(): void;
  };
}
export interface PdfDocLike {
  getPage(n: number): Promise<PdfPageLike>;
}

const CSS_PX_PER_PT = 96 / 72;
const GAP = 16;
const PAD = 16;
const AUTOSCROLL_PAUSE_MS = 3000;

const reducedMotion = () => typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;

interface Props {
  manifest: Manifest;
  pdf: PdfDocLike | null;
  store: ReaderStore;
  runner: ReaderRunner;
  /** A conversion job is running: pages without text say so instead of "not converted". */
  converting?: boolean;
}

export function PdfStage({ manifest, pdf, store, runner, converting = false }: Props) {
  const scroller = useRef<HTMLDivElement>(null);
  const positionedForDocument = useRef<string | null>(null);
  const [size, setSize] = useState({ w: 800, h: 600 });
  const zoom = useStoreSelector(store, (s) => s.viewport.zoom);
  const fit = useStoreSelector(store, (s) => s.viewport.fit);
  const currentPage = useStoreSelector(store, (s) => s.viewport.currentPage);

  useEffect(() => {
    const documentId = manifest.document_id;
    if (positionedForDocument.current === documentId) return;
    const el = scroller.current;
    const page = el?.querySelector<HTMLElement>(`[data-page=\"${Math.max(1, currentPage) - 1}\"]`);
    if (!el || !page) return;
    positionedForDocument.current = documentId;
    const top = Math.max(0, page.offsetTop - PAD);
    if (typeof el.scrollTo === "function") el.scrollTo({ top, behavior: "auto" });
    else el.scrollTop = top;
  }, [manifest.document_id, currentPage, manifest.pages.length]);

  useEffect(() => {
    const el = scroller.current;
    if (!el) return;
    const measure = () => setSize({ w: el.clientWidth || 800, h: el.clientHeight || 600 });
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  // Effective zoom for fit modes, derived from the widest/first page (CSS scale only, no overlay work).
  const first = manifest.pages[0];
  const widest = Math.max(1, ...manifest.pages.map((p) => p.width_pt)) * CSS_PX_PER_PT;
  const fitWidthZoom = (size.w - PAD * 2) / widest;
  const fitPageZoom = Math.min(fitWidthZoom, (size.h - PAD * 2) / ((first?.height_pt ?? 792) * CSS_PX_PER_PT));
  const effective = fit === "width" ? fitWidthZoom : fit === "page" ? fitPageZoom : zoom;
  const clamped = Math.min(3, Math.max(0.5, effective));

  useEffect(() => {
    if (fit !== "custom" && Math.abs(clamped - zoom) > 0.005)
      store.setViewport({ zoom: Math.round(clamped * 1000) / 1000 });
  }, [fit, clamped, zoom, store]);

  // Current page tracking.
  const onScroll = useCallback(() => {
    const el = scroller.current;
    if (!el) return;
    const mid = el.getBoundingClientRect().top + el.clientHeight / 2;
    let best = 1;
    el.querySelectorAll<HTMLElement>("[data-page]").forEach((node) => {
      if (node.getBoundingClientRect().top <= mid) best = Number(node.dataset.page) + 1;
    });
    if (store.getSnapshot().viewport.currentPage !== best) store.setViewport({ currentPage: best });
  }, [store]);

  useAutoScroll(store, scroller);

  return (
    <div
      ref={scroller}
      className="relative min-h-0 flex-1 overflow-auto bg-neutral-200"
      onScroll={onScroll}
      tabIndex={-1}
      data-testid="stage"
    >
      <div className="flex min-w-fit flex-col items-center" style={{ gap: GAP, padding: PAD }}>
        {manifest.pages.map((page) => (
          <PageView
            key={page.index}
            index={page.index}
            widthPx={page.width_pt * CSS_PX_PER_PT * clamped}
            heightPx={page.height_pt * CSS_PX_PER_PT * clamped}
            scale={clamped}
            pdf={pdf}
            scroller={scroller}
          >
            {page.pending ? (
              <p
                className="absolute inset-x-0 top-2 mx-auto w-fit rounded-md border-2 border-neutral-500 bg-neutral-50 px-2 py-0.5 text-sm"
                role="status"
              >
                {converting ? "Converting this part…" : "Not converted yet"}
              </p>
            ) : (
              <HighlightOverlay page={page} store={store} runner={runner} />
            )}
          </PageView>
        ))}
      </div>
    </div>
  );
}

/** Keeps the active box in view; pauses for 3 s after a manual scroll gesture. */
function useAutoScroll(store: ReaderStore, scroller: React.RefObject<HTMLDivElement | null>) {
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
    const unsub = store.subscribe(() => {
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
      unsub();
      el.removeEventListener("wheel", manual);
      el.removeEventListener("touchmove", manual);
      el.removeEventListener("pointerdown", manual);
      el.removeEventListener("keydown", keys);
    };
  }, [store, scroller]);
}

interface PageViewProps {
  index: number;
  widthPx: number;
  heightPx: number;
  scale: number;
  pdf: PdfDocLike | null;
  scroller: React.RefObject<HTMLDivElement | null>;
  children: React.ReactNode;
}

const PageView = memo(function PageView({ index, widthPx, heightPx, scale, pdf, scroller, children }: PageViewProps) {
  const host = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const [visible, setVisible] = useState(typeof IntersectionObserver === "undefined");
  const [settled, setSettled] = useState(scale);

  useEffect(() => {
    const el = host.current;
    if (!el || typeof IntersectionObserver === "undefined") return;
    const io = new IntersectionObserver((entries) => setVisible(entries.some((e) => e.isIntersecting)), {
      root: scroller.current,
      rootMargin: "100% 0px",
    });
    io.observe(el);
    return () => io.disconnect();
  }, [scroller]);

  // Debounce: re-render the bitmap only once zoom settles; CSS scaling covers the interim.
  useEffect(() => {
    const t = setTimeout(() => setSettled(scale), 200);
    return () => clearTimeout(t);
  }, [scale]);

  useEffect(() => {
    if (!pdf || !visible || !canvas.current) return;
    let cancelled = false;
    let task: { cancel(): void } | null = null;
    const c = canvas.current;
    void pdf
      .getPage(index + 1)
      .then((page) => {
        if (cancelled) return;
        const dpr = Math.min(window.devicePixelRatio || 1, 2);
        const viewport = page.getViewport({ scale: settled * CSS_PX_PER_PT * dpr });
        const ctx = c.getContext("2d");
        if (!ctx) return;
        c.width = Math.floor(viewport.width);
        c.height = Math.floor(viewport.height);
        const t = page.render({ canvasContext: ctx, viewport });
        task = t;
        t.promise.catch(() => undefined);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
      task?.cancel();
    };
  }, [pdf, visible, settled, index]);

  return (
    <div
      ref={host}
      data-page={index}
      className="relative shrink-0 border border-neutral-300 bg-white"
      style={{ width: widthPx, height: heightPx }}
      aria-label={`Page ${index + 1}`}
      role="group"
    >
      <canvas ref={canvas} className="absolute inset-0 size-full" aria-hidden />
      {children}
    </div>
  );
});
