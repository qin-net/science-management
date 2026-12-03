"use client";

import { normalizedSpeechRate, SPEECH_RATES } from "@/lib/speech";
import type { SpeechControl } from "@/lib/useSpeech";

/**
 * Reader speech controls. The per-block buttons live in the block list; this panel owns the
 * shared rate, pause/continue and stop controls, plus the fallback when the browser has no
 * speech synthesis.
 */
export function SpeechControls({ speech }: { speech: SpeechControl }) {
  if (!speech.checked) {
    return null;
  }
  if (!speech.supported) {
    return (
      <p className="muted small" data-testid="speech-unsupported" role="note">
        当前浏览器不支持语音朗读
      </p>
    );
  }

  const playing = speech.status !== "idle";
  return (
    <div className="speech-panel" data-testid="speech-panel">
      <div className="row speech-controls">
        <label>
          语速
          <select
            data-testid="speech-rate"
            value={speech.rate}
            onChange={(event) =>
              speech.setRate(normalizedSpeechRate(Number(event.target.value)))
            }
          >
            {SPEECH_RATES.map((rate) => (
              <option key={rate} value={rate}>
                {rate} 倍速
              </option>
            ))}
          </select>
        </label>
        <button
          type="button"
          data-testid="speech-toggle"
          disabled={!playing}
          onClick={speech.status === "paused" ? speech.resume : speech.pause}
        >
          {speech.status === "paused" ? "继续" : "暂停"}
        </button>
        <button type="button" data-testid="speech-stop" disabled={!playing} onClick={speech.stop}>
          停止
        </button>
        <span className="muted small" role="status" data-testid="speech-status">
          {speech.status === "speaking"
            ? "正在朗读"
            : speech.status === "paused"
              ? "已暂停"
              : "未在朗读"}
        </span>
      </div>
      <p className="muted small">
        语音由浏览器与本机语音包提供，可用音色因设备而异；只朗读当前文本块的原文，不发送到服务器。
      </p>
      {speech.voices === 0 && (
        <p className="muted small" data-testid="speech-no-voices">
          尚未检测到可用语音包；若没有声音，请在系统中安装语音后刷新。
        </p>
      )}
    </div>
  );
}
