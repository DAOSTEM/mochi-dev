"""Mochi voice audition: plays the same sentence in five Gemini voices.

    python3 test_voices.py

Pick the one you like, then set it for Mochi:
    export AI_PET_LIVE_VOICE=Leda        (or put it in ~/.bashrc)
"""
import asyncio
import subprocess
import sys

from ai_pet import live
from google import genai
from google.genai import types


# Try five different Gemini voices
VOICES = [
    ("Puck", "Playful and energetic"),
    ("Leda", "Youthful and gentle"),
    ("Aoede", "Light and friendly"),
    ("Zephyr", "Bright and cheerful"),
    ("Kore", "Warm and clear"),
]

SENTENCE = (
    "Hi there, my friend! "
    "I'm so happy to play with you today!"
)


def play_audio(pcm):
    if not pcm:
        print("No audio received.")
        return

    cmd = [
        "aplay", "-q",
        "-D", live.AUDIO,
        "-f", "S16_LE",
        "-r", "24000",
        "-c", "1",
        "-t", "raw"
    ]

    p = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    p.communicate(live.boost(pcm, live.VOLUME))


async def test_voice(client, voice_name, description):
    print("\n" + "=" * 45)
    print("VOICE:", voice_name)
    print(description)
    print("=" * 45)

    config = {
        "response_modalities": ["AUDIO"],
        "output_audio_transcription": {},
        "speech_config": {
            "voice_config": {
                "prebuilt_voice_config": {
                    "voice_name": voice_name
                }
            }
        }
    }

    pcm = b""
    said = ""

    try:
        async with client.aio.live.connect(
            model=live.MODEL,
            config=config
        ) as session:

            await session.send_realtime_input(text=SENTENCE)

            async for response in session.receive():
                sc = response.server_content

                if not sc:
                    continue

                if sc.model_turn:
                    for part in sc.model_turn.parts:
                        if part.inline_data and part.inline_data.data:
                            pcm += part.inline_data.data

                if sc.output_transcription and sc.output_transcription.text:
                    said += sc.output_transcription.text

                if sc.turn_complete:
                    break

        print("Text:", said.strip() or SENTENCE)
        print("Playing voice:", voice_name)

        if pcm:
            play_audio(pcm)
            print("Finished.")
        else:
            print("No audio received for this voice.")

    except Exception as e:
        print("ERROR with", voice_name, ":", str(e)[:300])


async def main():
    key = live.api_key()

    if not key:
        print("Gemini API key not found.")
        return

    client = genai.Client(
        api_key=key,
        http_options=types.HttpOptions(
            api_version="v1beta"
        )
    )

    print("\nMOCHI VOICE AUDITION")
    print("Volume:", live.VOLUME)
    print("Model:", live.MODEL)
    print("Testing 5 voices one by one...\n")

    for voice_name, description in VOICES:
        await test_voice(client, voice_name, description)
        await asyncio.sleep(1)

    print("\nAll voice tests completed!")
    print("Which voice do you like best?")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nTest stopped.")
        sys.exit(0)
