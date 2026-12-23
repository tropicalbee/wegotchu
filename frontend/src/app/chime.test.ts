import { afterEach, describe, expect, it, vi } from "vitest";

afterEach(() => { vi.unstubAllGlobals(); vi.resetModules(); });

function audio() {
  const tones: { frequency: number; start: number; stop: number; peak: number }[] = [];
  let contexts = 0;
  class Context {
    currentTime = 0;
    destination = {};
    constructor() { contexts++; }
    resume = async () => undefined;
    createOscillator() {
      const tone = { frequency: 0, start: 0, stop: 0, peak: 0 };
      tones.push(tone);
      return {
        type: "", frequency: { set value(hz: number) { tone.frequency = hz; } },
        connect: (gain: { tone: typeof tone }) => { gain.tone = tone; return gain; },
        start: (at: number) => { tone.start = at; }, stop: (at: number) => { tone.stop = at; },
      };
    }
    createGain() {
      const ramps: number[] = [];
      const node = {
        set tone(value: { peak: number }) { value.peak = Math.max(...ramps); },
        gain: { setValueAtTime: () => undefined, linearRampToValueAtTime: (to: number) => ramps.push(to), exponentialRampToValueAtTime: () => undefined },
        connect: () => undefined,
      };
      return node;
    }
  }
  vi.stubGlobal("AudioContext", Context);
  return { tones, contexts: () => contexts };
}
const touched = (hasBeenActive: boolean | undefined) => vi.stubGlobal("navigator", hasBeenActive === undefined ? {} : { userActivation: { hasBeenActive } });
const load = async () => (await import("./chime")).chime;

describe("chime", () => {
  it("plays two soft notes, under 700ms, on one shared context", async () => {
    const { tones, contexts } = audio();
    touched(true);
    const chime = await load();
    chime();
    expect(tones.map((tone) => tone.frequency)).toEqual([659, 880]);
    expect(tones[1].start - tones[0].start).toBeCloseTo(0.18);
    expect(Math.max(...tones.map((tone) => tone.stop))).toBeLessThan(0.7);
    expect(tones.map((tone) => tone.peak)).toEqual([0.06, 0.06]);
    chime();
    expect(contexts()).toBe(1);
  });

  it("is silent before the first tap", async () => {
    const { contexts } = audio();
    touched(false);
    (await load())();
    expect(contexts()).toBe(0);
  });

  it("does not throw when audio is blocked or missing", async () => {
    touched(undefined);
    vi.stubGlobal("AudioContext", class { constructor() { throw new Error("blocked"); } });
    expect((await load())).not.toThrow();
    vi.resetModules();
    vi.stubGlobal("AudioContext", undefined);
    expect((await load())).not.toThrow();
  });
});
