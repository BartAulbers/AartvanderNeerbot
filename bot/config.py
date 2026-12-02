import os
from dotenv import load_dotenv, find_dotenv

# Robustly find .env or env
dotenv_file = find_dotenv()
if dotenv_file:
    load_dotenv(dotenv_file)
else:
    for candidate in [".env", "env", os.path.join(os.path.dirname(__file__), "..", ".env"), os.path.join(os.path.dirname(__file__), "..", "env")]:
        if os.path.exists(candidate):
            load_dotenv(candidate)
            break

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "8604709697:AAGForn7n3SXUhkrUGgS7c6p7SYMSpZKKa0")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "-5180109170")
ADMIN_USER_ID = os.getenv("ADMIN_USER_ID", "12528644")

MARLEENKOOKT_EMAIL = os.getenv("MARLEENKOOKT_EMAIL", "")
MARLEENKOOKT_PASSWORD = os.getenv("MARLEENKOOKT_PASSWORD", "")

REMINDER_DAY = os.getenv("REMINDER_DAY", "sun").lower()
MORNING_REMINDER_TIME = os.getenv("MORNING_REMINDER_TIME", "09:00")
EVENING_REMINDER_TIME = os.getenv("EVENING_REMINDER_TIME", "21:00")
TIMEZONE = os.getenv("TZ", "Europe/Amsterdam")

DATA_DIR = os.getenv("DATA_DIR", "/app/data")

# Home Assistant Integration (optioneel / legacy)
HASS_URL = os.getenv("HASS_URL", "")
HASS_TOKEN = os.getenv("HASS_TOKEN", "")

# Afvalpas Integratie (Mijn Kliko / Ouder-Amstel)
AFVALPAS_CARD_NUMBER = os.getenv("AFVALPAS_CARD_NUMBER", "")
AFVALPAS_PASSWORD = os.getenv("AFVALPAS_PASSWORD", "")
AFVALPAS_MUNICIPALITY = os.getenv("AFVALPAS_MUNICIPALITY", "ouderamstel")
AFVALPAS_MIN_TIKKEN = int(os.getenv("AFVALPAS_MIN_TIKKEN", "3"))
AFVALPAS_CHECK_TIME = os.getenv("AFVALPAS_CHECK_TIME", "10:00")
