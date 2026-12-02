import asyncio
from datetime import datetime
import json
import logging
import os
from typing import Optional, Any, Dict
import pytz
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from bot.config import (
    REMINDER_DAY,
    MORNING_REMINDER_TIME,
    EVENING_REMINDER_TIME,
    AFVALPAS_CHECK_TIME,
    TIMEZONE,
    DATA_DIR
)
from bot.marleenkookt import MarleenChecker
from bot.telegram_client import TelegramNotifier
from bot.afvalpas import AfvalpasClient

logger = logging.getLogger(__name__)

DAY_NAMES = {
    "mon": "Maandag",
    "tue": "Dinsdag",
    "wed": "Woensdag",
    "thu": "Donderdag",
    "fri": "Vrijdag",
    "sat": "Zaterdag",
    "sun": "Zondag"
}


class MarleenScheduler:
    def __init__(
        self,
        notifier: TelegramNotifier,
        checker: MarleenChecker,
        afvalpas: Optional[AfvalpasClient] = None
    ):
        self.notifier = notifier
        self.checker = checker
        self.afvalpas = afvalpas
        self.scheduler = AsyncIOScheduler(timezone=pytz.timezone(TIMEZONE))
        self.meals_confirmed_today = False
        self.settings_file = os.path.join(DATA_DIR, "settings.json")
        self.reminder_day = self._load_reminder_day()

    def _get_setting(self, key: str, default: Any = None) -> Any:
        """Retrieves a persistent setting from settings.json."""
        if os.path.exists(self.settings_file):
            try:
                with open(self.settings_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    return data.get(key, default)
            except Exception as e:
                logger.error(f"Error reading setting {key} from settings.json: {e}")
        return default

    def _save_setting(self, key: str, value: Any):
        """Persists a key-value pair to settings.json."""
        try:
            os.makedirs(os.path.dirname(self.settings_file), exist_ok=True)
            data = {}
            if os.path.exists(self.settings_file):
                try:
                    with open(self.settings_file, "r", encoding="utf-8") as f:
                        data = json.load(f)
                except Exception:
                    data = {}
            data[key] = value
            with open(self.settings_file, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
        except Exception as e:
            logger.error(f"Error saving setting {key} to settings.json: {e}")

    def _load_reminder_day(self) -> str:
        """Loads saved reminder day from settings.json or defaults to config."""
        day = self._get_setting("reminder_day")
        if day and day.lower()[:3] in DAY_NAMES:
            return day.lower()[:3]
        return REMINDER_DAY.lower()[:3]

    def _save_reminder_day(self, day: str):
        """Saves reminder day to settings.json so it persists across container restarts."""
        self._save_setting("reminder_day", day)

    def get_reminder_day(self) -> str:
        return self.reminder_day

    def get_reminder_day_name(self) -> str:
        return DAY_NAMES.get(self.reminder_day, self.reminder_day.capitalize())

    def parse_time(self, time_str: str):
        parts = time_str.split(":")
        return int(parts[0]), int(parts[1])

    def record_confirmed_delivery(self, info: Dict[str, Any]):
        """Persists confirmed delivery details to settings.json to prevent false escalation alarms."""
        if not info or not info.get("date"):
            return
        today_str = datetime.now(pytz.timezone(TIMEZONE)).strftime("%Y-%m-%d")
        data = {
            "date": info.get("date"),
            "details": info.get("details", ""),
            "confirmed_date": today_str,
            "timestamp": datetime.now(pytz.timezone(TIMEZONE)).isoformat()
        }
        self._save_setting("last_confirmed_delivery", data)
        logger.info(f"Recorded confirmed delivery in settings: {data}")

    async def morning_job(self, chat_id: Optional[str] = None):
        logger.info("Executing scheduled Morning Job...")
        is_selected, reason, info = await self.checker.check_meals_selected()
        logger.info(f"Morning check result: is_selected={is_selected}, reason={reason}")

        # Always check menu details across upcoming weeks to verify selection and retrieve dishes
        chosen_dishes = []
        delivery_info = dict(info) if info else {}
        target_week_label = ""
        any_week_has_selection = False

        try:
            menus = await self.checker.get_all_menus()
            weeks = menus.get("weeks", [])
            if weeks:
                target_week = None
                selected_fallback_week = None
                # First pass: prefer a non-delivered week with actual chosen dishes
                for w in weeks:
                    w_label_lower = w.get("label", "").lower()
                    if "bezorgd" in w_label_lower:
                        continue
                    w_dishes = [d for d in w.get("dishes", []) if d.get("is_selected") or (d.get("quantity", 0) > 0)]
                    if len(w_dishes) > 0:
                        target_week = w
                        chosen_dishes = w_dishes
                        any_week_has_selection = True
                        break
                    if w.get("is_week_selected") and not selected_fallback_week:
                        selected_fallback_week = w

                # Second pass: fall back to a week marked as selected in its tab label
                if not target_week and selected_fallback_week:
                    target_week = selected_fallback_week
                    any_week_has_selection = True

                # If no week had selected meals, select the first active (non-delivered) week
                if not target_week:
                    for w in weeks:
                        if "bezorgd" not in w.get("label", "").lower():
                            target_week = w
                            break
                    if not target_week:
                        target_week = weeks[0]

                if target_week:
                    target_week_label = target_week.get("label", "").split("\n")[0].strip()
                    if not delivery_info.get("date") and target_week_label:
                        delivery_info["date"] = target_week_label
        except Exception as e:
            logger.error(f"Error fetching menu details during morning_job: {e}", exc_info=True)

        # Consider meals confirmed if dashboard returned True, or dishes were found, or week tab was marked selected
        meals_confirmed = (is_selected is True) or any_week_has_selection or (len(chosen_dishes) > 0)
        logger.info(f"Morning final confirmation evaluation: meals_confirmed={meals_confirmed} (is_selected={is_selected}, any_week_has_selection={any_week_has_selection}, dishes={len(chosen_dishes)})")

        if meals_confirmed:
            self.meals_confirmed_today = True
            if delivery_info and delivery_info.get("date"):
                self.record_confirmed_delivery(delivery_info)
            await self.notifier.send_already_selected_confirmation(
                chat_id=chat_id,
                info=delivery_info,
                chosen_dishes=chosen_dishes
            )
        else:
            await self.notifier.send_morning_reminder(
                chat_id=chat_id,
                info=delivery_info
            )

    async def evening_job(self):
        logger.info("Executing scheduled Evening Job...")
        is_selected, reason, info = await self.checker.check_meals_selected()
        logger.info(f"Evening check result: is_selected={is_selected}, reason={reason}")

        # If inconclusive on first try, retry once after 15 seconds
        if is_selected is None:
            logger.info("First evening check inconclusive, retrying in 15 seconds...")
            await asyncio.sleep(15)
            is_selected, reason, info = await self.checker.check_meals_selected()
            logger.info(f"Retry evening check result: is_selected={is_selected}, reason={reason}")

        if is_selected is True:
            logger.info("Meals are already chosen, skipping evening escalation.")
            if info and info.get("date"):
                self.record_confirmed_delivery(info)
            return

        # Double check via get_all_menus before escalating to prevent false alarm
        try:
            menus = await self.checker.get_all_menus()
            for w in menus.get("weeks", []):
                w_dishes = [d for d in w.get("dishes", []) if d.get("is_selected") or (d.get("quantity", 0) > 0)]
                if len(w_dishes) > 0 or w.get("is_week_selected"):
                    logger.info(f"Evening check: found chosen dishes in {w.get('label')}, skipping escalation.")
                    if info and info.get("date"):
                        self.record_confirmed_delivery(info)
                    return
        except Exception as e:
            logger.error(f"Error double-checking menu in evening_job: {e}")

        if is_selected is None:
            logger.warning(f"Evening check failed or inconclusive ({reason}), skipping escalation to avoid false alarm.")
            return

        # is_selected is False: verify that this date was not already confirmed today
        if info and info.get("date"):
            last_confirmed = self._get_setting("last_confirmed_delivery")
            if last_confirmed and last_confirmed.get("date") == info.get("date"):
                today_str = datetime.now(pytz.timezone(TIMEZONE)).strftime("%Y-%m-%d")
                if last_confirmed.get("confirmed_date") == today_str:
                    logger.info(f"Delivery {info['date']} was already confirmed today, skipping evening escalation.")
                    return

            # Valid unconfirmed delivery: send urgent escalation
            await self.notifier.send_evening_escalation(info=info)
        else:
            logger.warning("No valid delivery date found in info; skipping evening escalation.")

    async def afvalpas_check_job(self):
        """
        Scheduled check to verify if the waste card balance is below the minimum threshold.
        Sends a warning notification to Telegram if balance < 3 tikken.
        """
        if not self.afvalpas or not self.afvalpas.is_configured():
            logger.info("Afvalpas not configured, skipping balance check.")
            return

        logger.info("Executing scheduled Afvalpas balance check...")
        success, balance, balance_str, err = await self.afvalpas.get_balance(force_refresh=True)

        if not success or balance is None:
            logger.warning(f"Could not retrieve Afvalpas balance during scheduled check: {err}")
            return

        logger.info(f"Afvalpas balance: {balance} tikken (threshold: {self.afvalpas.min_tikken})")

        if balance < self.afvalpas.min_tikken:
            # Check if an alert was already sent today for this balance level to prevent spam
            today_str = datetime.now(pytz.timezone(TIMEZONE)).strftime("%Y-%m-%d")
            last_alert_date = self._get_setting("last_afvalpas_alert_date")
            last_alert_balance = self._get_setting("last_afvalpas_alert_balance")

            should_alert = False
            if last_alert_date != today_str:
                should_alert = True
            elif last_alert_balance is not None and balance < float(last_alert_balance):
                # Alert again if the balance dropped even lower on the same day
                should_alert = True

            if should_alert:
                logger.info(f"Sending low balance alert for Afvalpas ({balance} tikken)...")
                await self.notifier.send_afvalpas_low_balance_alert(
                    balance_str=balance_str or f"{balance} tikken",
                    balance_val=balance,
                    min_tikken=self.afvalpas.min_tikken,
                    card_number=self.afvalpas.card_number,
                    municipality=self.afvalpas.municipality
                )
                self._save_setting("last_afvalpas_alert_date", today_str)
                self._save_setting("last_afvalpas_alert_balance", balance)
        else:
            # Balance is healthy, reset the alert balance marker
            if self._get_setting("last_afvalpas_alert_balance") is not None:
                self._save_setting("last_afvalpas_alert_balance", None)

    def _reschedule(self):
        """Updates the cron jobs with the current reminder_day and checks."""
        morning_hour, morning_minute = self.parse_time(MORNING_REMINDER_TIME)
        evening_hour, evening_minute = self.parse_time(EVENING_REMINDER_TIME)

        day = self.reminder_day

        self.scheduler.add_job(
            self.morning_job,
            CronTrigger(day_of_week=day, hour=morning_hour, minute=morning_minute, timezone=TIMEZONE),
            id="morning_reminder",
            name="Morning Marleen Reminder",
            replace_existing=True
        )

        self.scheduler.add_job(
            self.evening_job,
            CronTrigger(day_of_week=day, hour=evening_hour, minute=evening_minute, timezone=TIMEZONE),
            id="evening_reminder",
            name="Evening Marleen Escalation Reminder",
            replace_existing=True
        )

        # Schedule Afvalpas daily check
        afval_hour, afval_minute = self.parse_time(AFVALPAS_CHECK_TIME)
        self.scheduler.add_job(
            self.afvalpas_check_job,
            CronTrigger(hour=afval_hour, minute=afval_minute, timezone=TIMEZONE),
            id="afvalpas_check",
            name="Daily Afvalpas Balance Check",
            replace_existing=True
        )

        logger.info(
            f"Rescheduled Marleen reminders to {day.upper()} (morning: {MORNING_REMINDER_TIME}, evening: {EVENING_REMINDER_TIME}) "
            f"and Afvalpas check to daily at {AFVALPAS_CHECK_TIME}."
        )

    def set_reminder_day(self, new_day: str) -> str:
        """Sets a new reminder day, persists it, and updates scheduler."""
        day_code = new_day.lower()[:3]
        if day_code not in DAY_NAMES:
            raise ValueError(f"Invalid day: {new_day}")

        self.reminder_day = day_code
        self._save_reminder_day(day_code)
        self._reschedule()
        return DAY_NAMES[day_code]

    def start(self):
        self._reschedule()
        self.scheduler.start()
        logger.info(
            f"Scheduler started. Morning job set for {self.reminder_day.upper()} at {MORNING_REMINDER_TIME}, "
            f"Evening job set for {self.reminder_day.upper()} at {EVENING_REMINDER_TIME}, "
            f"Afvalpas check daily at {AFVALPAS_CHECK_TIME} ({TIMEZONE})."
        )
