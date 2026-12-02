import asyncio
import os
import sys

if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8")

current_dir = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, current_dir)
os.environ["DATA_DIR"] = os.path.join(current_dir, "data")

from bot.afvalpas import AfvalpasClient
from bot.config import (
    AFVALPAS_CARD_NUMBER,
    AFVALPAS_PASSWORD,
    AFVALPAS_MUNICIPALITY,
    AFVALPAS_MIN_TIKKEN
)


async def main():
    print("=" * 60)
    print("STARTING AFVALPAS (MIJN KLIKO) TEST")
    print(f"Gemeente:    {AFVALPAS_MUNICIPALITY}")
    print(f"Pasnummer:   {AFVALPAS_CARD_NUMBER[:4]}***" if AFVALPAS_CARD_NUMBER else "Pasnummer:   (Niet geconfigureerd)")
    print(f"Drempel:     {AFVALPAS_MIN_TIKKEN} tikken")
    print("=" * 60)

    client = AfvalpasClient()

    print("\n1. Portal configuratie ophalen...")
    config = await client.get_configuration()
    print(f"   Gemeente portal naam: {client.client_name}")
    print(f"   Login type vereist:   {config.get('loginType', 'Onbekend')}")

    if not client.is_configured():
        print("\n⚠️ Geen inloggegevens geconfigureerd in .env!")
        print("Vul AFVALPAS_CARD_NUMBER en AFVALPAS_PASSWORD in om live saldo te testen.")
        return

    print("\n2. Inloggen bij Mijn Kliko...")
    ok, err = await client.login()
    if not ok:
        print(f"❌ Inloggen mislukt: {err}")
        return
    print(f"✅ Inloggen geslaagd! Token ontvangen: {client.token[:10]}...")

    print("\n3. Saldo ophalen...")
    success, balance, balance_str, err = await client.get_balance()
    if success:
        print(f"✅ Huidig saldo: {balance_str} (numeriek: {balance})")
        if balance < client.min_tikken:
            print(f"⚠️ Let op: saldo is lager dan {client.min_tikken} tikken! Waarschuwing zou getriggerd worden.")
        else:
            print("🟢 Saldo is voldoende!")
    else:
        print(f"❌ Saldo ophalen mislukt: {err}")

    print("\n4. Recente mutaties ophalen...")
    mut_ok, mutations, mut_err = await client.get_mutations(limit=3)
    if mut_ok:
        print(f"✅ Aantal recente mutaties gevonden: {len(mutations)}")
        for m in mutations:
            print(f"   • {m.get('time')}: {m.get('mutation')} ({m.get('mutationType')}) -> Saldo na afloop: {m.get('balanceAfter')}")
    else:
        print(f"ℹ️ Mutaties ophalen: {mut_err}")

    print("\n" + "=" * 60)
    print("AFVALPAS TEST AFGEROND")
    print("=" * 60)


if __name__ == "__main__":
    asyncio.run(main())
