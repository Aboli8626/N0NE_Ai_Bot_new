import os
from pathlib import Path

env_path = Path(__file__).resolve().parent / ".env"
if env_path.exists():
    try:
        from dotenv import load_dotenv

        load_dotenv(env_path)
    except ImportError:
        pass

BOT_TOKEN = os.getenv("BOT_TOKEN")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")

CREATOR_ID = int(os.getenv("CREATOR_ID", "1123081524"))
CREATOR_USERNAME = os.getenv("CREATOR_USERNAME", "@not_anyone07")
CREATOR_NAME = os.getenv("CREATOR_NAME", "𝔰")

APP_NAME = "N0NE AI"
APP_VERSION = "1.0.0"

# تنظیمات اختیاری گاردهای مرورگر (خوانده‌شده با os.getenv در browser_helper)
BROWSER_DIRECT_MAX_STEPS = int(os.getenv("BROWSER_DIRECT_MAX_STEPS", "6"))
BROWSER_LOGIN_MAX_STEPS = int(os.getenv("BROWSER_LOGIN_MAX_STEPS", "8"))
BROWSER_LOOP_THRESHOLD = int(os.getenv("BROWSER_LOOP_THRESHOLD", "3"))
BROWSER_LOGIN_LOOP_THRESHOLD = int(os.getenv("BROWSER_LOGIN_LOOP_THRESHOLD", "2"))


def validate_config():
    if not BOT_TOKEN:
        raise RuntimeError(
            "BOT_TOKEN is missing in environment variables."
        )
    if not GEMINI_API_KEY:
        raise RuntimeError(
            "GEMINI_API_KEY is missing in environment variables."
        )
