import asyncio
import logging
import re
import sys
import time
from typing import Dict, List, Set, Any, Optional
from telegram import (
    Update,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    ReplyKeyboardMarkup,
    KeyboardButton,
    BotCommand
)
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ContextTypes,
    filters
)

from bot.config import (
    TELEGRAM_BOT_TOKEN,
    ADMIN_USER_ID,
    MORNING_REMINDER_TIME,
    EVENING_REMINDER_TIME
)
from bot.marleenkookt import MarleenChecker, is_dish_spicy, get_dish_category_info, CATEGORY_ICONS
from bot.telegram_client import TelegramNotifier
from bot.scheduler import MarleenScheduler
from bot.homeassistant import HomeAssistantClient
from bot.afvalpas import AfvalpasClient

# Configure logging
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
    handlers=[logging.StreamHandler(sys.stdout)]
)
logger = logging.getLogger(__name__)

checker = MarleenChecker()
notifier = TelegramNotifier()
afvalpas = AfvalpasClient()
scheduler = MarleenScheduler(notifier=notifier, checker=checker, afvalpas=afvalpas)
hass = HomeAssistantClient()

# Cache for scraped menus: {"data": [...], "timestamp": float}
cached_menus: Dict[str, Any] = {}
MENU_CACHE_TTL = 900  # 15 minutes TTL to prevent stale weeks across days


def is_menu_cache_valid() -> bool:
    """Returns True if cached_menus has data and is fresher than MENU_CACHE_TTL."""
    return bool(cached_menus.get("data") and (time.time() - cached_menus.get("timestamp", 0) < MENU_CACHE_TTL))

# Active meal selections in chat: {chat_id: {"week_index": int, "selected": set(int)}}
active_selections: Dict[int, Dict] = {}


def get_persistent_reply_keyboard() -> ReplyKeyboardMarkup:
    """Bottom persistent menu buttons always visible to the user."""
    return ReplyKeyboardMarkup(
        [
            [KeyboardButton("🍲 MarleenKookt"), KeyboardButton("🗑️ Afvalpas")],
            [KeyboardButton("🏠 Hoofdmenu")]
        ],
        resize_keyboard=True,
        is_persistent=True
    )


def get_main_menu_keyboard() -> InlineKeyboardMarkup:
    """Builds the central household dashboard menu."""
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🍲 MarleenKookt", callback_data="nav_marleen"),
            InlineKeyboardButton("🗑️ Afvalpas Saldo", callback_data="nav_afvalpas")
        ],
        [
            InlineKeyboardButton("⚙️ Systeem Status", callback_data="nav_status")
        ]
    ])


def get_marleen_menu_keyboard() -> InlineKeyboardMarkup:
    """Builds the MarleenKookt sub-menu."""
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("📋 Bekijk Menu & Kies", callback_data="show_menu_0"),
            InlineKeyboardButton("🔍 Status Bestelling", callback_data="marleen_check_status")
        ],
        [
            InlineKeyboardButton("⏰ Herinnering Instellen", callback_data="marleen_settings_reminder"),
            InlineKeyboardButton("🏠 Hoofdmenu", callback_data="nav_main_menu")
        ]
    ])


def get_reminder_settings_keyboard(current_day: str) -> InlineKeyboardMarkup:
    """Builds inline keyboard for setting the weekly reminder day."""
    days = [
        ("mon", "Maandag"),
        ("tue", "Dinsdag"),
        ("wed", "Woensdag"),
        ("thu", "Donderdag"),
        ("fri", "Vrijdag"),
        ("sat", "Zaterdag"),
        ("sun", "Zondag")
    ]
    buttons = []
    row = []
    for code, name in days:
        is_active = code == current_day.lower()[:3]
        label = f"✅ {name}" if is_active else name
        row.append(InlineKeyboardButton(label, callback_data=f"set_rem_day_{code}"))
        if len(row) == 2:
            buttons.append(row)
            row = []
    if row:
        buttons.append(row)

    buttons.append([
        InlineKeyboardButton("🔙 Terug naar MarleenKookt", callback_data="nav_marleen"),
        InlineKeyboardButton("🏠 Hoofdmenu", callback_data="nav_main_menu")
    ])
    return InlineKeyboardMarkup(buttons)


def build_menu_keyboard(weeks: List[Dict], current_week_idx: int, selected_dishes: Set[int]) -> InlineKeyboardMarkup:
    """Builds inline keyboard for week switching and dish selection (1 dish per button and row)."""
    buttons = []

    # Week tabs row
    week_row = []
    for w in weeks:
        w_idx = w["week_index"]
        label = w["label"].split("\n")[0].strip()
        label_short = re.sub(r'\s+(Nog|Al|Bezorgd|Bevestigd|Gekozen|Bestellen).*$', '', label, flags=re.I).strip()
        prefix = "🔘 " if w_idx == current_week_idx else ""
        week_row.append(InlineKeyboardButton(f"{prefix}{label_short}", callback_data=f"menu_week_{w_idx}"))
    if week_row:
        buttons.append(week_row)

    # Dish selection buttons: exactly 1 dish per button and row
    current_week = next((w for w in weeks if w["week_index"] == current_week_idx), weeks[0] if weeks else None)
    if current_week:
        dishes = current_week.get("dishes", [])
        main_dishes = [d for d in dishes if not d.get("is_extra")]
        extra_dishes = [d for d in dishes if d.get("is_extra")]

        def create_dish_button(d: Dict) -> InlineKeyboardButton:
            idx = d["index"]
            raw_title = d.get("title", f"Gerecht {idx}")
            clean_title = " ".join(raw_title.split())
            is_sel = idx in selected_dishes
            is_spicy = bool(d.get("is_spicy") or is_dish_spicy(d))
            spicy_str = " 🌶️" if is_spicy else ""
            cat_name, cat_icon, short_label, is_extra = get_dish_category_info(d)

            prefix = f"{cat_icon} [{short_label}] " if is_extra else ""
            max_title_len = 25 if (is_spicy and is_extra) else (28 if is_extra else (34 if is_spicy else 38))
            display_title = clean_title if len(clean_title) <= max_title_len else clean_title[:max_title_len - 1].rstrip() + "…"

            check = "✅ " if is_sel else "⬜ "
            btn_text = f"{check}{prefix}{display_title}{spicy_str}"
            return InlineKeyboardButton(btn_text, callback_data=f"toggle_{current_week_idx}_{idx}")

        if main_dishes and extra_dishes:
            for d in main_dishes:
                buttons.append([create_dish_button(d)])
            buttons.append([InlineKeyboardButton("─── ✨ Extra's & Kinderen ───", callback_data="noop")])
            for d in extra_dishes:
                buttons.append([create_dish_button(d)])
        else:
            for d in dishes:
                buttons.append([create_dish_button(d)])

    # Action rows: Confirm button on its own full-width row
    sel_count = len(selected_dishes)
    save_text = f"💾 Opslaan op MarleenKookt ({sel_count} gekozen)" if sel_count > 0 else "💾 Kies gerechten hierboven"
    buttons.append([InlineKeyboardButton(save_text, callback_data=f"save_{current_week_idx}")])
    buttons.append([
        InlineKeyboardButton("🔄 Herladen", callback_data=f"reload_menu_{current_week_idx}"),
        InlineKeyboardButton("🔙 Terug", callback_data="nav_marleen")
    ])
    buttons.append([InlineKeyboardButton("🏠 Hoofdmenu", callback_data="nav_main_menu")])

    return InlineKeyboardMarkup(buttons)


# ==========================================
# COMMAND & BUTTON HANDLERS
# ==========================================

async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Responds with greeting, main menu, and activates the persistent bottom keyboard."""
    user = update.effective_user
    is_admin = str(user.id) == str(ADMIN_USER_ID)
    admin_tag = " 👑" if is_admin else ""

    text = (
        f"🏠 *Welkom bij AartvanderNeerbot*{admin_tag}!\n\n"
        f"Hoi {user.first_name}! Ik ben de centrale assistent voor jullie huishouden.\n\n"
        f"Gebruik de **menuknoppen onderaan je scherm** of kies een taak hieronder:"
    )
    # Send message with persistent reply keyboard and inline menu
    await update.message.reply_text(
        text,
        reply_markup=get_persistent_reply_keyboard(),
        parse_mode="Markdown"
    )
    await update.message.reply_text(
        "Kies een taak om direct te starten:",
        reply_markup=get_main_menu_keyboard(),
        parse_mode="Markdown"
    )


async def text_button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handles taps on the bottom persistent reply keyboard buttons."""
    text = (update.message.text or "").strip().lower()

    if "marleen" in text:
        await marleen_command(update, context)
    elif "afvalpas" in text or "afval" in text or "saldo" in text or "pas" in text or "kliko" in text:
        await afvalpas_command(update, context)
    elif "home assistant" in text or "homeassistant" in text or "hass" in text:
        await hass_command(update, context)
    elif "hoofdmenu" in text or text in ("menu", "start", "home"):
        await start_command(update, context)


# --- AFVALPAS COMMANDS ---

async def afvalpas_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Opens Afvalpas dashboard with live balance and top-up option."""
    status_msg = await update.message.reply_text("🔄 _Saldo ophalen bij Kliko..._", parse_mode="Markdown")
    text, keyboard = await afvalpas.get_dashboard_view()
    await status_msg.edit_text(text, reply_markup=keyboard, parse_mode="Markdown")


# --- HOME ASSISTANT COMMANDS ---

async def hass_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Opens Home Assistant dashboard."""
    text, keyboard = await hass.get_dashboard_view()
    await update.message.reply_text(text, reply_markup=keyboard, parse_mode="Markdown")


async def lichten_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Direct shortcut to view and toggle lights."""
    text, keyboard = await hass.get_domain_view("light")
    await update.message.reply_text(text, reply_markup=keyboard, parse_mode="Markdown")


async def schakelaars_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Direct shortcut to view and toggle switches."""
    text, keyboard = await hass.get_domain_view("switch")
    await update.message.reply_text(text, reply_markup=keyboard, parse_mode="Markdown")


# --- MARLEENKOOKT COMMANDS ---

async def marleen_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Opens MarleenKookt sub-menu."""
    text = (
        "🍲 *MarleenKookt Menu*\n\n"
        "Wat wil je doen voor MarleenKookt?\n\n"
        "• Bekijk het menu van de komende weken\n"
        "• Selecteer direct jullie maaltijden\n"
        "• Controleer of er al gekozen is"
    )
    await update.message.reply_text(text, reply_markup=get_marleen_menu_keyboard(), parse_mode="Markdown")


async def menu_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Displays the menu for available weeks with interactive selection."""
    chat_id = update.effective_chat.id
    wait_msg = await update.message.reply_text(
        "⏳ *We halen informatie op bij MarleenKookt, een ogenblik geduld alstublieft...*",
        parse_mode="Markdown"
    )

    menus = await checker.get_all_menus()
    if "error" in menus or not menus.get("weeks"):
        await wait_msg.edit_text(f"❌ Kon het menu niet ophalen: {menus.get('error', 'Onbekende fout')}")
        return

    cached_menus["data"] = menus["weeks"]
    cached_menus["timestamp"] = time.time()

    current_week_idx = 0
    current_week = menus["weeks"][0]
    initial_selected = {d["index"] for d in current_week.get("dishes", []) if d.get("is_selected")}

    user_state = active_selections.setdefault(chat_id, {"week_index": current_week_idx, "weeks": {}})
    user_state["week_index"] = current_week_idx
    selections_by_week = user_state.setdefault("weeks", {})
    selections_by_week[current_week_idx] = set(initial_selected)
    user_state["selected"] = selections_by_week[current_week_idx]

    menu_text = notifier.format_menu_text(current_week, selected_indices=initial_selected)
    keyboard = build_menu_keyboard(menus["weeks"], current_week_idx, initial_selected)

    try:
        await wait_msg.edit_text(menu_text, reply_markup=keyboard, parse_mode="Markdown")
    except Exception as e:
        logger.warning(f"Failed to send menu with Markdown: {e}")
        await wait_msg.edit_text(menu_text.replace("*", "").replace("_", ""), reply_markup=keyboard)


async def kies_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Direct selection command: /kies 1, 2, 4"""
    chat_id = update.effective_chat.id
    raw_args = " ".join(context.args)

    if not raw_args:
        await update.message.reply_text(
            "💡 *Gebruik van /kies:*\n\n"
            "Typ de nummers van de gerechten die je wilt kiezen:\n"
            "👉 `/kies 1, 2, 4`\n\n"
            "Of voor week 2:\n"
            "👉 `/kies week 2: 1, 3, 5`\n\n"
            "_Tip: Typ /maaltijden om alle gerechtnummers te zien!_",
            parse_mode="Markdown"
        )
        return

    week_idx = 0
    week_match = re.search(r'week\s*(\d+)', raw_args, re.IGNORECASE)
    if week_match:
        week_idx = max(0, int(week_match.group(1)) - 1)

    cleaned_args = re.sub(r'week\s*\d+[:\s]*', '', raw_args, flags=re.IGNORECASE)
    numbers = [int(n) for n in re.findall(r'\b\d+\b', cleaned_args)]

    if not numbers:
        await update.message.reply_text("❌ Geen geldige nummers gevonden. Typ bijv: `/kies 1, 2, 4`", parse_mode="Markdown")
        return

    # Ensure menu cache is fresh
    if not is_menu_cache_valid():
        fresh = await checker.get_all_menus()
        if "weeks" in fresh:
            cached_menus["data"] = fresh["weeks"]
            cached_menus["timestamp"] = time.time()

    weeks = cached_menus.get("data", [])
    target_label = None
    if weeks and week_idx < len(weeks):
        target_label = weeks[week_idx].get("label")

    display_week = target_label.splitlines()[0].strip() if target_label else f"week {week_idx + 1}"
    status_msg = await update.message.reply_text(
        f"⏳ Bezig met inloggen en selecteren van gerechten `{numbers}` voor {display_week}..."
    )

    success, msg, titles = await checker.select_and_save_meals(numbers, week_index=week_idx, target_label=target_label)

    if success:
        weeks = cached_menus.get("data")
        if weeks and week_idx < len(weeks):
            for d in weeks[week_idx].get("dishes", []):
                d["is_selected"] = d.get("index") in numbers
        if chat_id in active_selections:
            active_selections[chat_id].setdefault("weeks", {})[week_idx] = set(numbers)
            if active_selections[chat_id].get("week_index") == week_idx:
                active_selections[chat_id]["selected"] = set(numbers)

        # Record confirmed delivery so evening check won't alert
        current_label = (weeks[week_idx].get("label", "") if (weeks and week_idx < len(weeks)) else f"Week {week_idx + 1}").split("\n")[0].strip()
        scheduler.record_confirmed_delivery({"date": current_label, "details": f"{len(numbers)} maaltijden gekozen"})
        scheduler.meals_confirmed_today = True

        curr_dishes = {d["index"]: d for d in weeks[week_idx].get("dishes", [])} if (weeks and week_idx < len(weeks)) else {}
        dishes_lines = []
        for t_idx, t in enumerate(titles):
            matched_dish = None
            if t_idx < len(numbers) and numbers[t_idx] in curr_dishes:
                matched_dish = curr_dishes[numbers[t_idx]]
            elif curr_dishes:
                matched_dish = next((d for d in curr_dishes.values() if d.get("title") == t), None)

            dish_spicy = is_dish_spicy(matched_dish or t)
            spicy_str = " 🌶️" if dish_spicy else ""
            if matched_dish and matched_dish.get("is_extra"):
                cat_name, cat_icon, _, _ = get_dish_category_info(matched_dish)
                cat_str = f" _({cat_icon} {cat_name})_"
            else:
                cat_str = ""
            dishes_lines.append(f"• *{t}*{spicy_str}{cat_str}")
        dishes_str = "\n".join(dishes_lines)
        text = (
            f"🎉 *Gelukt! Maaltijden zijn opgeslagen bij MarleenKookt!*\n\n"
            f"Gekozen gerechten:\n{dishes_str}\n\n"
            f"✅ {msg}"
        )
        await status_msg.edit_text(text, parse_mode="Markdown")
        await notifier.send_photo(
            checker.screenshot_path,
            caption="📸 Bevestigingsscherm van MarleenKookt",
            chat_id=str(chat_id)
        )
    else:
        await status_msg.edit_text(f"❌ *Niet gelukt:* {msg}\n\nBekijk eventueel /maaltijden om de juiste nummers te zien.", parse_mode="Markdown")


async def status_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Performs an on-demand check on MarleenKookt."""
    status_msg = await update.message.reply_text("⏳ Bezig met controleren van MarleenKookt...")
    is_selected, reason, info = await checker.check_meals_selected()

    # If not definitively True, double check via get_all_menus
    if is_selected is not True:
        try:
            menus = await checker.get_all_menus()
            for w in menus.get("weeks", []):
                w_label_lower = w.get("label", "").lower()
                if "bezorgd" in w_label_lower:
                    continue
                w_dishes = [d for d in w.get("dishes", []) if d.get("is_selected") or (d.get("quantity", 0) > 0)]
                if len(w_dishes) > 0 or w.get("is_week_selected"):
                    is_selected = True
                    w_label = w.get("label", "").split("\n")[0].strip()
                    dish_count = len(w_dishes)
                    count_str = f" ({dish_count} maaltijden)" if dish_count > 0 else ""
                    reason = f"Gekozen maaltijden gevonden voor {w_label}{count_str}."
                    if not info:
                        info = {"date": w_label}
                    elif not info.get("date"):
                        info["date"] = w_label
                    break
        except Exception as e:
            logger.error(f"Error double-checking menu during status_command: {e}")

    order_url = info.get("order_url", "https://app.marleenkookt.nl/bestellen") if info else "https://app.marleenkookt.nl/bestellen"
    date_info = f"\n📅 *Levering:* {info['date']} ({info.get('details', '')})" if info and info.get('date') else ""

    if is_selected is True:
        if info and info.get("date"):
            scheduler.record_confirmed_delivery(info)
        text = f"✅ *Status: Gekozen!*\n\n{reason}{date_info}\n\n_Wil je iets aanpassen? Typ /maaltijden._"
    elif is_selected is False:
        text = (
            f"⚠️ *Status: Nog NIET gekozen!*\n\n{reason}{date_info}\n\n"
            f"👉 Bekijk direct de maaltijden met `/maaltijden` of kies via `/kies [nummers]`!\n"
            f"Of ga naar [MarleenKookt site]({order_url})"
        )
    else:
        text = f"❓ *Status kon niet worden bepaald:*\n\n{reason}"

    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("📋 Bekijk Menu", callback_data="show_menu_0")],
        [InlineKeyboardButton("🏠 Hoofdmenu", callback_data="nav_main_menu")]
    ])
    await status_msg.edit_text(text, reply_markup=keyboard, parse_mode="Markdown")


async def screenshot_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Sends the last debug screenshot."""
    if not await notifier.send_photo(
        checker.screenshot_path,
        caption="📸 Meest recente screenshot van MarleenKookt",
        chat_id=str(update.effective_chat.id)
    ):
        await update.message.reply_text("Geen recente screenshot gevonden.")


async def remind_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Manually triggers the morning check and sends the reminder or chosen overview."""
    status_msg = await update.message.reply_text("⏳ Bezig met controleren en verzenden van MarleenKookt update...")
    await scheduler.morning_job(chat_id=str(update.effective_chat.id))
    try:
        await status_msg.delete()
    except Exception:
        pass


async def chatid_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Displays Chat ID."""
    chat = update.effective_chat
    await update.message.reply_text(f"🏷️ Chat ID: `{chat.id}`", parse_mode="Markdown")


async def test_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Combines all notification previews into one single test flow."""
    target_id = str(update.effective_chat.id)
    args = context.args or []
    if args and args[0].lower() in ("afval", "pas", "saldo"):
        await update.message.reply_text("🧪 *Test Afvalpas waarschuwingsbericht...*", parse_mode="Markdown")
        await notifier.send_afvalpas_low_balance_alert(
            balance_str="2 tikken",
            balance_val=2.0,
            min_tikken=afvalpas.min_tikken,
            card_number=afvalpas.card_number or "12345678",
            municipality=afvalpas.municipality,
            chat_id=target_id
        )
        return

    sample_info = {
        "date": "zondag 22 november",
        "details": "3 maaltijden gekozen · 19:00-20:00 · Bevestigd",
        "order_url": "https://app.marleenkookt.nl/bestellen"
    }
    sample_chosen = [
        {
            "title": "Sweet Potato Cardamom Stew",
            "quantity": 2,
            "is_spicy": True,
            "is_extra": False,
            "category": "Hoofdgerecht"
        },
        {
            "title": "Groen(t)e Mac n Cheese",
            "quantity": 1,
            "is_spicy": False,
            "is_extra": True,
            "category": "Kindergerecht"
        }
    ]

    await update.message.reply_text("🧪 *Start test van herinneringsberichten...*", parse_mode="Markdown")
    await notifier.send_morning_reminder(chat_id=target_id, info=sample_info)
    await asyncio.sleep(1)
    await notifier.send_already_selected_confirmation(
        chat_id=target_id,
        info=sample_info,
        chosen_dishes=sample_chosen
    )
    await asyncio.sleep(1)
    await notifier.send_evening_escalation(chat_id=target_id, info=sample_info)
    await asyncio.sleep(1)
    await notifier.send_afvalpas_low_balance_alert(
        balance_str="2 tikken",
        balance_val=2.0,
        min_tikken=afvalpas.min_tikken,
        card_number=afvalpas.card_number or "12345678",
        municipality=afvalpas.municipality,
        chat_id=target_id
    )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Displays a complete overview of all available commands in the bot."""
    help_text = (
        "🤖 *AartvanderNeerbot — Overzicht van Commando's*\n\n"
        "Hieronder vind je alle beschikbare `/` functies:\n\n"
        "🏠 *Algemeen & Navigatie:*\n"
        "• `/start` of `/menu` — Open het hoofdmenu en activeer de menuknoppen\n"
        "• `/help` — Toon dit overzicht met alle functies\n"
        "• `/chatid` — Toon het Chat ID van deze groep/chat\n"
        "• `/test` — Test alle herinneringsberichten (preview)\n\n"
        "🗑️ *Afvalpas (Mijn Kliko):*\n"
        "• `/afvalpas` of `/saldo` — Bekijk het actuele saldo en aantal tikken op de afvalpas\n"
        "• `/pas` — Snelle weergave van saldo en directe opwaardeerknop\n\n"
        "🍲 *MarleenKookt:*\n"
        "• `/marleen` — Open het MarleenKookt dashboard\n"
        "• `/maaltijden` — Bekijk het menu van de komende weken\n"
        "• `/kies 1, 2, 4` — Selecteer en bewaar maaltijden direct (bijv. `/kies 1, 2, 4` of `/kies week 2: 1, 3, 5`)\n"
        "• `/status` — Controleer live of de maaltijden voor de eerstvolgende box al gekozen zijn\n"
        "• `/remind` — Stuur handmatig direct de herinnering naar deze chat\n"
        "• `/screenshot` — Bekijk de meest recente schermafbeelding van de site\n\n"
        "💡 _Tip: Je kunt ook altijd de vaste menuknoppen onderin je scherm gebruiken!_"
    )
    await update.message.reply_text(help_text, parse_mode="Markdown")


# ==========================================
# CALLBACK QUERY ROUTER
# ==========================================

async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Central interactive button handler."""
    query = update.callback_query
    await query.answer()

    data = query.data
    chat_id = update.effective_chat.id
    user = update.effective_user

    if data == "noop":
        return

    # --- NAVIGATION ---
    if data == "nav_main_menu":
        text = (
            "🏠 *Hoofdmenu AartvanderNeerbot*\n\n"
            "Kies een taak om te starten:"
        )
        await query.edit_message_text(text, reply_markup=get_main_menu_keyboard(), parse_mode="Markdown")
        return

    if data == "nav_marleen":
        text = (
            "🍲 *MarleenKookt Menu*\n\n"
            "Wat wil je doen voor MarleenKookt?\n\n"
            "• Bekijk het weekmenu en selecteer gerechten\n"
            "• Controleer of er al gekozen is\n"
            "• Bekijk een schermafbeelding van de site"
        )
        await query.edit_message_text(text, reply_markup=get_marleen_menu_keyboard(), parse_mode="Markdown")
        return

    if data == "nav_afvalpas":
        text, keyboard = await afvalpas.get_dashboard_view()
        await query.edit_message_text(text, reply_markup=keyboard, parse_mode="Markdown")
        return

    if data == "nav_hass":
        text, keyboard = await hass.get_dashboard_view()
        await query.edit_message_text(text, reply_markup=keyboard, parse_mode="Markdown")
        return

    if data == "nav_status":
        if afvalpas.is_configured():
            afval_ok, _, afval_str, _ = await afvalpas.get_balance()
            afval_status = f"🟢 Actief ({afval_str})" if afval_ok else "⚠️ Verbindingsfout"
        else:
            afval_status = "⚪ Niet geconfigureerd"

        ha_ok, ha_status = await hass.check_connection() if hass.is_configured() else (False, "Niet geconfigureerd")
        text = (
            "⚙️ *Systeem Status*\n\n"
            f"🤖 *Bot:* Online en actief\n"
            f"🍲 *MarleenKookt:* Inloggegevens aanwezig\n"
            f"🗑️ *Afvalpas:* {afval_status}\n\n"
            f"📌 *Chat ID:* `{chat_id}`\n"
            f"👤 *Jouw User ID:* `{user.id}`"
        )
        keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("🏠 Hoofdmenu", callback_data="nav_main_menu")]
        ])
        await query.edit_message_text(text, reply_markup=keyboard, parse_mode="Markdown")
        return

    # --- AFVALPAS ACTIONS ---
    if data == "afvalpas_refresh":
        await query.answer("🔄 Saldo verversen...")
        text, keyboard = await afvalpas.get_dashboard_view()
        await query.edit_message_text(text, reply_markup=keyboard, parse_mode="Markdown")
        return

    if data == "afvalpas_mutations":
        await query.answer("📜 Mutaties ophalen...")
        text, keyboard = await afvalpas.get_mutations_view()
        await query.edit_message_text(text, reply_markup=keyboard, parse_mode="Markdown")
        return

    # --- HOME ASSISTANT ACTIONS ---
    if data == "hass_nav_main":
        text, keyboard = await hass.get_dashboard_view()
        await query.edit_message_text(text, reply_markup=keyboard, parse_mode="Markdown")
        return

    if data.startswith("hass_list_"):
        domain = data.split("_")[-1]
        text, keyboard = await hass.get_domain_view(domain)
        await query.edit_message_text(text, reply_markup=keyboard, parse_mode="Markdown")
        return

    if data.startswith("hass_toggle_"):
        entity_id = data.replace("hass_toggle_", "")
        success, msg = await hass.toggle_entity(entity_id)
        await query.answer(msg, show_alert=not success)
        # Refresh the domain view
        domain = entity_id.split(".")[0]
        text, keyboard = await hass.get_domain_view(domain)
        await query.edit_message_text(text, reply_markup=keyboard, parse_mode="Markdown")
        return

    if data.startswith("hass_scene_"):
        scene_id = data.replace("hass_scene_", "")
        success, msg = await hass.activate_scene(scene_id)
        await query.answer(f"Scène geactiveerd: {scene_id}", show_alert=False)
        return

    # --- MARLEENKOOKT ACTIONS ---
    if data == "marleen_check_status":
        await query.edit_message_text("⏳ Bezig met controleren van MarleenKookt...")
        is_selected, reason, info = await checker.check_meals_selected()

        # If not definitively True, double check via get_all_menus
        if is_selected is not True:
            try:
                menus = await checker.get_all_menus()
                for w in menus.get("weeks", []):
                    w_label_lower = w.get("label", "").lower()
                    if "bezorgd" in w_label_lower:
                        continue
                    w_dishes = [d for d in w.get("dishes", []) if d.get("is_selected") or (d.get("quantity", 0) > 0)]
                    if len(w_dishes) > 0 or w.get("is_week_selected"):
                        is_selected = True
                        w_label = w.get("label", "").split("\n")[0].strip()
                        dish_count = len(w_dishes)
                        count_str = f" ({dish_count} maaltijden)" if dish_count > 0 else ""
                        reason = f"Gekozen maaltijden gevonden voor {w_label}{count_str}."
                        if not info:
                            info = {"date": w_label}
                        elif not info.get("date"):
                            info["date"] = w_label
                        break
            except Exception as e:
                logger.error(f"Error double-checking menu during marleen_check_status: {e}")

        date_info = f"\n📅 *Levering:* {info['date']} ({info.get('details', '')})" if info and info.get('date') else ""
        if is_selected is True:
            if info and info.get("date"):
                scheduler.record_confirmed_delivery(info)
            text = f"✅ *Status: Gekozen!*\n\n{reason}{date_info}"
        elif is_selected is False:
            text = f"⚠️ *Status: Nog NIET gekozen!*\n\n{reason}{date_info}"
        else:
            text = f"❓ *Status kon niet worden bepaald:*\n\n{reason}"
        keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("📋 Bekijk Menu", callback_data="show_menu_0")],
            [InlineKeyboardButton("🔙 Terug", callback_data="nav_marleen")]
        ])
        await query.edit_message_text(text, reply_markup=keyboard, parse_mode="Markdown")
        return

    if data == "marleen_settings_reminder":
        cur_day = scheduler.get_reminder_day()
        cur_name = scheduler.get_reminder_day_name()
        text = (
            f"⏰ *Herinnering Instellen voor MarleenKookt*\n\n"
            f"Huidige herinneringsdag: *{cur_name}*\n"
            f"• Ochtendherinnering: `{MORNING_REMINDER_TIME}`\n"
            f"• Avond-escalatie: `{EVENING_REMINDER_TIME}`\n\n"
            f"Kies hieronder op welke dag je de wekelijkse herinnering wilt ontvangen:"
        )
        await query.edit_message_text(
            text,
            reply_markup=get_reminder_settings_keyboard(cur_day),
            parse_mode="Markdown"
        )
        return

    if data.startswith("set_rem_day_"):
        new_day_code = data.replace("set_rem_day_", "")
        new_day_name = scheduler.set_reminder_day(new_day_code)
        await query.answer(f"Herinnering ingesteld op {new_day_name}!", show_alert=True)
        text = (
            f"✅ *Herinneringsdag Aangepast!*\n\n"
            f"Jullie ontvangen de herinnering voortaan op *{new_day_name}*:\n"
            f"• Ochtendherinnering: `{MORNING_REMINDER_TIME}`\n"
            f"• Avond-escalatie (deadline): `{EVENING_REMINDER_TIME}`\n\n"
            f"Kies eventueel een andere dag of ga terug:"
        )
        await query.edit_message_text(
            text,
            reply_markup=get_reminder_settings_keyboard(new_day_code),
            parse_mode="Markdown"
        )
        return

    if data == "marleen_get_screenshot":
        await notifier.send_photo(checker.screenshot_path, caption="📸 Screenshot van MarleenKookt", chat_id=str(chat_id))
        return

    # Week switching / dish menu
    user_state = active_selections.setdefault(chat_id, {"week_index": 0, "weeks": {}})
    selections_by_week = user_state.setdefault("weeks", {})

    if data.startswith("show_menu_") or data.startswith("menu_week_") or data.startswith("reload_menu_"):
        w_idx = int(data.split("_")[-1])
        user_state["week_index"] = w_idx

        weeks = cached_menus.get("data")
        if not is_menu_cache_valid() or data.startswith("reload_menu_"):
            await query.edit_message_text(
                "⏳ *We halen informatie op bij MarleenKookt, een ogenblik geduld alstublieft...*",
                parse_mode="Markdown"
            )
            fresh = await checker.get_all_menus()
            if "weeks" in fresh:
                weeks = fresh["weeks"]
                cached_menus["data"] = weeks
                cached_menus["timestamp"] = time.time()
            else:
                await query.edit_message_text(f"❌ Kon het menu niet ophalen: {fresh.get('error', 'Onbekende fout')}")
                return

        current_week = next((w for w in weeks if w["week_index"] == w_idx), weeks[0])
        initial_selected = {d["index"] for d in current_week.get("dishes", []) if d.get("is_selected")}

        # If reloading or not yet set for this week, initialize from scraped status
        if data.startswith("reload_menu_") or w_idx not in selections_by_week:
            selections_by_week[w_idx] = set(initial_selected)

        selected_dishes = selections_by_week[w_idx]
        user_state["selected"] = selected_dishes

        menu_text = notifier.format_menu_text(current_week, selected_indices=selected_dishes)
        keyboard = build_menu_keyboard(weeks, w_idx, selected_dishes)

        try:
            await query.edit_message_text(menu_text, reply_markup=keyboard, parse_mode="Markdown")
        except Exception as e:
            if "Message is not modified" not in str(e):
                logger.warning(f"Failed to edit message with Markdown: {e}")
                await query.edit_message_text(menu_text.replace("*", "").replace("_", ""), reply_markup=keyboard)
        return

    if data.startswith("toggle_"):
        parts = data.split("_")
        w_idx = int(parts[1])
        dish_idx = int(parts[2])

        weeks = cached_menus.get("data")
        if not is_menu_cache_valid():
            await query.edit_message_text(
                "⏳ *We halen informatie op bij MarleenKookt, een ogenblik geduld alstublieft...*",
                parse_mode="Markdown"
            )
            fresh = await checker.get_all_menus()
            if "weeks" in fresh:
                weeks = fresh["weeks"]
                cached_menus["data"] = weeks
                cached_menus["timestamp"] = time.time()
            else:
                await query.answer("❌ Menu kon niet worden geladen. Probeer /maaltijden opnieuw.", show_alert=True)
                return

        current_week = next((w for w in weeks if w["week_index"] == w_idx), weeks[0])
        user_state["week_index"] = w_idx

        # Ensure selections set exists for this week
        if w_idx not in selections_by_week:
            initial_selected = {d["index"] for d in current_week.get("dishes", []) if d.get("is_selected")}
            selections_by_week[w_idx] = set(initial_selected)

        selected_dishes = selections_by_week[w_idx]

        if dish_idx in selected_dishes:
            selected_dishes.remove(dish_idx)
        else:
            selected_dishes.add(dish_idx)

        user_state["selected"] = selected_dishes

        menu_text = notifier.format_menu_text(current_week, selected_indices=selected_dishes)
        keyboard = build_menu_keyboard(weeks, w_idx, selected_dishes)

        try:
            await query.edit_message_text(menu_text, reply_markup=keyboard, parse_mode="Markdown")
        except Exception as e:
            if "Message is not modified" not in str(e):
                logger.warning(f"Failed to edit message with Markdown: {e}")
                await query.edit_message_text(menu_text.replace("*", "").replace("_", ""), reply_markup=keyboard)
        return

    if data.startswith("save_"):
        w_idx = int(data.split("_")[-1])

        weeks = cached_menus.get("data")
        if not is_menu_cache_valid():
            fresh = await checker.get_all_menus()
            if "weeks" in fresh:
                weeks = fresh["weeks"]
                cached_menus["data"] = fresh["weeks"]
                cached_menus["timestamp"] = time.time()
            else:
                await query.answer("❌ Menu kon niet worden geladen.", show_alert=True)
                return

        selected_dishes = selections_by_week.get(w_idx, user_state.get("selected", set()))
        selected_indices = sorted(list(selected_dishes))

        if not selected_indices:
            await query.answer("Kies eerst minimaal 1 gerecht door op de nummers te tikken!", show_alert=True)
            return

        current_week = next((w for w in weeks if w["week_index"] == w_idx), weeks[0])
        week_label = current_week.get("label", f"Week {w_idx + 1}")

        await query.edit_message_text(
            f"⏳ *Bezig met opslaan van gerechten {selected_indices} voor {week_label}...*\n"
            f"MarleenKookt wordt geopend...",
            parse_mode="Markdown"
        )

        success, msg, titles = await checker.select_and_save_meals(
            selected_indices,
            week_index=w_idx,
            target_label=week_label
        )

        if success:
            # Update cache so newly saved meals are reflected as selected
            if weeks and w_idx < len(weeks):
                for d in current_week.get("dishes", []):
                    d["is_selected"] = d.get("index") in selected_dishes

            # Record confirmed delivery so evening check won't alert
            scheduler.record_confirmed_delivery({"date": week_label.split("\n")[0].strip(), "details": f"{len(selected_indices)} maaltijden gekozen"})
            scheduler.meals_confirmed_today = True

            curr_dishes = {d["index"]: d for d in current_week.get("dishes", [])}
            dishes_lines = []
            for t_idx, t in enumerate(titles):
                matched_dish = None
                if t_idx < len(selected_indices) and selected_indices[t_idx] in curr_dishes:
                    matched_dish = curr_dishes[selected_indices[t_idx]]
                elif curr_dishes:
                    matched_dish = next((d for d in curr_dishes.values() if d.get("title") == t), None)

                dish_spicy = is_dish_spicy(matched_dish or t)
                spicy_str = " 🌶️" if dish_spicy else ""
                if matched_dish and matched_dish.get("is_extra"):
                    cat_name, cat_icon, _, _ = get_dish_category_info(matched_dish)
                    cat_str = f" _({cat_icon} {cat_name})_"
                else:
                    cat_str = ""
                dishes_lines.append(f"• *{t}*{spicy_str}{cat_str}")
            dishes_str = "\n".join(dishes_lines)
            result_text = (
                f"🎉 *Gelukt! Maaltijdkeuze is opgeslagen!*\n\n"
                f"📅 *{week_label}*\n"
                f"Gekozen gerechten:\n{dishes_str}\n\n"
                f"✅ {msg}"
            )
            await notifier.send_message(result_text, chat_id=str(chat_id))
            await notifier.send_photo(checker.screenshot_path, caption="📸 Bevestigingsscherm van MarleenKookt", chat_id=str(chat_id))
        else:
            await notifier.send_message(f"❌ *Opslaan mislukt:* {msg}", chat_id=str(chat_id))


# ==========================================
# MAIN ENTRYPOINT
# ==========================================

async def post_init(application: Application):
    """Sets up official Telegram blue menu button commands on startup."""
    try:
        await application.bot.set_my_commands([
            BotCommand("start", "🏠 Hoofdmenu"),
            BotCommand("afvalpas", "🗑️ Afvalpas Saldo"),
            BotCommand("marleen", "🍲 MarleenKookt Menu"),
            BotCommand("status", "🔍 Status controleren"),
            BotCommand("help", "ℹ️ Alle functies en uitleg")
        ])
        logger.info("Bot commands menu registered successfully.")
    except Exception as e:
        logger.warning(f"Could not register bot commands menu: {e}")


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Log errors caused by updates."""
    logger.error("Exception while handling an update:", exc_info=context.error)


async def main():
    if not TELEGRAM_BOT_TOKEN:
        logger.error("TELEGRAM_BOT_TOKEN is empty! Please check your configuration.")
        return

    logger.info("Initializing Telegram bot application...")
    application = (
        Application.builder()
        .token(TELEGRAM_BOT_TOKEN)
        .post_init(post_init)
        .build()
    )

    # Core & Navigation
    application.add_handler(CommandHandler("start", start_command))
    application.add_handler(CommandHandler("menu", start_command))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(CommandHandler("chatid", chatid_command))
    application.add_handler(CommandHandler("test", test_command))

    # Afvalpas (Mijn Kliko)
    application.add_handler(CommandHandler("afvalpas", afvalpas_command))
    application.add_handler(CommandHandler("saldo", afvalpas_command))
    application.add_handler(CommandHandler("pas", afvalpas_command))

    # Home Assistant (legacy / optioneel)
    application.add_handler(CommandHandler("hass", hass_command))
    application.add_handler(CommandHandler("ha", hass_command))
    application.add_handler(CommandHandler("lichten", lichten_command))
    application.add_handler(CommandHandler("schakelaars", schakelaars_command))

    # MarleenKookt
    application.add_handler(CommandHandler("marleen", marleen_command))
    application.add_handler(CommandHandler("maaltijden", menu_command))
    application.add_handler(CommandHandler("kies", kies_command))
    application.add_handler(CommandHandler("status", status_command))
    application.add_handler(CommandHandler("remind", remind_command))
    application.add_handler(CommandHandler("screenshot", screenshot_command))

    # Bottom Persistent Menu Button Handler (when user taps buttons on their keyboard)
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_button_handler))

    # Unified Callback Query Handler
    application.add_handler(CallbackQueryHandler(callback_handler))

    # Error handler
    application.add_error_handler(error_handler)

    # Start APScheduler
    scheduler.start()

    logger.info("Starting bot polling...")
    async with application:
        await application.start()
        await application.updater.start_polling(drop_pending_updates=True)
        logger.info("AartvanderNeerbot is active and ready!")

        while True:
            await asyncio.sleep(3600)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Bot stopped.")
