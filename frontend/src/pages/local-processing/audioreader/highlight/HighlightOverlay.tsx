import { memo, useMemo } from "react";
import { useStoreSelector } from "../useStoreSelector";
import { COORD_MAX, type Page } from "../contracts";
import type { ReaderRunner, ReaderStore } from "../reader/types";

interface Props {
  page: Page;
  store: ReaderStore;
  runner: ReaderRunner;
}

const box = (b: number[]) => ({ x: b[0], y: b[1], width: b[2] - b[0], height: b[3] - b[1] });

const label = (text: string) => text.trim().split(/\s+/).slice(0, 6).join(" ");

/**
 * One SVG per page in manifest coordinates. Zoom is pure CSS scaling of the SVG, so nothing is
 * recomputed on zoom changes.
 */
export const HighlightOverlay = memo(function HighlightOverlay({ page, store, runner }: Props) {
  const ids = useMemo(() => new Set(page.elements.map((e) => e.id)), [page]);
  const activeId = useStoreSelector(store, (s) => {
    const id = s.playback.activeElementId;
    return id && ids.has(id) ? id : null;
  });
  const wordIndex = useStoreSelector(store, (s) => {
    const id = s.playback.activeElementId;
    return id && ids.has(id) ? s.playback.activeWordIndex : null;
  });
  const read = useStoreSelector(store, (s) => s.readElementIds);

  const active = activeId ? page.elements.find((e) => e.id === activeId) : undefined;
  const word = active && wordIndex !== null ? active.words[wordIndex] : undefined;

  return (
    <svg
      className="pointer-events-none absolute inset-0 size-full"
      viewBox={`0 0 ${COORD_MAX} ${COORD_MAX}`}
      preserveAspectRatio="none"
      data-testid={`overlay-${page.index}`}
    >
      <g data-layer="read">
        {page.elements
          .filter((e) => read.has(e.id) && e.id !== activeId)
          .map((e) => (
            <rect key={e.id} {...box(e.bbox)} className="fill-neutral-500/10" data-read={e.id} />
          ))}
      </g>
      {active && (
        <g data-layer="active">
          {word && <rect {...box(active.bbox)} className="fill-blue-500/5" />}
          <rect
            {...box((word ?? active).bbox)}
            className="fill-blue-500/20 stroke-blue-500"
            strokeWidth={2}
            vectorEffect="non-scaling-stroke"
            aria-current="true"
            data-testid="active-box"
            data-element-id={active.id}
            data-kind={word ? "word" : "element"}
          />
        </g>
      )}
      <g data-layer="targets">
        {page.elements.map((e) => (
          <rect
            key={e.id}
            {...box(e.bbox)}
            fill="transparent"
            className="cursor-pointer outline-none hover:fill-blue-500/10 focus-visible:stroke-blue-500"
            style={{ pointerEvents: "all" }}
            vectorEffect="non-scaling-stroke"
            strokeWidth={2}
            role="button"
            tabIndex={0}
            aria-label={`Read from: ${label(e.text || e.spoken_text)}`}
            data-target={e.id}
            data-element-id={e.id}
            onClick={() => runner.seekToElement(e.id)}
            onKeyDown={(ev) => {
              if (ev.key === "Enter" || ev.key === " ") {
                ev.preventDefault();
                ev.stopPropagation();
                runner.seekToElement(e.id);
              }
            }}
          />
        ))}
      </g>
    </svg>
  );
});
