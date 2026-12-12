import { describe, expect, it } from "vitest";
import { createElement } from "react";
import { renderToString as render } from "react-dom/server";
import { Router } from "wouter";
import { DocumentRow } from "./DocumentRow";
import { DocumentList } from "./DocumentList";
import { doc, group, job } from "./fixtures";

const renderToString = (el: React.ReactElement) => render(<Router ssrPath="/">{el}</Router>);

const noop = () => {};
const handlers = { onStop: noop, onResume: noop, onDelete: noop, onRetry: noop };
const row = (g: ReturnType<typeof group>, extra = {}) =>
  renderToString(createElement(DocumentRow, { group: g, ...handlers, ...extra }));

describe("DocumentRow states", () => {
  it("converting: converted pages, stage of the running job, a bar over the whole document, stop", () => {
    const html = row(group(job("completed", "a", [0, 20]), job("processing", "b", [20, 40])));
    expect(html).toContain("Ready to read: ");
    expect(html).toContain("20");
    expect(html).toContain("100");
    expect(html).toContain("Recognizing text 42%");
    expect(html).toContain('aria-valuenow="20"');
    expect(html).toContain("Stop");
    expect(html).toContain(">Read<");
  });

  it("converting the first pages: nothing to read yet", () => {
    const html = row(group(doc("processing")));
    expect(html).toContain("Preparing: ");
    expect(html).not.toContain(">Read<");
  });

  it("partial: read what is converted; a stopped document offers to convert the rest", () => {
    const g = group(job("completed", "a", [0, 20]));
    expect(row(g)).toContain(">Read<");
    expect(row(g)).not.toContain("Convert the rest");
    const stopped = row(g, { paused: true });
    expect(stopped).toContain("Convert the rest");
    expect(stopped).toContain("Stopped.");
  });

  it("ready: Read link to the reader route", () => {
    const html = row(group(doc("completed", { job_id: "abc" })));
    expect(html).toContain('href="/local-processing/audioreader/doc_completed"');
    expect(html).toContain("12 pages");
  });

  it("failed: red in-place panel with error and retry", () => {
    const html = row(group(doc("failed", { error: "bad pdf" })));
    expect(html).toContain("border-red-500");
    expect(html).toContain("bad pdf");
    expect(html).toContain("Retry");
  });

  it("a failed later range keeps the document readable and offers retry", () => {
    const html = row(group(job("completed", "a", [0, 20]), job("failed", "b", [20, 40], {})));
    expect(html).toContain(">Read<");
    expect(html).toContain("Retry");
  });

  it("cancelled: explains and offers delete only", () => {
    const html = row(group(doc("cancelled")));
    expect(html).toContain("Processing stopped");
    expect(html).not.toContain("Retry");
  });

  it("delete requires confirmation", () => {
    const g = group(doc("completed"));
    expect(row(g)).not.toContain("Delete permanently");
    expect(row(g, { confirmingDelete: true })).toContain("Delete permanently");
  });

  it("disables server actions when the service is down", () => {
    expect(row(group(doc("processing")), { disabled: true })).toContain("disabled");
  });
});

describe("DocumentList", () => {
  it("renders empty and loading states", () => {
    expect(renderToString(createElement(DocumentList, { documents: [], loading: false, ...handlers }))).toContain(
      "No documents yet",
    );
    expect(renderToString(createElement(DocumentList, { documents: [], loading: true, ...handlers }))).toContain(
      "Loading documents",
    );
  });
  it("is a bounded scroll container with one row per document", () => {
    const docs = (["processing", "completed", "failed", "cancelled"] as const).map((s) => group(doc(s)));
    const html = renderToString(createElement(DocumentList, { documents: docs, loading: false, ...handlers }));
    expect(html).toContain("overflow-y-auto");
    expect(html.match(/data-status=/g)).toHaveLength(4);
  });
});
