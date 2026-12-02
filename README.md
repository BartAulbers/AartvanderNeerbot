# AartvanderNeerbot 🤖🏠

Een centrale, veelzijdige Telegram assistent voor jullie huishouden (geschikt voor Synology NAS / Docker).

---

## 🌟 Wat kan de bot allemaal?

### 1. 🗑️ Afvalpas Beheer (Mijn Kliko Ouder-Amstel)
- **Live saldo & aantal tikken:** Bekijk direct hoeveel tikken er nog op de afvalpas staan via de vaste **🗑️ Afvalpas** knop of met `/afvalpas` / `/saldo`.
- **Automatische waarschuwing:** De bot controleert dagelijks het saldo en stuurt direct een notificatie in Telegram zodra er **minder dan 3 tikken** op de pas staan. Zo kom je nooit met een volle vuilniszak voor een dichte ondergrondse container te staan!
- **Direct opwaarderen:** Eén klik op **💳 Waardeer pas op (Kliko)** leidt je direct naar de iDeal-opwaardeerpagina van Mijn Kliko.
- **Recente mutaties:** Bekijk de laatste inworpen/ledigingen en opwaarderingen met datum, wijziging en saldo na transactie.

### 2. 🍲 MarleenKookt Beheer
- **Instelbare herinneringen:** Kies zelf via de knop **⏰ Herinnering Instellen** op welke dag van de week (bijv. Woensdag of Zondag) jullie de ochtend- (09:00) en avondherinnering (21:00) willen ontvangen. Keuzes worden opgeslagen en blijven bewaard na herstarts!
- **Menu bekijken:** Haalt live het menu op van alle komende weken (`/maaltijden` of via het menu) met directe laadmelding.
- **Direct bestellen in Telegram:** Typ bijvoorbeeld `/kies 1, 2, 4` of tik op de interactieve knoppen om gerechten te kiezen en direct op te slaan bij MarleenKookt.

---

## 💬 Overzicht van Commando's

| Commando | Omschrijving |
|---|---|
| `/start` of `/menu` | **🏠 Hoofdmenu:** Open het centrale dashboard met alle subtaken |
| **Afvalpas** | |
| `/afvalpas` of `/saldo` | Toon het actuele saldo (aantal tikken) van de afvalpas |
| `/pas` | Snelle weergave van de afvalpas met directe opwaardeerknop |
| **MarleenKookt** | |
| `/marleen` | Open het MarleenKookt menu |
| `/maaltijden` | Bekijk de actuele gerechten van alle boxen |
| `/kies 1, 2, 4` | Selecteer direct gerechten en bewaar ze bij MarleenKookt |
| `/status` | Controleer live of de maaltijden al gekozen zijn |
| `/screenshot` | Ontvang een screenshot van de MarleenKookt pagina |
| **Systeem** | |
| `/test` | Test herinneringsberichten en afvalpaswaarschuwing (preview) |
| `/chatid` | Toon het Chat ID en jouw persoonlijke User ID |

---

## 🛠️ Installatie op Synology NAS

### 1. Configuratie (.env)
Kopieer `.env.example` naar `.env` en vul je gegevens in:
```bash
cp .env.example .env
```

Belangrijke variabelen:
- `TELEGRAM_BOT_TOKEN`: Jouw bot token.
- `TELEGRAM_CHAT_ID`: Groeps-ID van jullie gezin/huishouden.
- `ADMIN_USER_ID`: `12528644` (jouw persoonlijke Telegram ID).
- `MARLEENKOOKT_EMAIL`: Jouw MarleenKookt e-mailadres.
- `MARLEENKOOKT_PASSWORD`: Jouw MarleenKookt wachtwoord.
- `AFVALPAS_CARD_NUMBER`: Het nummer van je Ouder-Amstel afvalpas.
- `AFVALPAS_PASSWORD`: Het wachtwoord waarmee je inlogt op [Mijn Kliko](https://mykliko.klikocontainermanager.com/?ouderamstel#login).
- `AFVALPAS_MIN_TIKKEN`: `3` (waarschuwt wanneer er minder dan 3 tikken op de pas staan).

### 2. Draaien via Container Manager
1. Plaats de map `AartvanderNeerbot` in `/volume1/docker/AartvanderNeerbot`.
2. Zorg dat je `.env` bestand aanwezig is en dat de map `data` bestaat (wordt gebruikt voor opslag van instellingen en screenshots).
3. Open **Container Manager** op DSM:
   - Ga naar **Project** -> **Maken**.
   - Geef het project een naam: `aartvanderneerbot`.
   - Selecteer het pad `/volume1/docker/AartvanderNeerbot`.
   - Kies "Bestaande docker-compose.yml gebruiken".
   - Start het project!
