"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import {
  SpeechPlayer,
  type SpeechRate,
  type SpeechStatus,
  speechSupport,
} from "@/lib/speech";

export type SpeechControl = {
  /** False until client-side feature detection has run; keeps SSR from promising a feature. */
  checked: boolean;
  supported: boolean;
  status: SpeechStatus;
  blockId: string | null;
  rate: SpeechRate;
  voices: number;
  setRate: (rate: SpeechRate) => void;
  speak: (blockId: string, text: string) => void;
  pause: () => void;
  resume: () => void;
  stop: () => void;
};

/**
 * React wrapper around SpeechPlayer. `resetKey` is expected to change for a new PDF version or
 * page; that cancels playback the same way unmounting does.
 */
export function useSpeech(resetKey: string): SpeechControl {
  const player = useRef<SpeechPlayer | null>(null);
  const [checked, setChecked] = useState(false);
  const [supported, setSupported] = useState(false);
  const [status, setStatus] = useState<SpeechStatus>("idle");
  const [blockId, setBlockId] = useState<string | null>(null);
  const [rate, setRate] = useState<SpeechRate>(1);
  const [voices, setVoices] = useState(0);

  useEffect(() => {
    const synth = typeof window === "undefined" ? undefined : window.speechSynthesis;
    setChecked(true);
    if (!speechSupport(synth)) {
      setSupported(false);
      return;
    }
    setSupported(true);
    const created = new SpeechPlayer(synth);
    player.current = created;
    const refreshVoices = () => setVoices(synth.getVoices().length);
    refreshVoices();
    synth.addEventListener("voiceschanged", refreshVoices);
    return () => {
      synth.removeEventListener("voiceschanged", refreshVoices);
      created.cancel();
      if (player.current === created) {
        player.current = null;
      }
    };
  }, []);

  useEffect(() => {
    player.current?.cancel();
    setStatus("idle");
    setBlockId(null);
  }, [resetKey]);

  const speak = useCallback(
    (id: string, text: string) => {
      const created = player.current;
      if (!created) {
        return;
      }
      const started = created.speak(text, rate, {
        onEnd: () => {
          setStatus("idle");
          setBlockId(null);
        },
        onError: () => {
          setStatus("idle");
          setBlockId(null);
        },
      });
      if (started) {
        setStatus("speaking");
        setBlockId(id);
      }
    },
    [rate],
  );

  const pause = useCallback(() => {
    if (player.current?.pause()) {
      setStatus("paused");
    }
  }, []);

  const resume = useCallback(() => {
    if (player.current?.resume()) {
      setStatus("speaking");
    }
  }, []);

  const stop = useCallback(() => {
    player.current?.cancel();
    setStatus("idle");
    setBlockId(null);
  }, []);

  return {
    checked,
    supported,
    status,
    blockId,
    rate,
    voices,
    setRate,
    speak,
    pause,
    resume,
    stop,
  };
}
