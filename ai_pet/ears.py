"""Gemini as Mochi's ears (speech to text). No Live API needed, any Gemini key works.

voice.listen() calls listen_gemini() first. If it fails (no internet, bad key), Mochi
falls back to Vosk for that question, so the pet never goes deaf.

  record one sentence  ->  send it to Gemini as a short WAV  ->  get the words back

Settings (all optional):
  AI_PET_STT=vosk          stay offline, never send the voice to Google
  AI_PET_STT_MODEL         default gemini-3.8-flash (any model that takes audio)
  AI_PET_STT_THRESHOLD     loudness that counts as speech (default: measured from room noise)
  AI_PET_MIC, AI_PET_MIC_GAIN  same as the rest of Mochi (see voice.py)
"""
import array, base64, io, json, os, subprocess, time, urllib.error, urllib.request, wave

from .voice import MIC, MIC_GAIN, LISTEN_SECONDS, boost

MODEL = os.environ.get("AI_PET_STT_MODEL", "gemini-3.8-flash")
BASE = os.environ.get("AI_PET_GEMINI_BASE", "https://generativelanguage.googleapis.com/v1beta")
CHUNK = 3200            # 100 ms of 16 kHz 16-bit mono
MIN_THRESHOLD = 250     # never treat anything quieter than this as speech
END_SILENCE = 9         # chunks of quiet (0.9 s) that end a sentence
MAX_CHUNKS = 150        # longest sentence: 15 seconds

PROMPT = ("This is a young child speaking English to a toy pet. Write down exactly the words you hear. "
          "Reply with ONLY those words, nothing else. If there is no clear speech, reply with exactly: NONE")


def key():
    from .live import api_key
    return api_key()


def available():
    """True when Gemini ears should be tried: a key exists and AI_PET_STT is not 'vosk'."""
    return os.environ.get("AI_PET_STT", "").lower() != "vosk" and bool(key())


def rms(data):
    a = array.array("h", data[: len(data) // 2 * 2])
    if not a:
        return 0.0
    return (sum(v * v for v in a) / len(a)) ** 0.5


def record(max_wait=None, popen=subprocess.Popen):
    """Record one sentence: wait for speech, stop after 0.9 s of quiet. Returns PCM bytes or None."""
    max_wait = LISTEN_SECONDS if max_wait is None else max_wait
    proc = popen(["arecord", "-D", MIC, "-f", "S16_LE", "-r", "16000", "-c", "1", "-t", "raw", "-q"],
                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    t0 = time.time()
    recent, calm, frames = [], [], []
    started, loud, quiet = False, 0, 0
    try:
        thr = float(os.environ.get("AI_PET_STT_THRESHOLD", "0"))
    except ValueError:
        thr = 0.0
    try:
        while True:
            raw = proc.stdout.read(CHUNK)
            if not raw:
                break
            d = boost(raw, MIC_GAIN)
            r = rms(d)
            if not started:
                recent = (recent + [d])[-6:]          # keep 0.4 s before the first loud chunk
                if len(calm) < 5:                      # first 0.5 s: measure the room noise
                    calm.append(r)
                    if len(calm) == 5 and not thr:
                        thr = max(MIN_THRESHOLD, min(calm) * 3)
                    continue
                loud = loud + 1 if r > (thr or MIN_THRESHOLD) else 0
                if loud >= 2:
                    started, frames, quiet = True, list(recent), 0
                elif time.time() - t0 > max_wait:
                    return None
            else:
                frames.append(d)
                quiet = 0 if r > thr else quiet + 1
                if quiet >= END_SILENCE or len(frames) >= MAX_CHUNKS:
                    break
    finally:
        proc.terminate()
    if not started or len(frames) < 4:
        return None
    return b"".join(frames)


def wav_bytes(pcm):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(pcm)
    return buf.getvalue()


def transcribe(pcm, words=None):
    """Send the audio to Gemini. Returns the words ('' if none). Raises on network / key problems."""
    prompt = PROMPT
    if words:
        prompt += (" The child is probably saying one of these: " + ", ".join(sorted(set(words)))
                   + " (but write what you actually hear).")
    body = {"contents": [{"parts": [
                {"text": prompt},
                {"inline_data": {"mime_type": "audio/wav",
                                 "data": base64.b64encode(wav_bytes(pcm)).decode("ascii")}}]}],
            "generationConfig": {"temperature": 0}}
    req = urllib.request.Request(
        BASE + "/models/" + MODEL + ":generateContent",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "x-goog-api-key": key()})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            data = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise RuntimeError("Gemini HTTP " + str(e.code) + ": " + e.read().decode("utf-8", "replace")[:150])
    parts = (data.get("candidates") or [{}])[0].get("content", {}).get("parts", [])
    text = " ".join(p.get("text", "") for p in parts).strip().strip('"')
    if text.upper().strip(" .!") == "NONE":
        return ""
    return " ".join(text.split())


def listen_gemini(words=None):
    """Record one sentence and return what was said. '' = nothing heard."""
    pcm = record()
    if pcm is None:
        return ""
    return transcribe(pcm, words)
