import json
import logging
import os
from typing import Optional, Dict, Any, Tuple, List
import httpx
from telegram import InlineKeyboardMarkup, InlineKeyboardButton
from bot.config import (
    AFVALPAS_CARD_NUMBER,
    AFVALPAS_PASSWORD,
    AFVALPAS_MUNICIPALITY,
    AFVALPAS_MIN_TIKKEN,
    DATA_DIR
)

logger = logging.getLogger(__name__)


class AfvalpasClient:
    """
    Client for Mijn Kliko / Kliko Container Manager portal.
    Handles login, balance checks, mutation history, and Telegram views for Afvalpas.
    """

    BASE_URL = "https://mykliko.klikocontainermanager.com"
    APP_ID = "mykliko.kcm.com"

    def __init__(
        self,
        card_number: str = AFVALPAS_CARD_NUMBER,
        password: str = AFVALPAS_PASSWORD,
        municipality: str = AFVALPAS_MUNICIPALITY,
        min_tikken: int = AFVALPAS_MIN_TIKKEN
    ):
        self.card_number = (card_number or "").strip()
        self.password = (password or "").strip()
        self.municipality = (municipality or "ouderamstel").strip().lower()
        self.min_tikken = min_tikken
        self.token: Optional[str] = None
        self.client_name = "Ouder Amstel"
        self.client_auth_settings: Dict[str, Any] = {}
        self.session_file = os.path.join(DATA_DIR, "afvalpas_session.json")
        self._load_cached_session()

    def is_configured(self) -> bool:
        """Checks if card credentials have been provided."""
        return bool(self.card_number and self.password)

    def _load_cached_session(self):
        """Loads previously saved session token and settings if present."""
        if os.path.exists(self.session_file):
            try:
                with open(self.session_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if data.get("cardNumber") == self.card_number:
                        self.token = data.get("token")
                        self.client_name = data.get("clientName", self.client_name)
                        self.client_auth_settings = data.get("config", {})
            except Exception as e:
                logger.warning(f"Failed to load cached afvalpas session: {e}")

    def _save_cached_session(self):
        """Saves current session token and settings to file."""
        try:
            os.makedirs(os.path.dirname(self.session_file), exist_ok=True)
            data = {
                "cardNumber": self.card_number,
                "token": self.token,
                "clientName": self.client_name,
                "config": self.client_auth_settings
            }
            with open(self.session_file, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
        except Exception as e:
            logger.warning(f"Failed to save afvalpas session cache: {e}")

    async def get_configuration(self) -> Dict[str, Any]:
        """Fetches portal configuration to determine proper municipality/client name."""
        url = f"{self.BASE_URL}/MyKliko/getConfiguration"
        payload = {
            "name": self.municipality,
            "app": self.APP_ID
        }
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                res = await client.post(url, json=payload)
                if res.status_code == 200:
                    data = res.json()
                    if "name" in data:
                        self.client_name = data["name"]
                    return data
        except Exception as e:
            logger.warning(f"Could not fetch Kliko configuration: {e}")
        return {}

    async def login(self) -> Tuple[bool, Optional[str]]:
        """Logs into Mijn Kliko using card number and password."""
        if not self.is_configured():
            return False, "Afvalpas is niet geconfigureerd in `.env` (vul `AFVALPAS_CARD_NUMBER` en `AFVALPAS_PASSWORD` in)."

        await self.get_configuration()

        url = f"{self.BASE_URL}/MyKliko/loginWithPassword"
        payload = {
            "cardNumber": str(self.card_number),
            "password": str(self.password),
            "clientName": self.client_name,
            "app": self.APP_ID
        }

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                res = await client.post(url, json=payload)
                if res.status_code == 200:
                    data = res.json()
                    if data.get("success") is True and data.get("token"):
                        self.token = data["token"]
                        if "config" in data and isinstance(data["config"], dict):
                            self.client_auth_settings = data["config"]
                        self._save_cached_session()
                        logger.info(f"Afvalpas login successful for card {self.masked_card_number()}")
                        return True, None
                    else:
                        logger.warning(f"Afvalpas login failed: response={data}")
                        return False, "Inloggen mislukt: controleer je pasnummer en wachtwoord."
                else:
                    return False, f"Server gaf HTTP-status {res.status_code}"
        except httpx.ConnectError:
            return False, "Kon geen verbinding maken met het Kliko portaal."
        except Exception as e:
            logger.error(f"Error during Afvalpas login: {e}")
            return False, f"Verbindingsfout bij inloggen: {e}"

    async def get_balance(self, force_refresh: bool = False) -> Tuple[bool, Optional[float], Optional[str], Optional[str]]:
        """
        Retrieves the current balance / number of taps ('tikken') from the waste card.
        Returns: (success, numeric_balance, formatted_string, error_message)
        """
        if not self.is_configured():
            return False, None, None, "Afvalpas is nog niet geconfigureerd in `.env`."

        if not self.token or force_refresh:
            ok, err = await self.login()
            if not ok:
                return False, None, None, err

        url = f"{self.BASE_URL}/MyKliko/getMyBalance"
        payload = {
            "token": self.token,
            "clientName": self.client_name,
            "app": self.APP_ID
        }

        # Attempt call with token, re-login once if token expired (401 or 412)
        for attempt in range(2):
            try:
                async with httpx.AsyncClient(timeout=12.0) as client:
                    res = await client.post(url, json=payload)
                    if res.status_code == 200:
                        data = res.json()
                        raw_balance = data.get("balance")
                        if raw_balance is not None:
                            try:
                                balance_val = float(raw_balance)
                                formatted_str = self.format_balance(balance_val)
                                return True, balance_val, formatted_str, None
                            except (ValueError, TypeError):
                                return True, None, str(raw_balance), None
                        return False, None, None, "Geen saldo gevonden in Kliko antwoord."

                    elif res.status_code in (401, 412) and attempt == 0:
                        logger.info("Afvalpas token expired or rejected, re-authenticating...")
                        login_ok, login_err = await self.login()
                        if not login_ok:
                            return False, None, None, login_err
                        payload["token"] = self.token
                        continue
                    else:
                        return False, None, None, f"Kliko gaf HTTP {res.status_code}"
            except Exception as e:
                logger.error(f"Error retrieving Afvalpas balance: {e}")
                return False, None, None, f"Fout bij ophalen saldo: {e}"

        return False, None, None, "Kon na herhaald inloggen geen saldo ophalen."

    async def get_mutations(self, limit: int = 5) -> Tuple[bool, List[Dict[str, Any]], Optional[str]]:
        """Retrieves recent balance mutations / card taps history."""
        if not self.is_configured():
            return False, [], "Afvalpas is niet geconfigureerd."

        if not self.token:
            ok, err = await self.login()
            if not ok:
                return False, [], err

        url = f"{self.BASE_URL}/MyKliko/listMyBalanceMutations"
        payload = {
            "token": self.token,
            "clientName": self.client_name,
            "app": self.APP_ID
        }

        for attempt in range(2):
            try:
                async with httpx.AsyncClient(timeout=12.0) as client:
                    res = await client.post(url, json=payload)
                    if res.status_code == 200:
                        data = res.json()
                        rows = data.get("rows", [])
                        return True, rows[:limit], None
                    elif res.status_code in (401, 412) and attempt == 0:
                        login_ok, login_err = await self.login()
                        if not login_ok:
                            return False, [], login_err
                        payload["token"] = self.token
                        continue
                    else:
                        return False, [], f"HTTP {res.status_code}"
            except Exception as e:
                logger.error(f"Error retrieving Afvalpas mutations: {e}")
                return False, [], str(e)

        return False, [], "Kon mutaties niet ophalen."

    def format_balance(self, balance: float) -> str:
        """Formats the balance nicely with 'tikken' / currency notation."""
        if balance.is_integer():
            count = int(balance)
            unit = "tik" if count == 1 else "tikken"
            return f"{count} {unit}"
        else:
            return f"{balance:.2f} tikken"

    def masked_card_number(self) -> str:
        """Returns a masked version of the card number (e.g. •••• 1234)."""
        card = str(self.card_number).strip()
        if len(card) <= 4:
            return card
        return f"•••• {card[-4:]}"

    def get_topup_url(self) -> str:
        """Direct link to the municipality's topup page."""
        return f"{self.BASE_URL}/?{self.municipality}#balance"

    async def get_dashboard_view(self) -> Tuple[str, InlineKeyboardMarkup]:
        """Generates the Telegram Afvalpas overview message and interactive keyboard."""
        if not self.is_configured():
            text = (
                "🗑️ *Afvalpas Beheer (Mijn Kliko)*\n\n"
                "⚠️ *Nog niet gekoppeld!*\n\n"
                "Koppel je afvalpas door in je `.env` bestand het volgende in te vullen:\n"
                "```env\n"
                "AFVALPAS_CARD_NUMBER=jouw_pasnummer\n"
                "AFVALPAS_PASSWORD=jouw_wachtwoord\n"
                "AFVALPAS_MUNICIPALITY=ouderamstel\n"
                "AFVALPAS_MIN_TIKKEN=3\n"
                "```\n"
                "Je kunt je pasnummer en wachtwoord vinden op of aanmaken via:\n"
                f"[Mijn Kliko Ouder-Amstel]({self.BASE_URL}/?{self.municipality}#login)"
            )
            keyboard = InlineKeyboardMarkup([
                [InlineKeyboardButton("🌐 Open Mijn Kliko", url=f"{self.BASE_URL}/?{self.municipality}#login")],
                [InlineKeyboardButton("🏠 Hoofdmenu", callback_data="nav_main_menu")]
            ])
            return text, keyboard

        # Fetch balance live
        success, balance, balance_str, err = await self.get_balance()

        topup_url = self.get_topup_url()
        masked_card = self.masked_card_number()

        if success and balance is not None:
            if balance >= self.min_tikken:
                status_icon = "🟢"
                status_text = "Je hebt voldoende tikken om de ondergrondse container te openen."
            elif 0 < balance < self.min_tikken:
                status_icon = "⚠️"
                status_text = (
                    f"🚨 *Let op:* Er staan minder dan {self.min_tikken} tikken op je pas!\n"
                    "Waardeer op tijd op via Kliko om te voorkomen dat de container gesloten blijft."
                )
            else:
                status_icon = "🔴"
                status_text = (
                    "🚨 *Pas is leeg (0 tikken)!*\n"
                    "De container zal niet meer openen. Waardeer direct op via onderstaande knop."
                )

            text = (
                "🗑️ *Afvalpas Overzicht*\n\n"
                f"{status_icon} *Huidig Saldo:* *{balance_str}*\n\n"
                f"{status_text}\n\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                f"💳 *Pasnummer:* `{masked_card}`\n"
                f"🏛️ *Gemeente:* Ouder-Amstel\n"
                f"⏰ *Drempelwaarschuwing:* < {self.min_tikken} tikken\n"
            )
        else:
            text = (
                "🗑️ *Afvalpas Overzicht*\n\n"
                "⚠️ *Kon actueel saldo niet ophalen.*\n\n"
                f"Foutmelding: `{err or 'Onbekende fout'}`\n\n"
                f"💳 *Pasnummer:* `{masked_card}`\n"
                f"🏛️ *Gemeente:* Ouder-Amstel\n\n"
                "Controleer of je pasnummer en wachtwoord kloppen of probeer het opnieuw."
            )

        keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("💳 Waardeer pas op (Kliko)", url=topup_url)],
            [
                InlineKeyboardButton("🔄 Ververs Saldo", callback_data="afvalpas_refresh"),
                InlineKeyboardButton("📜 Recente Mutaties", callback_data="afvalpas_mutations")
            ],
            [InlineKeyboardButton("🏠 Hoofdmenu", callback_data="nav_main_menu")]
        ])

        return text, keyboard

    async def get_mutations_view(self) -> Tuple[str, InlineKeyboardMarkup]:
        """Generates view showing recent mutations / taps on the card."""
        success, rows, err = await self.get_mutations(limit=6)

        masked_card = self.masked_card_number()
        topup_url = self.get_topup_url()

        if not success or not rows:
            text = (
                "📜 *Recente Afvalpas Mutaties*\n\n"
                f"💳 *Pas:* `{masked_card}`\n\n"
                f"{'Geen recente mutaties gevonden of fout bij laden: ' + (err or '') if not rows else ''}"
            )
        else:
            lines = [
                "📜 *Recente Afvalpas Mutaties*\n",
                f"💳 *Pas:* `{masked_card}`\n",
                "━━━━━━━━━━━━━━━━━━━━"
            ]

            for row in rows:
                time_str = row.get("time", "")
                # Format time if string has YYYY-MM-DD HH:MM:SS
                if len(time_str) >= 16:
                    time_display = time_str[:16]
                else:
                    time_display = time_str

                raw_mutation = row.get("mutation", 0)
                try:
                    mut_val = float(raw_mutation)
                    mut_sign = "+" if mut_val > 0 else ""
                    mut_display = f"{mut_sign}{self.format_balance(mut_val)}"
                except Exception:
                    mut_display = str(raw_mutation)

                mut_type = row.get("mutationType", "").capitalize()
                raw_bal_after = row.get("balanceAfter")
                try:
                    bal_after_str = self.format_balance(float(raw_bal_after))
                except Exception:
                    bal_after_str = str(raw_bal_after)

                emoji = "📥" if "+" in mut_display else "🗑️"
                lines.append(
                    f"{emoji} *{time_display}*\n"
                    f"   • Wijziging: *{mut_display}* ({mut_type})\n"
                    f"   • Saldo daarna: {bal_after_str}\n"
                )

            text = "\n".join(lines)

        keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("💳 Waardeer pas op (Kliko)", url=topup_url)],
            [
                InlineKeyboardButton("🔙 Terug naar Afvalpas", callback_data="nav_afvalpas"),
                InlineKeyboardButton("🏠 Hoofdmenu", callback_data="nav_main_menu")
            ]
        ])

        return text, keyboard
