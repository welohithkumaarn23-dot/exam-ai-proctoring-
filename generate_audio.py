"""
Generates all 7 real, natural-sounding English MP3 voice warning files
into static/audio/ using Microsoft Edge Neural TTS (edge-tts).

Run: python generate_audio.py
"""
import asyncio
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT_DIR))

from config import Config
from services.voice_alerts import ALERT_MESSAGES

VOICE = "en-US-AriaNeural"  # Clear, authoritative, professional English voice


async def generate_all():
    import edge_tts

    Config.ensure_directories()
    for filename, text in ALERT_MESSAGES.items():
        out_path = Config.AUDIO_DIR / filename
        communicate = edge_tts.Communicate(text, voice=VOICE, rate="-5%", volume="+10%")
        await communicate.save(str(out_path))
        size = out_path.stat().st_size if out_path.exists() else 0
        print(f"[OK] Generated {filename} ({size:,} bytes)")


if __name__ == "__main__":
    asyncio.run(generate_all())
