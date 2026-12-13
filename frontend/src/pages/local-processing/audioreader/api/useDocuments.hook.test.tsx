// @vitest-environment jsdom
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi, type MockInstance } from "vitest";
import { doc, job } from "../library/fixtures";
import { LocalServerError, localApi } from "../../local-server/api";
import { POLL_INTERVAL_MS, hasActive, upsert, useDocuments } from "./useDocuments";
import { clearPasswords } from "./sessionState";

let list: MockInstance<() => Promise<ReturnType<typeof doc>[]>>;

beforeEach(() => {
  list = vi.spyOn(localApi, "listJobs") as unknown as typeof list;
});
afterEach(() => {
  clearPasswords();
  localStorage.clear();
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("useDocuments", () => {
  it("loads once and does not poll when nothing is active", async () => {
    vi.useFakeTimers();
    list.mockResolvedValue([doc("completed")]);
    const { result } = renderHook(() => useDocuments(true, { autoContinue: true }));
    await act(async () => {});
    expect(result.current.loading).toBe(false);
    expect(result.current.documents).toHaveLength(1);
    await act(async () => void vi.advanceTimersByTime(POLL_INTERVAL_MS * 3));
    expect(list).toHaveBeenCalledTimes(1);
  });

  it("polls while processing and stops once finished", async () => {
    vi.useFakeTimers();
    list.mockResolvedValueOnce([job("processing", "a", [0, 20], { page_count: 20 })]);
    list.mockResolvedValue([job("completed", "a", [0, 20], { page_count: 20 })]);
    const { result } = renderHook(() => useDocuments());
    await act(async () => {});
    await act(async () => void vi.advanceTimersByTime(POLL_INTERVAL_MS));
    expect(result.current.documents[0].status).toBe("ready");
    const calls = list.mock.calls.length;
    await act(async () => void vi.advanceTimersByTime(POLL_INTERVAL_MS * 3));
    expect(list).toHaveBeenCalledTimes(calls);
  });

  it("disabled issues no requests", async () => {
    renderHook(() => useDocuments(false));
    await act(async () => {});
    expect(list).not.toHaveBeenCalled();
  });

  it("surfaces list errors (wrapping non-LocalServerError) and clears them on success", async () => {
    list.mockRejectedValueOnce(new Error("boom"));
    const { result } = renderHook(() => useDocuments());
    await waitFor(() => expect(result.current.error).toBeInstanceOf(LocalServerError));
    expect(result.current.error?.status).toBe(0);
    expect(result.current.loading).toBe(false);
    list.mockResolvedValueOnce([]);
    await act(() => result.current.refresh());
    expect(result.current.error).toBeNull();
  });

  it("does not update state after unmount", async () => {
    let resolve!: (v: ReturnType<typeof doc>[]) => void;
    list.mockReturnValue(new Promise((r) => (resolve = r)));
    const err = vi.spyOn(console, "error").mockImplementation(() => {});
    const { unmount } = renderHook(() => useDocuments());
    unmount();
    await act(async () => resolve([doc("completed")]));
    expect(err).not.toHaveBeenCalled();
  });

  it("upload starts the first 20 pages and shows the document; failures propagate", async () => {
    list.mockResolvedValue([]);
    // A 20-page document: nothing to continue, so no background request races the assertions.
    const create = vi.spyOn(localApi, "createJob");
    const submit = vi
      .spyOn(localApi, "submitJob")
      .mockResolvedValueOnce(job("processing", "b", [0, 20], { page_count: 20 }));
    const { result } = renderHook(() => useDocuments());
    await waitFor(() => expect(result.current.loading).toBe(false));
    await act(() => result.current.upload(new File(["x"], "x.pdf"), "pw"));
    expect(submit.mock.calls[0][2]).toBe("pw");
    expect(submit.mock.calls[0][4]).toEqual({ pages: "0-20" });
    await waitFor(() => expect(result.current.documents.map((d) => d.id)).toEqual(["d"]));
    expect(create).not.toHaveBeenCalled();
    submit.mockRejectedValueOnce(new LocalServerError(413, "too big"));
    await expect(act(() => result.current.upload(new File(["x"], "y.pdf")))).rejects.toThrow("too big");
  });

  it("does not auto-continue an incomplete document", async () => {
    list.mockResolvedValue([job("processing", "a", [0, 20])]);
    const queued = job("pending", "b", [20, 40]);
    const create = vi.spyOn(localApi, "createJob").mockImplementation(async () => {
      list.mockResolvedValue([job("processing", "a", [0, 20]), queued]); // the server now has it
      return queued;
    });
    const { result } = renderHook(() => useDocuments());
    await waitFor(() => expect(result.current.documents[0].status).toBe("converting"));
    expect(create).not.toHaveBeenCalled();
  });

  it("does not queue pages just because the reader has a focus page", async () => {
    list.mockResolvedValue([job("completed", "a", [0, 20])]);
    const create = vi.spyOn(localApi, "createJob").mockResolvedValue(job("pending", "b", [60, 80]));
    renderHook(() => useDocuments(true, { focus: { documentId: "d", page: 65 } }));
    await act(async () => {});
    expect(create).not.toHaveBeenCalled();
  });

  it("does not replace queued jobs on a reader jump", async () => {
    list.mockResolvedValue([job("processing", "a", [0, 20]), job("pending", "b", [20, 40])]);
    const del = vi.spyOn(localApi, "deleteJob").mockResolvedValue(undefined);
    const create = vi.spyOn(localApi, "createJob").mockResolvedValue(job("pending", "c", [60, 80]));
    renderHook(() => useDocuments(true, { focus: { documentId: "d", page: 65 } }));
    await act(async () => {});
    expect(create).not.toHaveBeenCalled();
    expect(del).not.toHaveBeenCalled();
  });

  it("does not continue a stopped, failed, encrypted-without-password or finished document", async () => {
    const create = vi.spyOn(localApi, "createJob").mockResolvedValue(job("pending", "z", [20, 40]));
    const cases: [ReturnType<typeof job>[], boolean][] = [
      [[job("completed", "a", [0, 20])], true], // stopped by the user
      [[job("completed", "a", [0, 20]), job("failed", "b", [20, 40])], false],
      [[job("completed", "a", [0, 20], { encrypted: true })], false],
      [[job("completed", "a", [0, 100])], false],
    ];
    for (const [jobs, paused] of cases) {
      list.mockResolvedValue(jobs);
      localStorage.clear();
      if (paused) localStorage.setItem("audioreader.paused", '["d"]');
      const { unmount } = renderHook(() => useDocuments());
      await act(async () => {});
      unmount();
    }
    expect(create).not.toHaveBeenCalled();
  });

  it("does not continue an incomplete document after a reload", async () => {
    const first = job("completed", "a", [0, 20], { page_count: 60 });
    const second = job("pending", "b", [20, 40], { page_count: 60 });
    const third = job("pending", "c", [40, 60], { page_count: 60 });
    list.mockResolvedValue([first]);
    const create = vi.spyOn(localApi, "createJob").mockImplementation(async (_processor, params) => {
      const pages = (params as { pages: [number, number] }).pages;
      if (pages[0] === 20) {
        list.mockResolvedValue([first, { ...second, status: "completed" }]);
        return second;
      }
      list.mockResolvedValue([first, { ...second, status: "completed" }, { ...third, status: "completed" }]);
      return third;
    });
    const { result } = renderHook(() => useDocuments());
    await waitFor(() => expect(result.current.documents).toHaveLength(1));
    expect(create).not.toHaveBeenCalled();

    act(() => result.current.resume("d"));
    await waitFor(() => expect(create).toHaveBeenCalledTimes(2));
  });

  it("does not continue after reload even when the reader focus is later in the book", async () => {
    list.mockResolvedValue([job("completed", "a", [0, 20], { page_count: 60 })]);
    const create = vi.spyOn(localApi, "createJob").mockResolvedValue(job("pending", "b", [20, 40]));
    renderHook(() => useDocuments(true, { focus: { documentId: "d", page: 45 } }));
    await act(async () => {});
    expect(create).not.toHaveBeenCalled();
  });

  it("resumes only one chunk after an explicit stop", async () => {
    const first = job("completed", "a", [0, 20], { page_count: 60 });
    const second = job("pending", "b", [20, 40], { page_count: 60 });
    const third = job("pending", "c", [40, 60], { page_count: 60 });
    list.mockResolvedValue([first]);
    localStorage.setItem("audioreader.paused", '["d"]');
    const create = vi.spyOn(localApi, "createJob").mockImplementation(async (_processor, params) => {
      const pages = (params as { pages: [number, number] }).pages;
      if (pages[0] === 20) {
        list.mockResolvedValue([first, { ...second, status: "completed" }]);
        return second;
      }
      list.mockResolvedValue([first, { ...second, status: "completed" }, { ...third, status: "completed" }]);
      return third;
    });
    const { result } = renderHook(() => useDocuments(true, { focus: { documentId: "d", page: 0 } }));
    await waitFor(() => expect(result.current.documents).toHaveLength(1));

    act(() => result.current.resume("d"));
    await waitFor(() => expect(create).toHaveBeenCalledTimes(1));
    expect(create.mock.calls[0][1]).toMatchObject({ pages: [20, 40] });
  });

  it("stops manual continuation when the next range fails", async () => {
    list.mockResolvedValue([job("completed", "a", [0, 20], { page_count: 60 })]);
    const create = vi.spyOn(localApi, "createJob").mockRejectedValue(new LocalServerError(503, "busy"));
    const { result } = renderHook(() => useDocuments());
    await waitFor(() => expect(result.current.documents).toHaveLength(1));

    act(() => result.current.resume("d"));
    await waitFor(() => expect(create).toHaveBeenCalledTimes(1));
    await act(async () => {});
    expect(create).toHaveBeenCalledTimes(1);
  });

  it("queues the next range when manual continuation is requested during an active conversion", async () => {
    list.mockResolvedValue([job("processing", "a", [0, 20], { page_count: 60 })]);
    const create = vi.spyOn(localApi, "createJob").mockResolvedValue(job("pending", "b", [20, 40]));
    const { result } = renderHook(() => useDocuments());
    await waitFor(() => expect(result.current.documents).toHaveLength(1));

    act(() => result.current.resume("d"));
    await waitFor(() => expect(create).toHaveBeenCalledWith("audioreader", { document_id: "d", pages: [20, 40] }));
  });

  it("does not continue an encrypted document without an explicit action", async () => {
    list.mockResolvedValue([job("completed", "a", [0, 20], { encrypted: true })]);
    const create = vi.spyOn(localApi, "createJob").mockResolvedValue(job("pending", "b", [20, 40]));
    renderHook(() => useDocuments(true, { focus: { documentId: "d", page: 0 }, password: "pw" }));
    await act(async () => {});
    expect(create).not.toHaveBeenCalled();
  });

  it("stop pauses the document and cancels what is active", async () => {
    list.mockResolvedValue([job("completed", "a", [0, 20]), job("processing", "b", [20, 40])]);
    const del = vi.spyOn(localApi, "deleteJob").mockResolvedValue(undefined);
    vi.spyOn(localApi, "createJob").mockResolvedValue(job("pending", "c", [40, 60]));
    const { result } = renderHook(() => useDocuments());
    await waitFor(() => expect(result.current.documents).toHaveLength(1));
    await act(() => result.current.stop("d"));
    expect(del.mock.calls.map((c) => c[0])).toContain("b");
    expect(JSON.parse(localStorage.getItem("audioreader.paused") ?? "[]")).toEqual(["d"]);
  });

  it("remove deletes every job of the document, cancelling before removing; failures propagate", async () => {
    const both = [
      job("completed", "a", [0, 20], { page_count: 40 }),
      job("processing", "b", [20, 40], { page_count: 40 }),
    ];
    list.mockResolvedValueOnce(both); // initial load
    list.mockResolvedValueOnce(both); // pass 1
    list.mockResolvedValueOnce([job("cancelled", "b", [20, 40])]); // pass 2
    list.mockResolvedValue([]);
    const del = vi.spyOn(localApi, "deleteJob").mockResolvedValue(undefined);
    const { result } = renderHook(() => useDocuments());
    await waitFor(() => expect(result.current.documents).toHaveLength(1));
    await act(() => result.current.remove("d"));
    expect(del.mock.calls.map((c) => c[0])).toEqual(["a", "b", "b"]);
    del.mockRejectedValueOnce(new LocalServerError(500, "nope"));
    list.mockResolvedValue([job("completed", "a", [0, 20])]);
    await expect(act(() => result.current.remove("d"))).rejects.toThrow("nope");
  });
});

describe("polling predicate", () => {
  it("polls only while a job is pending or processing", () => {
    expect(hasActive([])).toBe(false);
    expect(hasActive([doc("completed"), doc("failed"), doc("cancelled")])).toBe(false);
    expect(hasActive([doc("completed"), doc("pending")])).toBe(true);
    expect(hasActive([doc("completed"), doc("processing")])).toBe(true);
  });
});

describe("upsert", () => {
  it("prepends new and replaces existing", () => {
    const a = doc("processing", { job_id: "a" });
    const b = doc("completed", { job_id: "b" });
    expect(upsert([a], b).map((d) => d.job_id)).toEqual(["b", "a"]);
    const a2 = { ...a, status: "completed" as const };
    expect(upsert([a, b], a2)).toEqual([a2, b]);
  });
});
