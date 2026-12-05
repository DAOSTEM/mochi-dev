"""Voice in and out. On the Raspberry Pi with the Voice HAT this turns on by itself.

Typing still works on a normal computer (no Voice HAT) or when you set:
  AI_PET_VOICE=0   Mochi does not talk out loud
  AI_PET_LISTEN=0  Mochi does not listen (type instead)
(use =1 to force them on)

Run check_mic.py first if Mochi talks but does not hear you.
"""
import array, glob, json, os, shutil, subprocess, sys, time
from pathlib import Path

AUDIO = os.environ.get("AI_PET_AUDIO", "plughw:1,0")   # speaker (and mic if AI_PET_MIC is not set)
MIC = os.environ.get("AI_PET_MIC", AUDIO)               # e.g. a USB microphone: plughw:2,0
try:
    MIC_GAIN = float(os.environ.get("AI_PET_MIC_GAIN", "1"))   # make a quiet mic louder: 3, 4, 6...
except ValueError:
    MIC_GAIN = 1.0
VOLUME = os.environ.get("AI_PET_VOLUME", "0.2")
LISTEN_SECONDS = 12
ROOT = Path(__file__).resolve().parents[1]
MODEL_NAME = "vosk-model-small-en-us-0.15"

_model = None
_listen_broken = False
_ears_fails = 0
_ears_noted = False

QUIT_WORDS = {"goodbye", "good bye", "bye", "bye bye", "stop", "quit", "exit"}

class QuitRequested(Exception):
    """The child said goodbye. Raised anywhere so the program can end politely."""

def wants_quit(text):
    t = text.lower().strip(" .!?")
    return t in QUIT_WORDS or t.endswith(" goodbye") or t.startswith("goodbye")

def model_path():
    """First folder that exists: AI_PET_VOSK, ~/vosk-model, ~/<model>, ./models/<model>."""
    options = [os.environ.get("AI_PET_VOSK", ""),
               os.path.expanduser("~/vosk-model"),
               os.path.expanduser("~/" + MODEL_NAME),
               str(ROOT / "models" / MODEL_NAME)]
    for p in options:
        if p and os.path.isdir(p):
            return p
    raise FileNotFoundError("Vosk model not found. Expected ~/vosk-model (or set AI_PET_VOSK).")

def has_voice_hat():
    try:
        with open("/proc/asound/cards") as f:
            return "sndrpigooglevoi" in f.read()
    except OSError:
        return False

def _on(name):
    v = os.environ.get(name)
    return has_voice_hat() if v is None else v == "1"

def _play(path):
    subprocess.run(["aplay", "-q", "-D", AUDIO, path], check=True)

_piper_note_shown = False

def piper_model():
    """A Piper voice (.onnx) if there is one: AI_PET_PIPER, ~/piper/*.onnx. None = use espeak-ng."""
    if os.environ.get("AI_PET_TTS", "").lower() == "espeak":
        return None
    p = os.environ.get("AI_PET_PIPER", "")
    if p and os.path.isfile(p):
        return p
    found = sorted(glob.glob(os.path.expanduser("~/piper/*.onnx")))
    return found[0] if found else None

def _make_wav(text):
    """Write /tmp/pet.wav. Natural Piper voice if installed, otherwise the old espeak-ng voice."""
    global _piper_note_shown
    model = piper_model()
    if model:
        cmd = ["piper"] if shutil.which("piper") else [sys.executable, "-m", "piper"]
        try:
            subprocess.run(cmd + ["--model", model, "--output_file", "/tmp/pet.wav"],
                           input=text.encode("utf-8"), check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)
            return
        except (OSError, subprocess.SubprocessError):
            if not _piper_note_shown:
                _piper_note_shown = True
                print("(Piper voice not working, using espeak-ng instead)")
    subprocess.run(["espeak-ng", "-w", "/tmp/pet.wav", text], check=True)

def say(text):
    print("Mochi: " + text)
    if not _on("AI_PET_VOICE"):
        return
    try:
        _make_wav(text)
        subprocess.run(["sox", "/tmp/pet.wav", "/tmp/pet_quiet.wav", "vol", VOLUME], check=True)
        _play("/tmp/pet_quiet.wav")
        time.sleep(0.3)  # let the speaker go quiet so Mochi does not hear itself
    except (OSError, subprocess.CalledProcessError):
        pass

def _beep():
    """A short 'ding' that means: now you can talk."""
    try:
        subprocess.run(["sox", "-n", "/tmp/pet_beep.wav", "synth", "0.15", "sine", "880", "vol", VOLUME],
                       check=True, stderr=subprocess.DEVNULL)
        _play("/tmp/pet_beep.wav")
    except (OSError, subprocess.CalledProcessError):
        pass

def boost(data, gain):
    """Make 16-bit audio louder by `gain` (clipped so it cannot wrap around)."""
    if gain == 1:
        return data
    a = array.array("h", data[: len(data) // 2 * 2])
    for i, v in enumerate(a):
        x = int(v * gain)
        a[i] = 32767 if x > 32767 else -32768 if x < -32768 else x
    return a.tobytes()

def _listen_vosk(words):
    global _model
    from vosk import Model, KaldiRecognizer
    if _model is None:
        _model = Model(model_path())
    if words:  # only listen for these words: much more accurate for menus and yes/no
        rec = KaldiRecognizer(_model, 16000, json.dumps(list(words) + ["[unk]"]))
    else:
        rec = KaldiRecognizer(_model, 16000)
    proc = subprocess.Popen(
        ["arecord", "-D", MIC, "-f", "S16_LE", "-r", "16000", "-c", "1", "-t", "raw"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    end = time.time() + LISTEN_SECONDS
    try:
        while time.time() < end:
            data = proc.stdout.read(4000)
            if not data:
                break
            if rec.AcceptWaveform(boost(data, MIC_GAIN)):
                text = json.loads(rec.Result()).get("text", "").replace("[unk]", "").strip()
                if text:
                    return " ".join(text.split())
        return ""
    finally:
        proc.terminate()

def listen(prompt="", words=None):
    """Return what the child said (or typed). Empty text means nothing was heard.
    words: optional list of words/phrases to listen for (voice only)."""
    global _listen_broken, _ears_fails, _ears_noted
    if _on("AI_PET_LISTEN") and not _listen_broken:
        try:
            _beep()
            print("(listening...)")
            text = None
            if _ears_fails < 3:   # Gemini ears first (better), Vosk if that fails
                try:
                    from . import ears
                    if ears.available():
                        if not _ears_noted:
                            _ears_noted = True
                            print("(Gemini listens for me: the voice is sent to Google. "
                                  "Set AI_PET_STT=vosk to stay offline.)")
                        text = ears.listen_gemini(words)
                except Exception as e:
                    _ears_fails += 1
                    print("(Gemini ears problem: " + str(e)[:120] + " -> using Vosk)")
            if text is None:
                text = _listen_vosk(words)
            if text:
                print("You said: " + text)
            return text
        except Exception as e:  # no model or no mic: type instead
            _listen_broken = True
            print("(voice input not available: " + str(e) + ")")
    try:
        return input(prompt or "You: ").strip()
    except EOFError:
        return "goodbye"
