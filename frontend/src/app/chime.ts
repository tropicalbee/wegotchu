let context: AudioContext | undefined;

/** Two soft notes. Silent, never an error, when the browser will not play sound. */
export function chime(): void {
  // Browsers block sound until the person has tapped the page once.
  if (navigator.userActivation?.hasBeenActive === false) return;
  try {
    const audio = (context ??= new AudioContext());
    void audio.resume().catch(() => undefined);
    [659, 880].forEach((hertz, index) => {
      const start = audio.currentTime + index * 0.18;
      const tone = audio.createOscillator();
      const gain = audio.createGain();
      tone.type = "sine";
      tone.frequency.value = hertz;
      gain.gain.setValueAtTime(0, start);
      gain.gain.linearRampToValueAtTime(0.06, start + 0.01);
      gain.gain.exponentialRampToValueAtTime(0.001, start + 0.45);
      tone.connect(gain).connect(audio.destination);
      tone.start(start);
      tone.stop(start + 0.45);
    });
  } catch {
    // No audio here; the bell still swings.
  }
}
