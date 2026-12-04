// Pure contract for the reader speech module (specs/reading-speech.md S1, S2, S3, S4, S6).
// Run with: node --test src/lib/speech.test.mjs
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  SPEECH_RATES,
  SpeechPlayer,
  normalizedSpeechRate,
  plainSpeechText,
  speechLang,
  speechSupport,
} from "./speech.ts";

class FakeUtterance {
  constructor(text) {
    this.text = text;
    this.rate = 1;
    this.lang = "";
    this.onend = null;
    this.onerror = null;
  }
}

function fakeSynth() {
  const calls = [];
  const synth = {
    paused: false,
    speaking: false,
    speak(utterance) {
      calls.push(["speak", utterance]);
      synth.speaking = true;
    },
    cancel() {
      calls.push(["cancel"]);
      synth.speaking = false;
      synth.paused = false;
    },
    pause() {
      calls.push(["pause"]);
      synth.paused = true;
    },
    resume() {
      calls.push(["resume"]);
      synth.paused = false;
    },
    getVoices() {
      return [{ name: "Test voice", lang: "en-US" }];
    },
  };
  return { synth, calls };
}

test("plainSpeechText keeps readable text and drops decorations", () => {
  assert.equal(plainSpeechText("  Marker\n\ttext 3  "), "Marker text 3");
  assert.equal(plainSpeechText("A\u0000B​C﻿ D"), "ABC D");
  assert.equal(plainSpeechText("\n\t "), "");
  assert.equal(plainSpeechText("中文段落，保留标点。"), "中文段落，保留标点。");
});

test("normalizedSpeechRate accepts only the offered rates", () => {
  assert.deepEqual(SPEECH_RATES, [0.75, 1, 1.25, 1.5]);
  for (const rate of SPEECH_RATES) {
    assert.equal(normalizedSpeechRate(rate), rate);
  }
  for (const invalid of [0, 2, 1.1, "1.5", Number.NaN, null, undefined]) {
    assert.equal(normalizedSpeechRate(invalid), 1);
  }
});

test("speechLang hints at CJK versus Latin text", () => {
  assert.equal(speechLang("Marker text 3"), "en-US");
  assert.equal(speechLang("中文段落"), "zh-CN");
});

test("speechSupport requires the speechSynthesis surface the player uses", () => {
  const { synth } = fakeSynth();
  assert.equal(speechSupport(synth), true);
  assert.equal(speechSupport({ ...synth, getVoices: undefined }), false);
  assert.equal(speechSupport({ ...synth, speak: undefined }), false);
  assert.equal(speechSupport(null), false);
  assert.equal(speechSupport({}), false);
});

test("SpeechPlayer builds one utterance at a time and applies the selected rate", () => {
  const { synth, calls } = fakeSynth();
  const player = new SpeechPlayer(synth, (text) => new FakeUtterance(text));
  let ended = 0;

  assert.equal(
    player.speak("  Marker\n\ttext 3  ", 1.5, { onEnd: () => { ended += 1; } }),
    true,
  );
  assert.deepEqual(calls.map(([name]) => name), ["speak"]);
  const first = calls[0][1];
  assert.equal(first.text, "Marker text 3");
  assert.equal(first.rate, 1.5);
  assert.equal(first.lang, "en-US");
  assert.equal(player.active, true);

  // Starting another block cancels the first, then speaks only the second.
  assert.equal(player.speak("Second block", 0.75, { onEnd: () => { ended += 1; } }), true);
  assert.deepEqual(calls.map(([name]) => name), ["speak", "cancel", "speak"]);
  const second = calls[2][1];
  assert.equal(second.text, "Second block");
  assert.equal(second.rate, 0.75);

  // A cancelled utterance that reports end late must not clear the new one.
  first.onend(new Event("end"));
  assert.equal(ended, 0);
  assert.equal(player.active, true);

  second.onend(new Event("end"));
  assert.equal(ended, 1);
  assert.equal(player.active, false);
});

test("SpeechPlayer pause, resume and cancel act on the active utterance", () => {
  const { synth, calls } = fakeSynth();
  const player = new SpeechPlayer(synth, (text) => new FakeUtterance(text));

  assert.equal(player.pause(), false);
  assert.equal(player.resume(), false);

  player.speak("One block", 1);
  assert.equal(player.pause(), true);
  assert.equal(player.resume(), true);
  assert.deepEqual(calls.map(([name]) => name), ["speak", "pause", "resume"]);

  player.cancel();
  assert.equal(player.active, false);
  assert.deepEqual(calls.map(([name]) => name), ["speak", "pause", "resume", "cancel"]);

  // Nothing is active after cancel: further controls are no-ops.
  assert.equal(player.pause(), false);
  assert.equal(player.resume(), false);
  player.cancel();
  assert.deepEqual(calls.map(([name]) => name), ["speak", "pause", "resume", "cancel"]);
});

test("SpeechPlayer refuses empty text and never calls speak", () => {
  const { synth, calls } = fakeSynth();
  const player = new SpeechPlayer(synth, (text) => new FakeUtterance(text));
  assert.equal(player.speak(" \n\t​ ", 1), false);
  assert.deepEqual(calls, []);
  assert.equal(player.active, false);
});

test("SpeechPlayer reports utterance errors and clears the active block", () => {
  const { synth, calls } = fakeSynth();
  const player = new SpeechPlayer(synth, (text) => new FakeUtterance(text));
  let error = "";
  player.speak("One block", 1, { onError: (value) => { error = value; } });
  calls[0][1].onerror({ error: "synthesis-failed" });
  assert.equal(error, "synthesis-failed");
  assert.equal(player.active, false);
});
