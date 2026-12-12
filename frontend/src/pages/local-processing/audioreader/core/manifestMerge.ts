import type { Manifest, ManifestPart, Page } from "../contracts";

/**
 * Combines what the ingest jobs of one document converted into a manifest of the whole document.
 * Pages no job has converted are `pending` placeholders (sized from `page_sizes`), so layout is
 * stable while conversion goes on. Later parts win when ranges overlap.
 */
export function mergeParts(parts: readonly ManifestPart[]): Manifest | null {
  const base = parts[0];
  if (!base) return null;
  const pages: Page[] = base.page_sizes.map(([width_pt, height_pt], index) => ({
    index,
    width_pt,
    height_pt,
    elements: [],
    pending: true,
  }));
  for (const part of parts) for (const page of part.pages) if (pages[page.index]) pages[page.index] = page;
  return {
    schema_version: 1,
    document_id: base.document_id,
    title: base.title,
    page_count: base.page_count,
    pages,
  };
}
