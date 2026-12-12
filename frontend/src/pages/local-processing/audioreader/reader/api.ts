import { localApi } from "../../local-server/api";
import { MANIFEST_FILE, SOURCE_FILE, type ManifestPart } from "../contracts";

export const readerApi = {
  /** The pages one completed ingest job converted. */
  part: async (jobId: string) =>
    JSON.parse(await (await localApi.getArtifact(jobId, MANIFEST_FILE)).text()) as ManifestPart,
  /** The PDF is stored once per document; any completed job of it serves the same file. */
  fileUrl: (jobId: string) => localApi.resultUrl(jobId, SOURCE_FILE),
};
export type ReaderApi = typeof readerApi;
