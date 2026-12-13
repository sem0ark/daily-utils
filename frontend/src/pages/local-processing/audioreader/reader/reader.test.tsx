// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useStoreSelector } from "../useStoreSelector";
import { HighlightOverlay } from "../highlight/HighlightOverlay";
import { mockManifest } from "./mockManifest";
import { FocusCurrent, PlayerControls, ZoomControls } from "../player/PlayerControls";
import { handleShortcut, type ShortcutActions } from "./shortcuts";
import { StubDocumentStore, StubRunner } from "./stubStore";
import { LocalServerContext } from "../../local-server/localServerContext";
import { Reader } from "./Reader";
import { AUDIOREADER_PATH } from "../paths";
import { localApi } from "../../local-server/api";
import type { ManifestPart } from "../contracts";
import { job } from "../library/fixtures";
import { clearPasswords } from "../api/sessionState";

const page = mockManifest.pages[0];
const voices = [{ id: "af", label: "Heart", lang: "en" }];

function setup() {
  const store = new StubDocumentStore();
  store.load("doc_01", mockManifest);
  const runner = new StubRunner(store);
  return { store, runner };
}

afterEach(() => {
  clearPasswords();
  cleanup();
});

describe("HighlightOverlay", () => {
  it("selects the word box for a valid (element, word) pair", () => {
    const { store, runner } = setup();
    render(<HighlightOverlay page={page} store={store} runner={runner} />);
    act(() => store.setPlayback({ activeElementId: "el_014", activeWordIndex: 2 }));
    const box = screen.getByTestId("active-box");
    expect(box.getAttribute("data-kind")).toBe("word");
    expect(box.getAttribute("x")).toBe("340");
    expect(box.getAttribute("width")).toBe("110");
    expect(box.getAttribute("aria-current")).toBe("true");
  });

  it("falls back to the element box when words are empty or index is out of range", () => {
    const { store, runner } = setup();
    render(<HighlightOverlay page={page} store={store} runner={runner} />);
    act(() => store.setPlayback({ activeElementId: "el_015", activeWordIndex: null }));
    expect(screen.getByTestId("active-box").getAttribute("data-kind")).toBe("element");
    act(() => store.setPlayback({ activeElementId: "el_014", activeWordIndex: 99 }));
    const box = screen.getByTestId("active-box");
    expect(box.getAttribute("data-kind")).toBe("element");
    expect(box.getAttribute("x")).toBe("100");
  });

  it("click and keyboard dispatch seekToElement; targets have accessible names", () => {
    const { store, runner } = setup();
    render(<HighlightOverlay page={page} store={store} runner={runner} />);
    const target = screen.getByRole("button", { name: /Consider the wave function/ });
    fireEvent.click(target);
    fireEvent.keyDown(target, { key: "Enter" });
    expect(runner.calls).toEqual(["seek:el_014", "seek:el_014"]);
  });

  it("renders read tint for read elements", () => {
    const { store, runner } = setup();
    const { container } = render(<HighlightOverlay page={page} store={store} runner={runner} />);
    act(() => store.setRead(new Set(["el_001"])));
    expect(container.querySelector("[data-read=el_001]")).not.toBeNull();
  });
});

describe("useStoreSelector", () => {
  it("does not re-render on unrelated store changes", () => {
    const { store } = setup();
    let renders = 0;
    function Probe() {
      renders++;
      const id = useStoreSelector(store, (s) => s.playback.activeElementId);
      return <span>{id ?? "none"}</span>;
    }
    render(<Probe />);
    const base = renders;
    act(() => store.setViewport({ zoom: 2 }));
    act(() => store.setPlayback({ speed: 1.5 }));
    expect(renders).toBe(base);
    act(() => store.setPlayback({ activeElementId: "el_001" }));
    expect(renders).toBe(base + 1);
    expect(screen.getByText("el_001")).toBeTruthy();
  });
});

describe("PlayerControls", () => {
  it("toggles play/pause and disables audio controls when TTS is down", () => {
    const { store, runner } = setup();
    const { rerender } = render(
      <>
        <PlayerControls store={store} runner={runner} voices={voices} ttsAvailable />
        <ZoomControls store={store} />
        <FocusCurrent store={store} />
      </>,
    );
    fireEvent.click(screen.getByRole("button", { name: "Play" }));
    expect(runner.calls[0]).toBe("play:");
    fireEvent.click(screen.getByRole("button", { name: "Pause" }));
    expect(runner.calls).toContain("pause");
    fireEvent.click(screen.getByRole("button", { name: "Play" }));
    expect(runner.calls).toContain("resume");

    rerender(
      <>
        <PlayerControls store={store} runner={runner} voices={[]} ttsAvailable={false} />
        <ZoomControls store={store} />
        <FocusCurrent store={store} />
      </>,
    );
    expect((screen.getByRole("button", { name: /Play|Pause/ }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: "Next element" }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getAllByRole("combobox")[1] as HTMLSelectElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: "Zoom in" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("next/prev seek, speed and zoom update", () => {
    const { store, runner } = setup();
    act(() => store.setPlayback({ activeElementId: "el_014" }));
    render(
      <>
        <PlayerControls store={store} runner={runner} voices={voices} ttsAvailable />
        <ZoomControls store={store} />
        <FocusCurrent store={store} />
      </>,
    );
    fireEvent.click(screen.getByRole("button", { name: "Next element" }));
    fireEvent.click(screen.getByRole("button", { name: "Previous element" }));
    expect(runner.calls).toContain("seek:el_015");
    expect(runner.calls).toContain("seek:el_014");
    fireEvent.change(screen.getAllByRole("combobox")[0], { target: { value: "1.5" } });
    expect(runner.calls).toContain("speed:1.5");
    fireEvent.click(screen.getByRole("button", { name: "Zoom in" }));
    expect(store.getSnapshot().viewport).toMatchObject({ zoom: 1.25, fit: "custom" });
    expect(screen.getByLabelText("Current page").textContent).toBe("1 / 1");
  });

  it("focuses the page containing the currently playing element", () => {
    const { store, runner } = setup();
    act(() => store.setPlayback({ status: "streaming", activeElementId: "el_014" }));
    render(
      <>
        <PlayerControls store={store} runner={runner} voices={voices} ttsAvailable />
        <FocusCurrent store={store} />
      </>,
    );

    const focus = screen.getByRole("button", { name: "Focus current" });
    expect((focus as HTMLButtonElement).disabled).toBe(false);
    fireEvent.click(focus);
    expect(store.getSnapshot().viewport.currentPage).toBe(1);
  });

  it("window shortcuts work, but not inside inputs/selects", () => {
    const { store, runner } = setup();
    render(<PlayerControls store={store} runner={runner} voices={voices} ttsAvailable />);
    fireEvent.keyDown(window, { key: " " });
    expect(runner.calls[0]).toBe("play:");
    fireEvent.keyDown(window, { key: "+" });
    expect(store.getSnapshot().viewport.zoom).toBe(1.25);
    const select = screen.getAllByRole("combobox")[0];
    fireEvent.keyDown(select, { key: "-", bubbles: true });
    fireEvent.keyDown(select, { key: " ", bubbles: true });
    expect(store.getSnapshot().viewport.zoom).toBe(1.25);
    expect(runner.calls).toHaveLength(1);
  });
});

describe("handleShortcut", () => {
  const actions = (): ShortcutActions & Record<string, ReturnType<typeof vi.fn>> => ({
    togglePlay: vi.fn(),
    prev: vi.fn(),
    next: vi.fn(),
    zoomIn: vi.fn(),
    zoomOut: vi.fn(),
    fitWidth: vi.fn(),
  });
  it("ignores text inputs and modifier combos", () => {
    const a = actions();
    const input = document.createElement("input");
    document.body.append(input);
    const ev = new KeyboardEvent("keydown", { key: "0", bubbles: true });
    input.dispatchEvent(ev);
    expect(
      handleShortcut(
        {
          key: "0",
          target: input,
          ctrlKey: false,
          metaKey: false,
          altKey: false,
          defaultPrevented: false,
          preventDefault() {},
        } as unknown as KeyboardEvent,
        a,
      ),
    ).toBe(false);
    expect(handleShortcut(new KeyboardEvent("keydown", { key: "0", metaKey: true }), a)).toBe(false);
    expect(a.fitWidth).not.toHaveBeenCalled();
    input.remove();
  });
});

describe("Reader page", () => {
  const part = (over: Partial<ManifestPart> = {}): ManifestPart => ({
    ...mockManifest,
    first_page: 0,
    end_page: 1,
    page_sizes: [[612, 792]],
    ...over,
  });
  const api = (over: Partial<Record<string, unknown>> = {}) =>
    ({ part: async () => part(), fileUrl: () => "/x.pdf", ...over }) as never;
  const jobs = (...list: ReturnType<typeof job>[]) => vi.spyOn(localApi, "listJobs").mockResolvedValue(list);
  const ready = () => job("completed", "doc_01", [0, 1], { document_id: "doc_01", page_count: 1 });
  let created: ReturnType<typeof setup>;
  const rt = async () => created;
  beforeEach(() => {
    created = setup();
  });
  afterEach(() => vi.restoreAllMocks());

  it("shows amber audio notice but renders the reading view when TTS is down", async () => {
    jobs(ready());
    render(
      <Reader
        documentId="doc_01"
        api={api()}
        createRuntimeFn={rt}
        loadPdfFn={async () => ({
          getPage: async () => {
            throw new Error("n/a");
          },
        })}
        mock={false}
      />,
    );
    expect(await screen.findByText(/Audio unavailable/)).toBeTruthy();
    expect(screen.getByTestId("overlay-0")).toBeTruthy();
  });

  it("offers the voices of the tts processor when it is available", async () => {
    jobs(ready());
    render(
      <LocalServerContext.Provider
        value={{
          isAvailable: true,
          processors: ["audioreader-tts"],
          details: { "audioreader-tts": { available: true, voices } },
        }}
      >
        <Reader
          documentId="doc_01"
          api={api()}
          createRuntimeFn={rt}
          loadPdfFn={async () => ({ getPage: async () => new Promise(() => {}) }) as never}
          mock={false}
        />
      </LocalServerContext.Provider>,
    );
    expect(await screen.findByRole("option", { name: /Heart/ })).toBeTruthy();
    expect(screen.queryByText(/Audio unavailable/)).toBeNull();
  });

  it("asks for the password of an encrypted pdf and retries after a wrong one", async () => {
    jobs(job("completed", "d", [0, 1], { document_id: "d", page_count: 1, encrypted: true }));
    const loadPdf = vi
      .fn()
      .mockRejectedValueOnce(Object.assign(new Error("No password given"), { name: "PasswordException" }))
      .mockResolvedValue({ getPage: async () => new Promise(() => {}) });
    render(
      <Reader
        documentId="d"
        api={api({ part: async () => part({ document_id: "d" }) })}
        createRuntimeFn={rt}
        loadPdfFn={loadPdf as never}
        mock={false}
      />,
    );
    const input = await screen.findByLabelText("This PDF is password protected");
    expect(loadPdf).not.toHaveBeenCalled();
    fireEvent.change(input, { target: { value: "bad" } });
    fireEvent.click(screen.getByRole("button", { name: "Open" }));
    expect(await screen.findByText("Wrong password. Try again.")).toBeTruthy();
    expect(loadPdf).toHaveBeenLastCalledWith(expect.any(String), "bad");
    fireEvent.change(screen.getByLabelText("This PDF is password protected"), { target: { value: "good" } });
    fireEvent.click(screen.getByRole("button", { name: "Open" }));
    await vi.waitFor(() => expect(loadPdf).toHaveBeenLastCalledWith(expect.any(String), "good"));
  });

  it("shows not-ready panel with library link while the first pages are converted", async () => {
    jobs(job("processing", "d", [0, 20], { document_id: "d" }));
    render(<Reader documentId="d" api={api()} createRuntimeFn={rt} mock={false} />);
    expect(await screen.findByText("Document is not ready yet")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Back to library" }).getAttribute("href")).toBe(AUDIOREADER_PATH);
  });

  it("opens with the converted pages, the rest laid out as pending, and says how far conversion is", async () => {
    jobs(
      job("completed", "d", [0, 1], { document_id: "d", page_count: 3 }),
      job("processing", "e", [1, 3], { document_id: "d", page_count: 3 }),
    );
    vi.spyOn(localApi, "createJob").mockRejectedValue(new Error("not needed"));
    render(
      <Reader
        documentId="d"
        api={api({
          part: async () =>
            part({
              document_id: "d",
              page_count: 3,
              page_sizes: [
                [612, 792],
                [612, 792],
                [612, 792],
              ],
            }),
        })}
        createRuntimeFn={rt}
        loadPdfFn={async () => ({ getPage: async () => new Promise(() => {}) }) as never}
        mock={false}
      />,
    );
    expect(await screen.findByText("1 / 3 pages converted")).toBeTruthy();
    expect(screen.getAllByText("Converting this part…")).toHaveLength(2);
    expect(screen.getByRole("button", { name: "Stop converting" })).toBeTruthy();
  });

  it("shows failure detail and disposes the runner on unmount", async () => {
    jobs(job("failed", "d", [0, 20], { document_id: "d", page_count: null }));
    const view = render(<Reader documentId="d" api={api()} createRuntimeFn={rt} mock={false} />);
    expect(await screen.findByText("worker exited with code 1")).toBeTruthy();
    view.unmount();
    expect(created.runner.calls).toContain("dispose");
  });

  it("says so when the document does not exist", async () => {
    jobs();
    render(<Reader documentId="nope" api={api()} createRuntimeFn={rt} mock={false} />);
    expect(await screen.findByText("Document not found.")).toBeTruthy();
  });
});
