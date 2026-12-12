import { lazy, ReactElement, Suspense } from "react";
import {
  ChatBubbleLeftRightIcon,
  CommandLineIcon,
  DocumentTextIcon,
  HomeIcon,
  CodeBracketIcon,
  PresentationChartBarIcon,
  SpeakerWaveIcon,
  CpuChipIcon,
  MagnifyingGlassIcon,
  BookOpenIcon,
} from "@heroicons/react/24/outline";

import { Home } from "./Home";
import { EchoText } from "./text-processing/EchoText";
import { FormatMarkdown } from "./text-processing/FormatMarkdown";

const TextToPrompt = lazy(() =>
  import("./text-processing/TextToPrompt").then((m) => ({
    default: m.TextToPrompt,
  })),
);

const PDFToText = lazy(() =>
  import("./file-processing/PDFToText").then((m) => ({
    default: m.PDFToText,
  })),
);

const PdfTextReplacer = lazy(() =>
  import("./file-processing/PdfTextReplacer").then((m) => ({
    default: m.PdfTextReplacer,
  })),
);

const PPTXToText = lazy(() =>
  import("./file-processing/PPTXToText").then((m) => ({
    default: m.PPTXToText,
  })),
);

const TranscriptToText = lazy(() =>
  import("./file-processing/TranscriptToText").then((m) => ({
    default: m.TranscriptToText,
  })),
);

const LocalOCR = lazy(() =>
  import("./local-processing/LocalOCR").then((m) => ({
    default: m.LocalOCR,
  })),
);

const LocalPDFToImages = lazy(() =>
  import("./local-processing/LocalPDFToImages").then((m) => ({
    default: m.LocalPDFToImages,
  })),
);
const LocalEncodePDF = lazy(() =>
  import("./local-processing/LocalEncodePDF").then((m) => ({ default: m.LocalEncodePDF })),
);

const AudioreaderPage = lazy(() =>
  import("./local-processing/audioreader/AudioreaderPage").then((m) => ({ default: m.AudioreaderPage })),
);

const ChatSearch = lazy(() =>
  import("./chat-search/ChatSearch").then((m) => ({
    default: m.ChatSearch,
  })),
);

// Wrap lazy components in Suspense with a consistent loader
const lazyLoad = (Component: React.LazyExoticComponent<() => ReactElement>) => (
  <Suspense
    fallback={
      <div className="flex h-64 w-full items-center justify-center">
        <div className="h-8 w-8 animate-spin rounded-full border-4 border-neutral-300 border-t-blue-500" />
      </div>
    }
  >
    <Component />
  </Suspense>
);

interface NavItem {
  name: string;
  path: string;
  /** Route pattern when it differs from `path` (e.g. a wildcard for nested sub-routes). */
  matchPath?: string;
  description?: string;
  tags: string[]; // Added for invisible search
  icon: React.ElementType;
  element: React.ReactNode;
  showInHome: boolean;
  showInCommandMenu: boolean;
}

export const NAVIGATION_CONFIG: NavItem[] = [
  {
    name: "Home",
    description: "Application home.",
    tags: ["home"],
    path: "/",
    icon: HomeIcon,
    element: <Home />,
    showInHome: false,
    showInCommandMenu: false,
  },
  {
    name: "Echo Text",
    path: "/text-processing/echo",
    description: "Avoid Google Translate pagination clipping.",
    tags: ["translate", "bypass", "split", "repeat", "google"],
    icon: ChatBubbleLeftRightIcon,
    element: <EchoText />,
    showInHome: true,
    showInCommandMenu: true,
  },
  {
    name: "Text to Prompts",
    path: "/text-processing/prompts",
    description: "Template-based AI prompt generator.",
    tags: ["llm", "gpt", "template", "ai", "bulk", "clipboard"],
    icon: CommandLineIcon,
    element: lazyLoad(TextToPrompt),
    showInHome: true,
    showInCommandMenu: true,
  },
  {
    name: "Format Markdown",
    path: "/text-processing/markdown",
    description: "Standardize list styles and markers.",
    tags: ["clean", "lint", "prettier", "bullets", "formatting"],
    icon: CodeBracketIcon,
    element: <FormatMarkdown />,
    showInHome: true,
    showInCommandMenu: true,
  },
  {
    name: "PDF Extractor",
    path: "/pdf-to-markdown",
    description: "PDF to structured Markdown.",
    tags: ["file", "convert", "parse", "extraction", "document"],
    icon: DocumentTextIcon,
    element: lazyLoad(PDFToText),
    showInHome: true,
    showInCommandMenu: true,
  },
  {
    name: "Replace PDF Text",
    path: "/file-processing/replace-pdf-text",
    description: "Search, select, and replace PDF text locally.",
    tags: ["pdf", "replace", "edit", "search", "document"],
    icon: DocumentTextIcon,
    element: lazyLoad(PdfTextReplacer),
    showInHome: true,
    showInCommandMenu: true,
  },
  {
    name: "PPTX Extractor",
    path: "/PPTX-to-markdown",
    description: "PowerPoint to Markdown text.",
    tags: ["slides", "presentation", "slideshow", "parse", "convert"],
    icon: PresentationChartBarIcon,
    element: lazyLoad(PPTXToText),
    showInHome: true,
    showInCommandMenu: true,
  },
  {
    name: "Transcript to Text",
    path: "/transcript-to-text",
    description: "Convert JSON3 and SRT transcripts to formatted text.",
    tags: ["transcript", "json3", "srt", "audio", "segmentation", "parse"],
    icon: SpeakerWaveIcon,
    element: lazyLoad(TranscriptToText),
    showInHome: true,
    showInCommandMenu: true,
  },
  {
    name: "Local OCR",
    path: "/local-processing/ocr",
    description: "Extract text with a local vision model.",
    tags: ["local", "ocr", "image", "ai", "document"],
    icon: CpuChipIcon,
    element: lazyLoad(LocalOCR),
    showInHome: true,
    showInCommandMenu: true,
  },
  {
    name: "Local PDF to PNGs",
    path: "/local-processing/pdf-to-png",
    description: "Convert PDF pages to a compressed PNG ZIP archive.",
    tags: ["local", "pdf", "png", "zip", "images", "convert"],
    icon: DocumentTextIcon,
    element: lazyLoad(LocalPDFToImages),
    showInHome: true,
    showInCommandMenu: true,
  },
  {
    name: "Encode PDF",
    path: "/local-processing/encode-pdf",
    description: "Encrypt a PDF into a password-protected local archive.",
    tags: ["local", "pdf", "encrypt", "security"],
    icon: DocumentTextIcon,
    element: lazyLoad(LocalEncodePDF),
    showInHome: true,
    showInCommandMenu: true,
  },
  {
    name: "Local Audioreader",
    path: "/local-processing/audioreader",
    matchPath: "/local-processing/audioreader/*?",
    description: "Read PDFs aloud with a local speech model and word highlights.",
    tags: ["local", "audio", "pdf", "tts", "read aloud", "speech"],
    icon: BookOpenIcon,
    element: lazyLoad(AudioreaderPage),
    showInHome: true,
    showInCommandMenu: true,
  },
  {
    name: "Chat Search",
    path: "/chat-search",
    description: "Search exported AI chat conversations locally.",
    tags: ["chat", "search", "history", "json", "offline", "local"],
    icon: MagnifyingGlassIcon,
    element: lazyLoad(ChatSearch),
    showInHome: true,
    showInCommandMenu: true,
  },
];
