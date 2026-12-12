import { describe, expect, it } from "vitest";
import { renderToString } from "react-dom/server";
import { ServerNotice } from "./ServerNotice";

const all = { ingest: true, tts: true };

describe("ServerNotice", () => {
  it("shows a feature notice when tts is down", () => {
    expect(renderToString(<ServerNotice features={{ ...all, tts: false }} />)).toContain("speech synthesis");
  });
  it("shows an upload hint when ingest is down", () => {
    expect(renderToString(<ServerNotice features={{ ...all, ingest: false }} />)).toContain("new uploads will fail");
  });
  it("renders nothing when healthy", () => {
    expect(renderToString(<ServerNotice features={all} />)).toBe("");
  });
});
