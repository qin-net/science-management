/**
 * Browser speech reading for the PDF reader (specs/reading-speech.md).
 *
 * Everything here is framework-free and deterministic when a SpeechSynthesis stand-in is
 * supplied, so a plain node test can assert utterance construction and rate handling without a
 * browser. The React wiring lives in useSpeech.ts.
 */

export const SPEECH_RATES = [0.75, 1, 1.25, 1.5] as const;

export type SpeechRate = (typeof SPEECH_RATES)[number];
export type SpeechStatus = "idle" | "speaking" | "paused";

export type UtteranceFactory = (text: string) => SpeechSynthesisUtterance;

export type SpeechHandlers = {
  onEnd?: () => void;
  onError?: (error: string) => void;
};

/** The subset of SpeechSynthesis that playback needs; a fake implements the same shape. */
export type SpeechSynthesisLike = {
  speak: SpeechSynthesis["speak"];
  cancel: SpeechSynthesis["cancel"];
  pause: SpeechSynthesis["pause"];
  resume: SpeechSynthesis["resume"];
  getVoices: SpeechSynthesis["getVoices"];
};

const CONTROL = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f\u200b-\u200d\ufeff]/g;
const CJK = /[\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff\uac00-\ud7af]/;

/** The speakable form of a block: plain text, no zero-width/control characters, one line. */
export function plainSpeechText(value: string): string {
  return value.replace(CONTROL, "").replace(/\s+/g, " ").trim();
}

/** Only the four offered rates are accepted; anything else falls back to normal speed. */
export function normalizedSpeechRate(value: unknown): SpeechRate {
  return SPEECH_RATES.find((rate) => rate === value) ?? 1;
}

/** A hint for the browser's voice picker, not a promise about which voice exists. */
export function speechLang(text: string): string {
  return CJK.test(text) ? "zh-CN" : "en-US";
}

/** speechSynthesis exists but voices are device-provided and may load asynchronously. */
export function speechSupport(value: unknown): value is SpeechSynthesisLike {
  if (!value || typeof value !== "object") {
    return false;
  }
  const candidate = value as Partial<SpeechSynthesisLike>;
  return (
    typeof candidate.speak === "function"
    && typeof candidate.cancel === "function"
    && typeof candidate.pause === "function"
    && typeof candidate.resume === "function"
    && typeof candidate.getVoices === "function"
  );
}

function defaultUtterance(text: string): SpeechSynthesisUtterance {
  return new SpeechSynthesisUtterance(text);
}

/**
 * Plays one utterance at a time. Starting another block cancels the previous one before speaking,
 * so there is never a queue to drain.
 */
export class SpeechPlayer {
  private readonly synth: SpeechSynthesisLike;
  private readonly createUtterance: UtteranceFactory;
  private current: SpeechSynthesisUtterance | null = null;

  constructor(synth: SpeechSynthesisLike, createUtterance: UtteranceFactory = defaultUtterance) {
    this.synth = synth;
    this.createUtterance = createUtterance;
  }

  get active(): boolean {
    return this.current !== null;
  }

  speak(text: string, rate: unknown, handlers: SpeechHandlers = {}): boolean {
    const spoken = plainSpeechText(text);
    if (!spoken) {
      return false;
    }
    // One utterance at a time: the previous block (and any queued one) is cancelled first.
    this.cancel();
    const utterance = this.createUtterance(spoken);
    utterance.text = spoken;
    utterance.rate = normalizedSpeechRate(rate);
    utterance.lang = speechLang(spoken);
    utterance.onend = () => {
      if (this.current === utterance) {
        this.current = null;
        handlers.onEnd?.();
      }
    };
    utterance.onerror = (event) => {
      if (this.current === utterance) {
        this.current = null;
        handlers.onError?.(event.error);
      }
    };
    this.current = utterance;
    this.synth.speak(utterance);
    return true;
  }

  pause(): boolean {
    if (!this.current) {
      return false;
    }
    this.synth.pause();
    return true;
  }

  resume(): boolean {
    if (!this.current) {
      return false;
    }
    this.synth.resume();
    return true;
  }

  cancel(): void {
    if (this.current) {
      this.current = null;
      this.synth.cancel();
    }
  }
}
