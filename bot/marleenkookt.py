import asyncio
import logging
import os
import re
from typing import Tuple, Optional, Dict, Any, List
from playwright.async_api import async_playwright, TimeoutError as PlaywrightTimeoutError
from bot.config import MARLEENKOOKT_EMAIL, MARLEENKOOKT_PASSWORD, DATA_DIR

logger = logging.getLogger(__name__)

SPICY_PATTERNS = [
    # Explicit spicy indicators (including light spicy and outspoken dishes)
    r'\b(licht[- ]?)?pittig(e)?\b',
    r'\b(extra\s+)?pittig(e)?\b',
    r'\bspicy\b',
    r'\barrab+iata\b',
    r'\buitgesproken\b',

    # Specific hot peppers (excluding generic black/white pepper)
    r'\b(rode|groene|chili|rawit|cayenne|spaanse)\s*peper(s|tje|tjes)?\b',
    r'\bpepertje(s)?\b',
    r'\bpeperoncino\b',
    r'\bpeperoncini\b',

    # Hot pepper varieties & chili derivatives
    r'\bchili(s|es)?\b',
    r'\bchilli\b',
    r'\bbonenchili\b',
    r'\bchilisaus\b',
    r'\bchilivlokken\b',
    r'\bchili\s*flakes\b',
    r'\bchilipasta\b',
    r'\bjalape[nñ]o(s)?\b',
    r'\bchipotle(s)?\b',
    r'\bhabanero(s)?\b',
    r'\bmadame\s*jeanette\b',
    r'\brawit(s)?\b',
    r'\bcayenne\b',
    r'\bcayennepeper\b',

    # Hot sauces, condiments, pastes
    r'\bpiri[- ]?piri\b',
    r'\bperi[- ]?peri\b',
    r'\bsambal(\s+\w+)?\b',
    r'\bsriracha\b',
    r'\bharissa\b',
    r'\bgochujang\b',
    r'\bwasabi\b',
    r'\bkimchi\b',
    r'\bpepesan\b',

    # Distinctly hot curry styles
    r'\b(rode|groene|red|green)\s+curry\b',
    r'\b(madras|vindaloo)\b',
    r'\bszechuan\b',
]

SPICY_REGEX = re.compile('|'.join(SPICY_PATTERNS), re.IGNORECASE)

CATEGORY_ICONS = {
    "hoofdgerecht": "🍲",
    "kindergerecht": "👶",
    "voorgerecht": "🥣",
    "toetje": "🍰",
    "maaltijdbowl": "🥗",
    "ontbijt": "🥐",
    "bijgerecht": "🥖",
    "tussendoor": "🍎",
    "drank": "🧃",
    "extra": "✨",
}

CATEGORY_LABELS = {
    "hoofdgerecht": "Hoofdgerecht",
    "kindergerecht": "Kindergerecht",
    "voorgerecht": "Voorgerecht",
    "toetje": "Toetje",
    "maaltijdbowl": "Maaltijdbowl",
    "ontbijt": "Ontbijt",
    "bijgerecht": "Bijgerecht",
    "tussendoor": "Tussendoortje",
    "drank": "Drank",
    "extra": "Extra",
}

CATEGORY_SHORT_LABELS = {
    "kindergerecht": "Kind",
    "voorgerecht": "Voor",
    "toetje": "Toetje",
    "maaltijdbowl": "Bowl",
    "ontbijt": "Ontbijt",
    "bijgerecht": "Bij",
    "tussendoor": "Snack",
    "drank": "Drank",
    "extra": "Extra",
}


def get_dish_category_info(dish: Any) -> Tuple[str, str, str, bool]:
    """
    Returns (category_name, icon, short_label, is_extra).
    Accepts dish Dict or category string.
    """
    if isinstance(dish, dict):
        cat = dish.get("category", "")
        is_extra = bool(dish.get("is_extra"))
    elif isinstance(dish, str):
        cat = dish
        is_extra = cat.lower() != "hoofdgerecht"
    else:
        cat = ""
        is_extra = False

    cat_lower = (cat or "").lower().strip()
    if not cat_lower:
        cat_lower = "extra" if is_extra else "hoofdgerecht"

    icon = CATEGORY_ICONS.get(cat_lower, "✨" if is_extra else "🍲")
    cat_label = CATEGORY_LABELS.get(cat_lower, cat if cat else ("Extra" if is_extra else "Hoofdgerecht"))
    short_label = CATEGORY_SHORT_LABELS.get(cat_lower, cat_label[:6])
    return cat_label, icon, short_label, is_extra


def is_dish_spicy(dish_or_title: Any) -> bool:
    """
    Detects whether a dish is spicy or contains spicy ingredients (for kid-friendliness).
    Accepts either a dish Dict (with 'title', 'tags', 'description', etc.) or a title string.
    """
    if isinstance(dish_or_title, str):
        return bool(SPICY_REGEX.search(dish_or_title))

    if not isinstance(dish_or_title, dict):
        return False

    if dish_or_title.get("has_spicy_icon"):
        return True

    if dish_or_title.get("is_spicy") is not None:
        return bool(dish_or_title.get("is_spicy"))

    title = dish_or_title.get("title", "")
    description = dish_or_title.get("description", "")
    raw_text = dish_or_title.get("raw_text", "")
    tags = dish_or_title.get("tags", [])

    combined = " ".join([title, description, raw_text, " ".join(tags)])
    return bool(SPICY_REGEX.search(combined))


class MarleenChecker:
    def __init__(self):
        self.data_dir = DATA_DIR
        os.makedirs(self.data_dir, exist_ok=True)
        self.screenshot_path = os.path.join(self.data_dir, "debug_screenshot.png")
        self.storage_state_path = os.path.join(self.data_dir, "marleen_state.json")

    async def _login_and_navigate(self, page, target_url: str = "https://app.marleenkookt.nl/bestellen"):
        """Helper to ensure logged in state and navigate to target URL."""
        # Try navigating directly to target URL first (uses existing session if available)
        logger.info(f"Navigating to {target_url}...")
        await page.goto(target_url, wait_until="domcontentloaded", timeout=25000)
        await page.wait_for_timeout(2000)

        # Handle cookie banner if visible
        try:
            cookie_btn = page.locator("#CybotCookiebotDialogBodyLevelButtonLevelOptinAllowAll, button:has-text('Sta Cookies toe')")
            if await cookie_btn.count() > 0 and await cookie_btn.first.is_visible():
                await cookie_btn.first.click()
                await page.wait_for_timeout(500)
        except Exception:
            pass

        # Check if redirected to login page or login form is present
        email_input = page.locator("input#email, input[type='email']")
        is_login = ("/login" in page.url) or (await email_input.count() > 0 and await email_input.first.is_visible())

        if is_login:
            if not MARLEENKOOKT_EMAIL or not MARLEENKOOKT_PASSWORD:
                logger.warning("MarleenKookt login required but credentials not configured.")
                return

            logger.info("Logging into MarleenKookt...")
            if await email_input.count() > 0 and await email_input.first.is_visible():
                await email_input.first.fill(MARLEENKOOKT_EMAIL)
            pw_input = page.locator("input#password, input[type='password']")
            if await pw_input.count() > 0:
                await pw_input.first.fill(MARLEENKOOKT_PASSWORD)
            submit_btn = page.locator("button[type='submit'], button:has-text('Inloggen')")
            if await submit_btn.count() > 0:
                await submit_btn.first.click()
                try:
                    await page.wait_for_url(lambda u: "/login" not in u, timeout=12000)
                except Exception:
                    await page.wait_for_timeout(4000)

            # Persist session state for fast future checks
            try:
                await page.context.storage_state(path=self.storage_state_path)
            except Exception as e:
                logger.debug(f"Could not save storage state: {e}")

        # Ensure we are on the exact requested target URL
        current_clean = page.url.split("?")[0].rstrip("/")
        target_clean = target_url.split("?")[0].rstrip("/")
        if current_clean != target_clean:
            logger.info(f"Navigating to target: {target_url} (currently on {page.url})")
            await page.goto(target_url, wait_until="domcontentloaded", timeout=25000)
            await page.wait_for_timeout(2500)

    async def check_meals_selected(self) -> Tuple[Optional[bool], str, Optional[Dict[str, Any]]]:
        """
        Logs into app.marleenkookt.nl and inspects upcoming meal deliveries.
        """
        if not MARLEENKOOKT_EMAIL or not MARLEENKOOKT_PASSWORD:
            logger.warning("MarleenKookt credentials not configured in environment variables.")
            return None, "Geen inloggegevens ingesteld in .env (MARLEENKOOKT_EMAIL / MARLEENKOOKT_PASSWORD).", None

        async with async_playwright() as p:
            browser = await p.chromium.launch(
                headless=True,
                args=["--no-sandbox", "--disable-setuid-sandbox", "--disable-dev-shm-usage"]
            )

            context_kwargs = {
                "viewport": {"width": 1280, "height": 900},
                "user_agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/124.0.0.0 Safari/537.36"
                )
            }
            if os.path.exists(self.storage_state_path):
                context_kwargs["storage_state"] = self.storage_state_path

            context = await browser.new_context(**context_kwargs)
            page = await context.new_page()

            try:
                await self._login_and_navigate(page, "https://app.marleenkookt.nl/")
                await page.screenshot(path=self.screenshot_path, full_page=True)

                # Extract all upcoming deliveries from the dashboard
                deliveries = await page.evaluate('''() => {
                    const results = [];
                    const dayRegex = /(maandag|dinsdag|woensdag|donderdag|vrijdag|zaterdag|zondag)\\s+\\d+/i;
                    const deliveryContextRegex = /(maaltijd|box|kiezen|gekozen|komt eraan|bezorg|bevestigd|wijzig|geselecteerd|opgeslagen|\\b\\d{1,2}:\\d{2}\\b)/i;
                    
                    // Look in cards, links, buttons, and sections
                    const elements = Array.from(document.querySelectorAll("button, a, div.relative, [class*='card'], article, section"));
                    
                    for (const el of elements) {
                        const text = el.innerText ? el.innerText.trim() : "";
                        const lines = text.split("\\n").map(l => l.trim()).filter(l => l.length > 0);
                        if (lines.length >= 2) {
                            const dateIndex = lines.findIndex(l => dayRegex.test(l));
                            if (dateIndex !== -1 && dateIndex <= 2) {
                                // Skip page greeting headers like "WOENSDAG 2 DECEMBER / Goedemorgen, Anne"
                                const detailsLines = lines.filter((_, idx) => idx !== dateIndex);
                                const detailsText = detailsLines.join(" · ");
                                if (!deliveryContextRegex.test(detailsText)) {
                                    continue;
                                }

                                const date = lines[dateIndex];
                                if (!results.some(r => r.date === date)) {
                                    const href = el.getAttribute("href") || (el.querySelector("a") ? el.querySelector("a").getAttribute("href") : null);
                                    results.push({
                                        date: date,
                                        details: detailsText,
                                        rawText: text,
                                        href: href
                                    });
                                }
                            }
                        }
                    }
                    return results;
                }''')

                if not deliveries:
                    logger.warning("No delivery cards detected via DOM on dashboard.")
                    return None, "Geen leveringen kunnen detecteren op het dashboard.", None

                # Find the first upcoming box that has not been delivered yet
                # Filter out boxes that are already past/delivered ('Bezorgd')
                past_indicators = ["bezorgd", "afgeleverd", "geleverd", "afgerond", "voltooid"]
                active_deliveries = []
                for d in deliveries:
                    text_lower = d["rawText"].lower()
                    if any(pi in text_lower for pi in past_indicators):
                        continue
                    active_deliveries.append(d)

                if not active_deliveries:
                    # All visible deliveries were already marked as delivered
                    return True, "Alle zichtbare leveringen zijn al bezorgd.", None

                # The first upcoming delivery is active_deliveries[0]
                target = active_deliveries[0]
                date_str = target["date"]
                details = target["details"]
                card_href = target["href"]
                if card_href and not card_href.startswith("http"):
                    card_href = f"https://app.marleenkookt.nl{card_href}"

                info = {
                    "date": date_str,
                    "details": details,
                    "order_url": card_href or "https://app.marleenkookt.nl/bestellen"
                }

                target_text = target["rawText"].lower()

                # Keywords indicating meals are already chosen or confirmed
                positive_indicators = [
                    "komt eraan", "gekozen", "bevestigd", "keuze wijzigen",
                    "wijzig keuze", "geselecteerd", "opgeslagen", "in je box", "in jouw box"
                ]
                has_positive = any(p in target_text for p in positive_indicators)

                # Check if this box is already chosen / on its way
                if has_positive:
                    return True, f"Al geregeld voor eerstvolgende levering: {date_str} ({details})", info
                elif "nog kiezen" in target_text:
                    return False, f"Nog niet gekozen voor eerstvolgende levering: {date_str} ({details})", info
                else:
                    return None, f"Status niet eenduidig voor eerstvolgende levering: {date_str}", info

            except Exception as e:
                logger.error(f"Error checking meal status: {e}", exc_info=True)
                return None, f"Fout bij controleren: {e}", None
            finally:
                await browser.close()

    async def get_all_menus(self) -> Dict[str, Any]:
        """
        Scrapes all available week boxes and the complete dish list for each week.
        """
        if not MARLEENKOOKT_EMAIL or not MARLEENKOOKT_PASSWORD:
            return {"error": "Geen inloggegevens ingesteld in .env."}

        async with async_playwright() as p:
            browser = await p.chromium.launch(
                headless=True,
                args=["--no-sandbox", "--disable-setuid-sandbox", "--disable-dev-shm-usage"]
            )
            context_kwargs = {
                "viewport": {"width": 1280, "height": 900},
                "user_agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
            }
            if os.path.exists(self.storage_state_path):
                context_kwargs["storage_state"] = self.storage_state_path
            context = await browser.new_context(**context_kwargs)
            page = await context.new_page()

            try:
                await self._login_and_navigate(page, "https://app.marleenkookt.nl/bestellen")

                # Locate week and menu tabs in the top navigation container
                tabs_locator = page.locator("div.inline-flex button").filter(
                    has_text=re.compile(r'(week|menu|\b\d+\s+(jan|feb|mrt|apr|mei|jun|jul|aug|sep|okt|nov|dec))', re.I)
                )
                week_count = await tabs_locator.count()

                weeks_data = []
                for w_idx in range(week_count):
                    btn = tabs_locator.nth(w_idx)
                    # Always explicitly click the tab (including the first tab) to ensure dishes are active
                    await btn.click()
                    await page.wait_for_timeout(1500)

                    btn_text = (await btn.inner_text()).replace("\n", " ").strip()
                    btn_text_lower = btn_text.lower()
                    is_week_selected = "al gekozen" in btn_text_lower or "gekozen" in btn_text_lower or "bevestigd" in btn_text_lower

                    # Extract all dishes on this week
                    dishes = await page.evaluate('''() => {
                        const results = [];
                        const buttons = Array.from(document.querySelectorAll("button[aria-label='Maaltijd toevoegen'], button[aria-label='Extra toevoegen'], button[aria-label='Meer']"));

                        // Locate Extra's section heading if present
                        const allElements = Array.from(document.querySelectorAll("h1, h2, h3, h4, h5, div, span, p"));
                        const extrasHeading = allElements.find(el => {
                            if (el.children.length > 2) return false;
                            const t = (el.innerText || "").trim().toLowerCase();
                            return t === "extra's" || t === "extras" || t === "extra’s";
                        });

                        const catPatterns = [
                            { cat: "Kindergerecht", regex: /^kinder(gerecht)?$/i },
                            { cat: "Voorgerecht", regex: /^voorgerecht$/i },
                            { cat: "Maaltijdbowl", regex: /^maaltijdbowl$/i },
                            { cat: "Ontbijt", regex: /^ontbijt$/i },
                            { cat: "Toetje", regex: /^(toetje|dessert|nagerecht)$/i },
                            { cat: "Bijgerecht", regex: /^bijgerecht$/i },
                            { cat: "Tussendoor", regex: /^(tussendoortje?|snack)$/i },
                            { cat: "Drank", regex: /^(drank|sap|smoothie)$/i }
                        ];

                        for (let i = 0; i < buttons.length; i++) {
                            const btn = buttons[i];
                            let card = btn.closest(".group");
                            if (!card) {
                                let candidate = btn.parentElement;
                                for (let depth = 0; depth < 6 && candidate; depth++) {
                                    if (candidate.querySelector("h2, h3, h4, [class*='font-bold'], [class*='font-semibold']")) {
                                        card = candidate;
                                        break;
                                    }
                                    candidate = candidate.parentElement;
                                }
                            }
                            if (!card) {
                                card = btn.closest(".relative") || btn.parentElement.parentElement;
                            }
                            let heading = card.querySelector("h2, h3, h4, [class*='font-bold'], [class*='font-semibold']");
                            let title = heading ? heading.innerText.trim() : card.innerText.split("\\n")[0].trim();
                            
                            // Check if card appears after Extra's heading
                            const isAfterExtras = extrasHeading ? Boolean(extrasHeading.compareDocumentPosition(card) & Node.DOCUMENT_POSITION_FOLLOWING) : false;

                            // Detect category from card elements or lines
                            let detectedCategory = "";
                            const innerEls = Array.from(card.querySelectorAll("p, span, div, h4, h5, [class*='subtitle'], [class*='category']"));
                            for (const el of innerEls) {
                                if (el.children.length === 0) {
                                    const txt = (el.innerText || "").trim();
                                    for (const cp of catPatterns) {
                                        if (cp.regex.test(txt)) {
                                            detectedCategory = cp.cat;
                                            break;
                                        }
                                    }
                                    if (detectedCategory) break;
                                }
                            }
                            if (!detectedCategory) {
                                const lines = (card.innerText || "").split("\\n").map(l => l.trim()).filter(Boolean);
                                for (const l of lines) {
                                    for (const cp of catPatterns) {
                                        if (cp.regex.test(l)) {
                                            detectedCategory = cp.cat;
                                            break;
                                        }
                                    }
                                    if (detectedCategory) break;
                                }
                            }

                            const isExtra = isAfterExtras || Boolean(detectedCategory);
                            let category = detectedCategory;
                            if (!category) {
                                category = isExtra ? "Extra" : "Hoofdgerecht";
                            }

                            // Check if minus button exists or if '+' button is already 'Meer' (indicates item has quantity selected!)
                            const isMeer = (btn.getAttribute("aria-label") || "").toLowerCase() === "meer";
                            const allButtons = Array.from(card.querySelectorAll("button"));
                            const hasMinus = allButtons.some(b => {
                                const lbl = (b.getAttribute("aria-label") || "").toLowerCase();
                                return lbl === "minder" || lbl.includes("verwijder") || b.innerText.includes("−") || b.innerText.includes("-");
                            });

                            let quantity = 0;
                            if (hasMinus || isMeer) {
                                quantity = 1;
                                const textLines = card.innerText.split("\\n").map(l => l.trim());
                                for (const l of textLines) {
                                    if (/^[1-9][0-9]?x?$/i.test(l)) {
                                        quantity = parseInt(l);
                                        break;
                                    }
                                }
                            }

                            // Extract badges/tags and deduplicate (filter out category name and generic 'Extra')
                            const rawTags = Array.from(card.querySelectorAll("span, [class*='badge']"))
                                .map(s => s.innerText.trim())
                                .filter(t => t.length > 0 && t !== "+" && t !== "−" && t !== "-" && t !== title && !/^[0-9]+$/.test(t));
                            const tags = Array.from(new Set(rawTags)).filter(t => {
                                const tl = t.toLowerCase();
                                if (tl === category.toLowerCase()) return false;
                                if (tl === "extra" || tl === "extra's") return false;
                                return true;
                            });

                            // Extract description / subtitle and full card text
                            const descEl = card.querySelector("p, [class*='description'], [class*='subtitle'], [class*='text-sm'], [class*='text-gray']");
                            const description = descEl ? descEl.innerText.trim() : "";
                            const rawText = card.innerText ? card.innerText.trim() : "";

                            // Check for pepper or spicy SVGs/icons or classes
                            const hasSpicyIcon = Boolean(
                                card.querySelector("svg[class*='pepper'], svg[class*='chili'], svg[class*='spicy'], img[alt*='peper' i], img[alt*='pittig' i], [aria-label*='pittig' i]")
                            );

                            results.push({
                                index: i + 1,
                                title: title,
                                description: description,
                                raw_text: rawText,
                                has_spicy_icon: hasSpicyIcon,
                                tags: tags.slice(0, 4),
                                is_selected: hasMinus || isMeer || quantity > 0,
                                quantity: quantity,
                                category: category,
                                is_extra: isExtra
                            });
                        }
                        return results;
                    }''')

                    # Enrich each dish with is_spicy boolean
                    for d in dishes:
                        d["is_spicy"] = is_dish_spicy(d)

                    weeks_data.append({
                        "week_index": w_idx,
                        "label": btn_text,
                        "is_week_selected": is_week_selected,
                        "dishes": dishes
                    })

                return {"weeks": weeks_data}
            except Exception as e:
                logger.error(f"Error scraping menus: {e}", exc_info=True)
                return {"error": str(e)}
            finally:
                await browser.close()

    async def select_and_save_meals(
        self,
        dish_indices: List[int],
        week_index: int = 0,
        target_label: Optional[str] = None
    ) -> Tuple[bool, str, List[str]]:
        """
        Selects dishes by their 1-based index for a specific week and clicks 'Opslaan'.
        Matches target week by label/date when provided, falling back to week_index.
        
        Returns:
            Tuple[bool, str, List[str]]:
                (success, message, list_of_selected_meal_titles)
        """
        if not MARLEENKOOKT_EMAIL or not MARLEENKOOKT_PASSWORD:
            return False, "Geen inloggegevens ingesteld in .env.", []

        if not dish_indices:
            return False, "Geen maaltijdnummers opgegeven.", []

        async with async_playwright() as p:
            browser = await p.chromium.launch(
                headless=True,
                args=["--no-sandbox", "--disable-setuid-sandbox", "--disable-dev-shm-usage"]
            )
            context_kwargs = {
                "viewport": {"width": 1280, "height": 900},
                "user_agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
            }
            if os.path.exists(self.storage_state_path):
                context_kwargs["storage_state"] = self.storage_state_path
            context = await browser.new_context(**context_kwargs)
            page = await context.new_page()

            try:
                await self._login_and_navigate(page, "https://app.marleenkookt.nl/bestellen")

                # Locate available week and menu tabs
                tabs_locator = page.locator("div.inline-flex button").filter(
                    has_text=re.compile(r'(week|menu|\b\d+\s+(jan|feb|mrt|apr|mei|jun|jul|aug|sep|okt|nov|dec))', re.I)
                )
                tab_count = await tabs_locator.count()

                target_tab_idx = None
                labels = []
                for i in range(tab_count):
                    t_text = (await tabs_locator.nth(i).inner_text()).replace("\n", " ").strip()
                    labels.append(t_text)

                if target_label:
                    clean_target = target_label.lower()
                    date_match = re.search(r'\b\d+\s*(jan|feb|mrt|apr|mei|jun|jul|aug|sep|okt|nov|dec)\b', clean_target)
                    for i, l in enumerate(labels):
                        l_lower = l.lower()
                        if date_match and date_match.group(0).replace(" ", "") in l_lower.replace(" ", ""):
                            target_tab_idx = i
                            break
                        elif "kerst" in clean_target and "kerst" in l_lower:
                            target_tab_idx = i
                            break

                if target_tab_idx is None:
                    # If user targeted a specific date/week that no longer exists on MarleenKookt:
                    if target_label and ("week " in target_label.lower() or any(m in target_label.lower() for m in ["jan", "feb", "mrt", "apr", "mei", "jun", "jul", "aug", "sep", "okt", "nov", "dec"])):
                        return False, f"De gekozen week ('{target_label.splitlines()[0].strip()}') is niet meer beschikbaar op MarleenKookt (mogelijk al verstreken). Open het menu opnieuw via /maaltijden om de actuele weken te zien.", []
                    target_tab_idx = week_index if week_index < tab_count else 0

                if tab_count > 0:
                    logger.info(f"Switching to target tab #{target_tab_idx}: '{labels[target_tab_idx] if target_tab_idx < len(labels) else target_tab_idx}'")
                    await tabs_locator.nth(target_tab_idx).click()
                    await page.wait_for_timeout(2000)

                # Reset any already added items to start fresh
                minus_btns = page.locator("button[aria-label='Minder']")
                m_count = await minus_btns.count()
                for _ in range(m_count * 2):
                    if await minus_btns.count() > 0:
                        try:
                            await minus_btns.first.click()
                            await page.wait_for_timeout(300)
                        except Exception:
                            break
                    else:
                        break

                # Extract titles for all dishes on page
                dishes = await page.evaluate('''() => {
                    const buttons = Array.from(document.querySelectorAll("button[aria-label='Maaltijd toevoegen'], button[aria-label='Extra toevoegen'], button[aria-label='Meer']"));
                    return buttons.map((btn, i) => {
                        let card = btn.closest(".group") || btn.closest(".relative") || btn.parentElement.parentElement;
                        let heading = card.querySelector("h2, h3, h4, [class*='font-bold'], [class*='font-semibold']");
                        return heading ? heading.innerText.trim() : "Gerecht " + (i + 1);
                    });
                }''')

                selected_titles = []
                # Click the add button for each requested dish
                add_buttons = page.locator("button[aria-label='Maaltijd toevoegen'], button[aria-label='Extra toevoegen'], button[aria-label='Meer']")
                total_buttons = await add_buttons.count()

                for idx in dish_indices:
                    zero_based = idx - 1
                    if 0 <= zero_based < total_buttons:
                        btn = add_buttons.nth(zero_based)
                        await btn.click()
                        await page.wait_for_timeout(600)
                        dish_name = dishes[zero_based] if zero_based < len(dishes) else f"Gerecht #{idx}"
                        selected_titles.append(dish_name)
                    else:
                        logger.warning(f"Dish index {idx} out of range (max {total_buttons})")

                if not selected_titles:
                    return False, "Geen geldige gerechten gevonden voor de opgegeven nummers.", []

                # Now locate and click the 'Opslaan' button
                await page.wait_for_timeout(1000)
                save_btn = page.locator("button:has-text('Opslaan'), button:has-text('Keuze opslaan')")
                if await save_btn.count() == 0 or await save_btn.first.is_disabled():
                    # Fallback: check if 'Kies maaltijden' or bottom bar exists
                    save_btn = page.locator("div[class*='fixed'] button:has-text('Kies maaltijden')")

                if await save_btn.count() > 0:
                    logger.info("Clicking 'Opslaan' button...")
                    await save_btn.first.click()
                    await page.wait_for_timeout(4000)

                    # Save screenshot of confirmation
                    await page.screenshot(path=self.screenshot_path, full_page=True)

                    # Check tab text
                    tab_text = (await page.inner_text("body")).lower()
                    success = "opgeslagen" in tab_text or "gekozen" in tab_text or "bevestigd" in tab_text or "dank" in tab_text

                    return True, "Maaltijdkeuze succesvol opgeslagen bij MarleenKookt!", selected_titles
                else:
                    await page.screenshot(path=self.screenshot_path, full_page=True)
                    return False, "Knop 'Opslaan' kon niet worden gevonden of was uitgeschakeld.", selected_titles

            except Exception as e:
                logger.error(f"Error selecting meals: {e}", exc_info=True)
                return False, f"Fout bij selecteren: {e}", []
            finally:
                await browser.close()
