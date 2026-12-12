import { AudioSessionRunner, createHtmlAudioClip, DocumentStore, HttpTtsClient } from "../core";
import { StubDocumentStore, StubRunner } from "./stubStore";
import type { ReaderRunner, ReaderStore } from "./types";
import type { PdfDocLike } from "../stage/PdfStage";

export interface Runtime {
  store: ReaderStore;
  runner: ReaderRunner;
}

/** Creates store + runner once per mount. `mock` uses the in-memory stub (no audio, `?mock=1` in dev). */
export async function createRuntime(mock: boolean): Promise<Runtime> {
  if (mock) {
    const store = new StubDocumentStore();
    return { store, runner: new StubRunner(store, 700) };
  }
  const store = new DocumentStore();
  const runner = new AudioSessionRunner({
    store,
    client: new HttpTtsClient(),
    createClip: createHtmlAudioClip,
  });
  return { store, runner };
}

/** pdfjs-dist is loaded lazily; the worker is bundled through Vite's ?url import. */
export async function loadPdf(url: string, password?: string): Promise<PdfDocLike> {
  const [pdfjs, worker] = await Promise.all([import("pdfjs-dist"), import("pdfjs-dist/build/pdf.worker.min.mjs?url")]);
  pdfjs.GlobalWorkerOptions.workerSrc = worker.default;
  return (await pdfjs.getDocument({ url, password }).promise) as unknown as PdfDocLike;
}
