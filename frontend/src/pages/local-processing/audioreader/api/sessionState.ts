/** Passwords of encrypted PDFs: kept in browser memory for this tab only, never persisted. */
const passwords = new Map<string, string>();

export const rememberPassword = (documentId: string, password: string) => void passwords.set(documentId, password);
export const passwordFor = (documentId: string) => passwords.get(documentId);
export const forgetPassword = (documentId: string) => void passwords.delete(documentId);

/** Forgets every remembered password (tests share module state when files are not isolated). */
export const clearPasswords = () => passwords.clear();

const PAUSED_KEY = "audioreader.paused";

function readPaused(): Set<string> {
  try {
    const parsed: unknown = JSON.parse(localStorage.getItem(PAUSED_KEY) ?? "[]");
    return new Set(Array.isArray(parsed) ? parsed.filter((v): v is string => typeof v === "string") : []);
  } catch {
    return new Set();
  }
}

/** Documents the user stopped: auto-continue leaves them alone until resumed. Survives reloads. */
export const isPaused = (documentId: string) => readPaused().has(documentId);

export function setPaused(documentId: string, paused: boolean): void {
  const ids = readPaused();
  if (paused) ids.add(documentId);
  else ids.delete(documentId);
  try {
    localStorage.setItem(PAUSED_KEY, JSON.stringify([...ids]));
  } catch {
    // Storage may be unavailable (private mode): the pause then lasts only until a reload.
  }
}
