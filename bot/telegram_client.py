import logging
import os
from typing import Optional, Dict, Any, List
from telegram import Bot, InlineKeyboardMarkup, InlineKeyboardButton
from telegram.constants import ParseMode
from bot.config import TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
from bot.marleenkookt import is_dish_spicy, get_dish_category_info, CATEGORY_ICONS

logger = logging.getLogger(__name__)

class TelegramNotifier:
    def __init__(self, bot_token: Optional[str] = None, default_chat_id: Optional[str] = None):
        self.token = bot_token or TELEGRAM_BOT_TOKEN
        self.default_chat_id = default_chat_id or TELEGRAM_CHAT_ID
        self.bot = Bot(token=self.token)

    async def send_message(
        self,
        text: str,
        chat_id: Optional[str] = None,
        reply_markup: Optional[InlineKeyboardMarkup] = None
    ) -> bool:
        """Sends a markdown formatted message to the specified or default chat."""
        target_id = chat_id or self.default_chat_id
        if not target_id:
            logger.error("No Telegram chat ID provided!")
            return False

        try:
            await self.bot.send_message(
                chat_id=target_id,
                text=text,
                parse_mode=ParseMode.MARKDOWN,
                disable_web_page_preview=False,
                reply_markup=reply_markup
            )
            logger.info(f"Message sent to Telegram chat {target_id}")
            return True
        except Exception as e:
            logger.error(f"Failed to send Telegram message to {target_id}: {e}")
            try:
                await self.bot.send_message(
                    chat_id=target_id,
                    text=text,
                    disable_web_page_preview=False,
                    reply_markup=reply_markup
                )
                return True
            except Exception as e2:
                logger.error(f"Fallback plain text message also failed: {e2}")
                return False

    async def send_photo(self, photo_path: str, caption: str = "", chat_id: Optional[str] = None) -> bool:
        """Sends a screenshot/photo to the specified chat."""
        target_id = chat_id or self.default_chat_id
        if not os.path.exists(photo_path):
            logger.warning(f"Photo path does not exist: {photo_path}")
            return False

        try:
            with open(photo_path, "rb") as photo:
                await self.bot.send_photo(
                    chat_id=target_id,
                    photo=photo,
                    caption=caption
                )
            return True
        except Exception as e:
            logger.error(f"Failed to send photo to Telegram: {e}")
            return False

    def format_menu_text(self, week_data: Dict[str, Any], selected_indices: Optional[set] = None) -> str:
        label = week_data.get("label", "Menu")
        dishes = week_data.get("dishes", [])

        num_emojis = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟", "1️⃣1️⃣", "1️⃣2️⃣", "1️⃣3️⃣", "1️⃣4️⃣", "1️⃣5️⃣"]

        text = f"🍽️ *MarleenKookt Menu — {label}*\n\n"

        # Determine which dishes are selected
        if selected_indices is not None:
            chosen_dishes = [d for d in dishes if d.get("index") in selected_indices]
        else:
            chosen_dishes = [d for d in dishes if d.get("is_selected")]

        if chosen_dishes:
            total_count = len(chosen_dishes)
            count_label = "item" if total_count == 1 else "items"
            text += f"🥘 *Jullie huidige selectie ({total_count} {count_label}):*\n"
            for d in chosen_dishes:
                title_clean = d.get("title", "").replace("*", "").replace("_", " ").strip()
                spicy_badge = " 🌶️" if (d.get("is_spicy") or is_dish_spicy(d)) else ""
                cat_name, cat_icon, _, is_extra = get_dish_category_info(d)
                cat_tag = f" _({cat_icon} {cat_name})_" if is_extra else ""
                text += f"• *{title_clean}*{spicy_badge}{cat_tag}\n"
            text += "\n━━━━━━━━━━━━━━━━━━━━\n"
            text += "_(Dikgedrukt met ✅ = geselecteerd · 🌶️ = pittig/bevat peper)_\n\n"
        else:
            text += "*(Nog geen maaltijden geselecteerd voor deze week)*\n\n"
            text += "━━━━━━━━━━━━━━━━━━━━\n"
            text += "_(Dikgedrukt met ✅ = geselecteerd · 🌶️ = pittig/bevat peper)_\n\n"

        main_dishes = [d for d in dishes if not d.get("is_extra")]
        extra_dishes = [d for d in dishes if d.get("is_extra")]

        def render_dish(d: Dict[str, Any]) -> str:
            idx = d.get("index", 1)
            emoji = num_emojis[idx - 1] if idx <= len(num_emojis) else f"{idx}."
            raw_title = d.get("title", f"Gerecht {idx}")
            title = raw_title.replace("*", "").replace("_", " ").strip()
            dish_is_spicy = bool(d.get("is_spicy") or is_dish_spicy(d))
            spicy_badge = " 🌶️" if dish_is_spicy else ""

            if selected_indices is not None:
                is_sel = idx in selected_indices
            else:
                is_sel = d.get("is_selected", False)

            if is_sel:
                title_line = f"✅ {emoji} *{title}*{spicy_badge}"
            else:
                title_line = f"{emoji} {title}{spicy_badge}"

            cat_name, cat_icon, _, is_extra = get_dish_category_info(d)
            raw_tags = d.get("tags", [])
            safe_tags = [t.replace("*", "").replace("_", " ").strip() for t in raw_tags]
            if dish_is_spicy and not any(k in t.lower() for t in safe_tags for k in ["pittig", "uitgesproken"]):
                safe_tags.append("Pittig 🌶️")

            all_tags = []
            if is_extra:
                all_tags.append(f"{cat_icon} {cat_name}")
            all_tags.extend([t for t in safe_tags if t and t.lower() != cat_name.lower() and t.lower() not in ("extra", "extra's")])

            tags_str = f"   _{' · '.join(all_tags)}_\n" if all_tags else ""
            return f"{title_line}\n{tags_str}"

        if main_dishes and extra_dishes:
            text += "🍲 *Hoofdgerechten:*\n"
            for d in main_dishes:
                text += render_dish(d)
            text += "\n✨ *Extra's & Kindergerechten:*\n"
            for d in extra_dishes:
                text += render_dish(d)
        else:
            for d in dishes:
                text += render_dish(d)

        text += (
            "\n━━━━━━━━━━━━━━━━━━━━\n"
            "✍️ *Hoe te kiezen:*\n"
            "Tik op de knoppen van de gerechten hieronder om ze direct te selecteren.\n"
            "Klik daarna op *💾 Opslaan op MarleenKookt* om te bevestigen!"
        )
        return text

    async def send_morning_reminder(self, chat_id: Optional[str] = None, info: Optional[Dict[str, Any]] = None):
        date_line = f"📅 *Volgende bezorging:* {info['date']} ({info.get('details', '')})\n" if info and info.get('date') else ""
        link_url = info.get("order_url", "https://app.marleenkookt.nl/bestellen") if info else "https://app.marleenkookt.nl/bestellen"

        msg = (
            "🍽️ *MarleenKookt herinnering!*\n\n"
            "Goedemorgen! De maaltijden voor aankomende week zijn nog *niet* gekozen.\n\n"
            f"{date_line}\n"
            "Bekijk de gerechten direct in Telegram met `/menu` of kies via de knop hieronder!\n\n"
            "⏰ _Deadline: vanavond voor 23:59_"
        )
        keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("📋 Bekijk menu in Telegram", callback_data="show_menu_0")],
            [InlineKeyboardButton("🌐 Open MarleenKookt site", url=link_url)]
        ])
        return await self.send_message(msg, chat_id, reply_markup=keyboard)

    async def send_already_selected_confirmation(
        self,
        chat_id: Optional[str] = None,
        info: Optional[Dict[str, Any]] = None,
        chosen_dishes: Optional[List[Dict[str, Any]]] = None
    ) -> bool:
        date_line = f"📅 *Bezorging:* {info['date']} ({info.get('details', '')})\n" if info and info.get('date') else ""
        link_url = info.get("order_url", "https://app.marleenkookt.nl/bestellen") if info else "https://app.marleenkookt.nl/bestellen"

        msg = (
            "✅ *MarleenKookt — Alles geregeld!*\n\n"
            "Goedemorgen! De maaltijden voor volgende week zijn al gekozen. 👌\n\n"
        )
        if date_line:
            msg += f"{date_line}\n"

        if chosen_dishes:
            total_items = sum(d.get("quantity", 1) for d in chosen_dishes)
            item_word = "maaltijd" if total_items == 1 else "maaltijden"
            msg += f"🥘 *Jullie gekozen {item_word} ({total_items}x):*\n"
            for d in chosen_dishes:
                title_clean = d.get("title", "").replace("*", "").replace("_", " ").strip()
                qty = d.get("quantity", 1)
                qty_str = f"{qty}x " if qty > 1 else ""
                spicy_badge = " 🌶️" if (d.get("is_spicy") or is_dish_spicy(d)) else ""
                cat_name, cat_icon, _, is_extra = get_dish_category_info(d)
                cat_tag = f" _({cat_icon} {cat_name})_" if is_extra else ""
                msg += f"• {qty_str}*{title_clean}*{spicy_badge}{cat_tag}\n"
            msg += "\n"

        msg += (
            "Lekker bezig en eet smakelijk alvast! 🥘\n\n"
            "_Toch nog iets wijzigen? Dat kan vandaag nog tot 23:59 via de knop hieronder._"
        )

        keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("📋 Wijzig keuze in Telegram", callback_data="show_menu_0")],
            [InlineKeyboardButton("🌐 Open MarleenKookt site", url=link_url)]
        ])
        return await self.send_message(msg, chat_id, reply_markup=keyboard)

    async def send_evening_escalation(self, chat_id: Optional[str] = None, info: Optional[Dict[str, Any]] = None):
        date_line = f"📅 *Bezorging:* {info['date']} ({info.get('details', '')})\n" if info and info.get('date') else ""
        link_url = info.get("order_url", "https://app.marleenkookt.nl/bestellen") if info else "https://app.marleenkookt.nl/bestellen"

        msg = (
            "⚠️ *Laatste kans voor MarleenKookt!*\n\n"
            f"{date_line}\n"
            "🚨 Jullie hebben nog *geen* maaltijden gekozen!\n"
            "Over circa 3 uur (om 23:59) sluit de keuze.\n"
            "Als je nu niets kiest, selecteert Marleen automatisch gerechten voor jullie.\n\n"
            "👉 Typ nu direct `/kies [nummers]` of bekijk het menu met `/menu`!"
        )
        keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("📋 Bekijk menu & kies nu", callback_data="show_menu_0")],
            [InlineKeyboardButton("🌐 Naar MarleenKookt site", url=link_url)]
        ])
        return await self.send_message(msg, chat_id, reply_markup=keyboard)

    async def send_afvalpas_low_balance_alert(
        self,
        balance_str: str,
        balance_val: float,
        min_tikken: int,
        card_number: str,
        municipality: str = "ouderamstel",
        chat_id: Optional[str] = None
    ) -> bool:
        masked_card = f"•••• {card_number[-4:]}" if len(card_number) >= 4 else card_number
        link_url = f"https://mykliko.klikocontainermanager.com/?{municipality}#balance"

        if balance_val <= 0:
            urgency_icon = "🚨"
            headline = "*PAS IS LEEG (0 TIKKEN)!*"
            body_warning = "De ondergrondse container zal *niet* meer openen totdat de pas is opgewaardeerd."
        else:
            urgency_icon = "⚠️"
            headline = f"*Minder dan {min_tikken} tikken over!*"
            body_warning = f"Er staan op dit moment nog maar *{balance_str}* op de afvalpas."

        msg = (
            f"🗑️ {urgency_icon} *Afvalpas Saldo Waarschuwing*\n\n"
            f"{headline}\n"
            f"{body_warning}\n\n"
            f"💳 *Pasnummer:* `{masked_card}`\n"
            f"🏛️ *Gemeente:* Ouder-Amstel\n"
            f"⚙️ *Ingestelde drempel:* {min_tikken} tikken\n\n"
            "Waardeer de pas tijdig op via Mijn Kliko om te voorkomen dat je voor een gesloten container komt te staan!\n\n"
            "👉 *Tik hieronder om direct via iDeal op te waarderen:*"
        )

        keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("💳 Direct Opwaarderen (Kliko)", url=link_url)],
            [InlineKeyboardButton("🗑️ Bekijk Afvalpas in Bot", callback_data="nav_afvalpas")]
        ])
        return await self.send_message(msg, chat_id, reply_markup=keyboard)
