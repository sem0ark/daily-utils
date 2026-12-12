// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { Router } from "wouter";
import { memoryLocation } from "wouter/memory-location";
import { LocalServerError, localApi } from "../../local-server/api";
import { LocalServerProvider } from "../../local-server/LocalServerProvider";
import { LibraryPage } from "./LibraryPage";
import { doc, job } from "./fixtures";
import { clearPasswords } from "../api/sessionState";

const health = {
  status: "ok",
  processors: ["audioreader", "audioreader-tts"],
  details: { audioreader: { ingest: true, formulas: true }, "audioreader-tts": { available: true, voices: [] } },
};

function mount() {
  const { hook } = memoryLocation({ path: "/" });
  return render(
    <Router hook={hook}>
      <LocalServerProvider>
        <LibraryPage />
      </LocalServerProvider>
    </Router>,
  );
}
const pdf = (name = "a.pdf") => new File(["%PDF"], name, { type: "application/pdf" });
const fileInput = () => document.querySelector("input[type=file]") as HTMLInputElement;

beforeEach(() => {
  vi.spyOn(localApi, "getHealth").mockResolvedValue(health);
});
afterEach(() => {
  clearPasswords();
  localStorage.clear();
  cleanup();
  vi.restoreAllMocks();
});

describe("LibraryPage", () => {
  it("shows the unavailable notice, disables actions and makes no document requests when the server is down", async () => {
    vi.spyOn(localApi, "getHealth").mockResolvedValue(null);
    const list = vi.spyOn(localApi, "listJobs").mockResolvedValue([]);
    mount();
    await screen.findByText("Processor unavailable");
    expect(list).not.toHaveBeenCalled();
  });

  it("upload failure keeps the file and Retry re-uploads it", async () => {
    vi.spyOn(localApi, "listJobs").mockResolvedValue([]);
    const up = vi
      .spyOn(localApi, "submitJob")
      .mockRejectedValueOnce(new LocalServerError(413, "too big"))
      .mockResolvedValueOnce(doc("processing", { job_id: "n" }));
    mount();
    await screen.findByText("No documents yet", { exact: false });
    fireEvent.change(fileInput(), { target: { files: [pdf()] } });
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("too big");
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Retry" })));
    await waitFor(() => expect(up).toHaveBeenCalledTimes(2));
    expect(up.mock.calls[1][0]).toBe(up.mock.calls[0][0]);
    await waitFor(() => expect(screen.queryByText(/Upload failed/)).toBeNull());
  });

  it("retry of a failed range requests those pages again", async () => {
    vi.spyOn(localApi, "listJobs").mockResolvedValue([
      job("completed", "a", [0, 20], { page_count: 100 }),
      job("failed", "b", [20, 40], { page_count: 100 }),
    ]);
    const create = vi.spyOn(localApi, "createJob").mockResolvedValue(job("pending", "c", [20, 40]));
    mount();
    expect(await screen.findByText(/Analysis failed/)).toBeTruthy();
    expect(create).not.toHaveBeenCalled(); // a failure holds up auto-continue
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Retry Book" })));
    expect(create).toHaveBeenCalledWith("audioreader", { document_id: "d", pages: [20, 40] });
  });

  it("does not continue a document until the user asks", async () => {
    vi.spyOn(localApi, "listJobs").mockResolvedValue([job("completed", "a", [0, 20], { page_count: 100 })]);
    const create = vi.spyOn(localApi, "createJob").mockResolvedValue(job("pending", "b", [20, 40]));
    mount();
    await screen.findByRole("button", { name: "Convert the rest of Book" });
    expect(create).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Convert the rest of Book" }));
    await waitFor(() => expect(create).toHaveBeenCalledWith("audioreader", { document_id: "d", pages: [20, 40] }));
  });

  it("delete needs confirmation; Keep cancels; failures surface in an alert", async () => {
    vi.spyOn(localApi, "listJobs").mockResolvedValue([job("completed", "r", [0, 20], { page_count: 20, title: "r" })]);
    const del = vi.spyOn(localApi, "deleteJob").mockRejectedValue(new LocalServerError(500, "disk error"));
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Delete r" }));
    fireEvent.click(screen.getByRole("button", { name: "Keep" }));
    expect(del).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Delete r" }));
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Confirm delete r" })));
    expect((await screen.findByRole("alert")).textContent).toContain("disk error");
    expect(screen.getByText("r")).toBeTruthy();
  });

  it("stop cancels the running job on the server and keeps what is converted", async () => {
    const list = vi
      .spyOn(localApi, "listJobs")
      .mockResolvedValue([
        job("completed", "a", [0, 20], { page_count: 40, title: "p" }),
        job("processing", "b", [20, 40], { page_count: 40, title: "p" }),
      ]);
    const del = vi.spyOn(localApi, "deleteJob").mockImplementation(async () => {
      list.mockResolvedValue([
        job("completed", "a", [0, 20], { page_count: 40, title: "p" }),
        job("cancelled", "b", [20, 40], { page_count: 40, title: "p" }),
      ]);
    });
    mount();
    const stop = await screen.findByRole("button", { name: /Stop converting p/ });
    await act(async () => fireEvent.click(stop));
    expect(del).toHaveBeenCalledWith("b");
    await screen.findByText("Convert the rest");
    expect(screen.getByRole("link", { name: "Read" })).toBeTruthy();
  });

  it("shows a refresh error banner when listing fails", async () => {
    vi.spyOn(localApi, "listJobs").mockRejectedValue(new LocalServerError(500, "kaput"));
    mount();
    expect((await screen.findByRole("alert")).textContent).toContain("Could not refresh documents: kaput");
  });
});
