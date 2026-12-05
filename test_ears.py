"""Check Gemini listening on the Pi. Speak one sentence after the ding.

    python3 test_ears.py

It prints how loud the room and your voice are, then what Gemini heard.
If it never hears you: raise AI_PET_MIC_GAIN (3, 4, 6) or lower AI_PET_STT_THRESHOLD (150).
"""
import time
from ai_pet import ears, voice

if not ears.available():
    raise SystemExit("No Gemini key (GEMINI_API_KEY or gemini_api_key in api_config.json), or AI_PET_STT=vosk.")
print("model:", ears.MODEL, "| mic:", voice.MIC, "| gain:", voice.MIC_GAIN)
voice._beep()
print("Speak one sentence now...")
t = time.time()
pcm = ears.record()
if pcm is None:
    raise SystemExit("Heard no speech (too quiet?). Try AI_PET_MIC_GAIN=4 or move closer.")
loud = max(ears.rms(pcm[i:i + ears.CHUNK]) for i in range(0, len(pcm), ears.CHUNK))
print("recorded %.1f s, loudest part rms=%d (speech should be above ~500)" % (len(pcm) / 32000, loud))
print("Gemini heard:", repr(ears.transcribe(pcm)), "(%.1f s total)" % (time.time() - t))
