import { useEffect } from "react";

export interface ShortcutActions {
  togglePlay(): void;
  prev(): void;
  next(): void;
  zoomIn(): void;
  zoomOut(): void;
  fitWidth(): void;
}

/** True when the event target handles the key itself (inputs, selects, buttons, links, editables). */
export function isInteractiveTarget(t: EventTarget | null): boolean {
  if (!(t instanceof Element)) return false;
  return !!t.closest(
    "input, select, textarea, button, a, [contenteditable=''], [contenteditable='true'], [role='button']",
  );
}

export function handleShortcut(e: KeyboardEvent, a: ShortcutActions): boolean {
  if (e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey) return false;
  const t = e.target;
  const editing =
    t instanceof Element && t.closest("input, select, textarea, [contenteditable=''], [contenteditable='true']");
  if (editing) return false;
  switch (e.key) {
    case " ":
      if (isInteractiveTarget(t)) return false; // native activation wins
      a.togglePlay();
      break;
    case "ArrowLeft":
      a.prev();
      break;
    case "ArrowRight":
      a.next();
      break;
    case "+":
    case "=":
      a.zoomIn();
      break;
    case "-":
      a.zoomOut();
      break;
    case "0":
      a.fitWidth();
      break;
    default:
      return false;
  }
  e.preventDefault();
  return true;
}

export function useReaderShortcuts(actions: ShortcutActions) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => handleShortcut(e, actions);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [actions]);
}
