import { describe, expect, it } from "vitest";
import { renderToString } from "react-dom/server";
import { Route, Router, Switch } from "wouter";

// Mirrors the NAVIGATION_CONFIG entry (matchPath) and the page's nested sub-routes.
const MATCH_PATH = "/local-processing/audioreader/*?";

const renderAt = (path: string) => {
  return renderToString(
    <Router ssrPath={path}>
      <Route path={MATCH_PATH}>
        <Switch>
          <Route path="/local-processing/audioreader">library</Route>
          <Route path="/local-processing/audioreader/:documentId">{(params) => `reader:${params.documentId}`}</Route>
        </Switch>
      </Route>
      <Route path="/local-processing/ocr">other</Route>
    </Router>,
  );
};

describe("audioreader routing", () => {
  it("renders the library at the base path", () => expect(renderAt("/local-processing/audioreader")).toBe("library"));
  it("renders the reader for :documentId under the same entry", () =>
    expect(renderAt("/local-processing/audioreader/doc_1")).toBe("reader:doc_1"));
  it("does not match sibling utilities", () => expect(renderAt("/local-processing/ocr")).toBe("other"));
});
