/** One paragraph's audio, playable on its own (an HTMLAudioElement in the browser, a fake in tests). */
export interface Clip {
  readonly currentTime: number;
  onEnded: () => void;
  play(): Promise<void>;
  pause(): void;
  seek(seconds: number): void;
  dispose(): void;
}

export type ClipFactory = (audio: Blob) => Clip;

/** Blob URL + preloaded `<audio>`: the browser decodes in the background so the hand-off is near gapless. */
export class HtmlAudioClip implements Clip {
  onEnded: () => void = () => {};
  private readonly url: string;
  private readonly element: HTMLAudioElement;

  constructor(audio: Blob) {
    this.url = URL.createObjectURL(audio);
    this.element = new Audio(this.url);
    this.element.preload = "auto";
    this.element.addEventListener("ended", () => this.onEnded());
  }

  get currentTime(): number {
    return this.element.currentTime;
  }

  play(): Promise<void> {
    return this.element.play();
  }

  pause(): void {
    this.element.pause();
  }

  seek(seconds: number): void {
    this.element.currentTime = seconds;
  }

  dispose(): void {
    this.element.pause();
    this.element.removeAttribute("src");
    this.element.load();
    URL.revokeObjectURL(this.url);
  }
}

export const createHtmlAudioClip: ClipFactory = (audio) => new HtmlAudioClip(audio);
