import { lazy, Suspense } from "react";
import { Link, Route, Switch } from "wouter";
import { LocalServerProvider } from "../local-server/LocalServerProvider";
import { LocalProcessorNotice } from "../LocalProcessorNotice";
import { LibraryPage } from "./library/LibraryPage";
import { AUDIOREADER_PATH } from "./paths";

// pdf.js and the player are only needed once a document is opened.
const Reader = lazy(() => import("./reader/Reader").then((m) => ({ default: m.Reader })));

const Loader = () => (
  <div className="flex h-64 w-full items-center justify-center" role="status" aria-label="Loading">
    <div className="h-8 w-8 animate-spin rounded-full border-4 border-neutral-300 border-t-blue-500" />
  </div>
);

export const AudioreaderPage = () => (
  <LocalServerProvider>
    <div className="mx-auto max-w-6xl">
      <h1 className="mb-8 text-center text-3xl font-bold">Local Audioreader</h1>
      <Switch>
        <Route path={AUDIOREADER_PATH}>
          <LibraryPage />
        </Route>
        <Route path={`${AUDIOREADER_PATH}/:documentId`}>
          <div className="flex flex-col gap-4">
            <LocalProcessorNotice processor="audioreader" />
            <Link href={AUDIOREADER_PATH} className="w-fit text-sm font-bold text-blue-500 hover:underline">
              Back to library
            </Link>
            <Suspense fallback={<Loader />}>
              <Reader />
            </Suspense>
          </div>
        </Route>
      </Switch>
    </div>
  </LocalServerProvider>
);
