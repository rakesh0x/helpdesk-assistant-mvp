// Speech in and out, all in the browser: Web Speech API for listening and the browser's own
// voice for reading replies. Nothing here talks to the backend; the caller hands the final
// transcript to the chat thread.

export interface SpeechHandlers {
  /** Words recognised so far in this utterance, updated as the user speaks. */
  onInterim?: (text: string) => void;
  /** The finished utterance. Called at most once per session. */
  onFinal: (text: string) => void;
  /** Recognition stopped, with or without a final transcript. */
  onEnd?: () => void;
  onError?: (error: SpeechRecognitionErrorCode) => void;
}

export function isSpeechSupported(): boolean {
  return typeof window !== "undefined" && !!(window.SpeechRecognition || window.webkitSpeechRecognition);
}

/** Listens for one utterance. Returns null when the browser has no speech recognition. */
export function speechtrans(handlers: SpeechHandlers): SpeechRecognition | null {
  const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;

  if (!Recognition) {
    console.error("speech recognition is not available");
    return null;
  }

  const recognition = new Recognition();

  recognition.lang = "en-US";
  recognition.continuous = false;
  recognition.interimResults = true;

  let sent = false;

  recognition.onresult = (event) => {
    const results = Array.from(event.results);
    const transcription = results.map((result) => result[0].transcript).join("");
    handlers.onInterim?.(transcription);

    const finaltranscription = results
      .filter((result) => result.isFinal)
      .map((result) => result[0].transcript)
      .join("")
      .trim();

    if (!finaltranscription || sent) return;
    sent = true;
    handlers.onFinal(finaltranscription);
  };

  recognition.onerror = (event) => {
    // "no-speech" and "aborted" are normal: silence, or we stopped it ourselves.
    if (event.error !== "no-speech" && event.error !== "aborted") {
      console.error("Speech recognition error", event.error);
    }
    handlers.onError?.(event.error);
  };

  recognition.onend = () => handlers.onEnd?.();

  recognition.start();

  return recognition;
}

/** Turns an assistant reply (markdown with a Sources list) into something worth reading aloud. */
export function toSpeakable(markdown: string): string {
  return markdown
    .split("**Sources**")[0]
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1") // links → their text
    .replace(/\s*\[\d+(,\s*\d+)*\]/g, "") // citation markers like [1] or [1, 2]
    .replace(/[*_`#>]/g, "") // emphasis, code, headings, quotes
    .replace(/^\s*[-\d]+[.)]?\s+/gm, "") // list markers
    .replace(/\s+/g, " ")
    .trim();
}

const BROWSER_VOICE = "Samantha"; // macOS/iOS system voice; other systems use their default

/** The browser loads its voice list asynchronously, so wait briefly for it on first use. */
function getBrowserVoice(): Promise<SpeechSynthesisVoice | undefined> {
  const find = () => window.speechSynthesis.getVoices().find((v) => v.name.startsWith(BROWSER_VOICE));
  if (window.speechSynthesis.getVoices().length) return Promise.resolve(find());
  return new Promise((resolve) => {
    const done = () => resolve(find());
    window.speechSynthesis.addEventListener("voiceschanged", done, { once: true });
    setTimeout(done, 1000);
  });
}

/** Bumped by stopSpeaking(), so a reply that was stopped never starts speaking afterwards. */
let speechId = 0;

/** Reads text aloud with the browser voice and resolves when finished or stopped. */
export async function speak(text: string): Promise<void> {
  if (typeof window === "undefined" || !window.speechSynthesis || !text) return;
  const id = ++speechId;
  const voice = await getBrowserVoice();
  if (id !== speechId) return; // stopped while the voice list was loading
  return new Promise((resolve) => {
    window.speechSynthesis.cancel();
    const utterance = new SpeechSynthesisUtterance(text);
    utterance.lang = "en-US";
    if (voice) utterance.voice = voice;
    utterance.onend = () => resolve();
    utterance.onerror = () => resolve();
    window.speechSynthesis.speak(utterance);
  });
}

export function stopSpeaking() {
  if (typeof window === "undefined") return;
  speechId++;
  window.speechSynthesis?.cancel();
}
