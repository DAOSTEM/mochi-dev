"""Voice in and out. On the Raspberry Pi with the Voice HAT this turns on by itself.

Typing still works on a normal computer (no Voice HAT) or when you set:
  AI_PET_VOICE=0   Mochi does not talk out loud
  AI_PET_LISTEN=0  Mochi does not listen (type instead)
(use =1 to force them on)
"""
import json, os, subprocess, time

AUDIO = os.environ.get("AI_PET_AUDIO", "plughw:1,0")
VOLUME = os.environ.get("AI_PET_VOLUME", "0.2")
MODEL_PATH = os.environ.get("AI_PET_VOSK", os.path.expanduser("~/vosk-model-small-en-us-0.15"))
LISTEN_SECONDS = 12

_model = None
_listen_broken = False

def has_voice_hat():
    try:
        with open("/proc/asound/cards") as f:
            return "sndrpigooglevoi" in f.read()
    except OSError:
        return False

def _on(name):
    v = os.environ.get(name)
    return has_voice_hat() if v is None else v == "1"

def say(text):
    print("Mochi: " + text)
    if not _on("AI_PET_VOICE"):
        return
    try:
        subprocess.run(["espeak-ng", "-w", "/tmp/pet.wav", text], check=True)
        subprocess.run(["sox", "/tmp/pet.wav", "/tmp/pet_quiet.wav", "vol", VOLUME], check=True)
        subprocess.run(["aplay", "-q", "-D", AUDIO, "/tmp/pet_quiet.wav"], check=True)
        time.sleep(0.3)  # let the speaker go quiet so Mochi does not hear itself
    except (OSError, subprocess.CalledProcessError):
        pass

def _listen_vosk():
    global _model
    from vosk import Model, KaldiRecognizer
    if _model is None:
        _model = Model(MODEL_PATH)
    rec = KaldiRecognizer(_model, 16000)
    proc = subprocess.Popen(
        ["arecord", "-D", AUDIO, "-f", "S16_LE", "-r", "16000", "-c", "1", "-t", "raw"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    end = time.time() + LISTEN_SECONDS
    try:
        while time.time() < end:
            data = proc.stdout.read(4000)
            if not data:
                break
            if rec.AcceptWaveform(data):
                text = json.loads(rec.Result()).get("text", "").strip()
                if text:
                    return text
        return ""
    finally:
        proc.terminate()

def listen(prompt=""):
    """Return what the child said (or typed). Empty text means nothing was heard."""
    global _listen_broken
    if _on("AI_PET_LISTEN") and not _listen_broken:
        try:
            print("(listening...)")
            text = _listen_vosk()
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
