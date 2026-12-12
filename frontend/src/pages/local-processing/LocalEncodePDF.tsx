import { useState } from "react";
import { FileUpload } from "../../common/FileUpload";
import { LocalJobList } from "./local-server/LocalJobList";
import { LocalProcessorNotice } from "./LocalProcessorNotice";
import { LocalServerProvider } from "./local-server/LocalServerProvider";
import { useLocalServerDiscovery } from "./local-server/localServerContext";
import { useLocalJob } from "./local-server/useLocalJob";

export const LocalEncodePDF = () => (
  <LocalServerProvider>
    <LocalEncodePDFContent />
  </LocalServerProvider>
);

const LocalEncodePDFContent = () => {
  const { isAvailable, processors } = useLocalServerDiscovery();
  const enabled = isAvailable && processors.includes("encode-pdf");
  const [password, setPassword] = useState("");
  const { runJob, cancelJob, downloadJob, history } = useLocalJob("encode-pdf", "file");

  return (
    <div className="mx-auto max-w-4xl">
      <h1 className="mb-8 text-center text-3xl font-bold">Encode PDF</h1>
      <div className="flex flex-col gap-6">
        <p className="text-neutral-600">Encrypt a PDF into a password-protected .pdf.enc file.</p>
        <LocalProcessorNotice processor="encode-pdf" />
        {enabled && (
          <>
            <input
              type="password"
              required
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              placeholder="Encryption password"
              className="h-10 rounded-lg border-2 border-neutral-200 bg-neutral-100 p-2"
            />
            <FileUpload
              allowedFileTypes={["application/pdf", ".pdf"]}
              onFileUpload={(files) => {
                if (!password) return;
                for (const file of files) void runJob(file, password);
              }}
            />
          </>
        )}
        {enabled && history.length > 0 && (
          <LocalJobList
            jobs={history}
            onCancel={(job) => {
              if (window.confirm("Are you sure you want to cancel this job?")) void cancelJob(job.job_id);
            }}
            onDownload={(job) => void downloadJob(job)}
          />
        )}
      </div>
    </div>
  );
};
