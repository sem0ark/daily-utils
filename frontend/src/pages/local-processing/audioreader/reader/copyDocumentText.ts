import type { Manifest } from "../contracts";

/** Return the original extracted values, before speech normalization. */
export function documentText(manifest: Manifest): string {
  return manifest.pages
    .filter((page) => !page.pending)
    .flatMap((page) => page.elements.map((element) => element.text.trim()).filter(Boolean))
    .join("\n\n");
}
