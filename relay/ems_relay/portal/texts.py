"""Page texts of the household pages, in Dutch and English (the browser's Accept-Language picks).
The admin pages are English only: they are for the relay's operator."""

from __future__ import annotations

T: dict[str, dict[str, str]] = {
    "product": {"en": "EMS remote access", "nl": "EMS op afstand"},
    "intro": {
        "en": "Reach your home energy manager from anywhere, without opening a port. The relay "
              "passes your connection through encrypted end to end: it can't read your data.",
        "nl": "Bereik je energiebeheer thuis van overal, zonder een poort open te zetten. De relay "
              "geeft je verbinding versleuteld door: hij kan je gegevens niet lezen.",
    },
    "signup": {"en": "Create an account", "nl": "Account aanmaken"},
    "login": {"en": "Log in", "nl": "Inloggen"},
    "logout": {"en": "Log out", "nl": "Uitloggen"},
    "email": {"en": "E-mail address", "nl": "E-mailadres"},
    "name": {"en": "Name (optional)", "nl": "Naam (optioneel)"},
    "password": {"en": "Password (at least 12 characters)",
                 "nl": "Wachtwoord (minstens 12 tekens)"},
    "password_plain": {"en": "Password", "nl": "Wachtwoord"},
    "password_again": {"en": "Password again", "nl": "Wachtwoord nogmaals"},
    "have_account": {"en": "Already have an account?", "nl": "Heb je al een account?"},
    "no_account": {"en": "No account yet?", "nl": "Nog geen account?"},
    "signed_up_active": {
        "en": "Your account is ready. Log in to make a connection code for your home.",
        "nl": "Je account is klaar. Log in om een koppelcode voor je huis te maken.",
    },
    "signed_up_pending": {
        "en": "Thanks! We check new accounts by hand. Once yours is approved you can log in and "
              "make a connection code. If this address already had an account, log in with it.",
        "nl": "Bedankt! We controleren nieuwe accounts met de hand. Zodra de jouwe is "
              "goedgekeurd kun je inloggen en een koppelcode maken. Had dit adres al een "
              "account, log daar dan mee in.",
    },
    "account": {"en": "Your account", "nl": "Je account"},
    "your_home": {"en": "Your home", "nl": "Je huis"},
    "hello": {"en": "Hello {name}", "nl": "Hoi {name}"},
    "how_title": {"en": "How it works", "nl": "Zo werkt het"},
    "step_account": {"en": "Create an account here (we approve new accounts by hand).",
                     "nl": "Maak hier een account (we keuren nieuwe accounts met de hand goed)."},
    "step_code": {"en": "Log in and make a connection code for your home.",
                  "nl": "Log in en maak een koppelcode voor je huis."},
    "step_paste": {
        "en": "At home, paste the code in the EMS under Settings → Remote access. Then pair the "
              "app on your phone there.",
        "nl": "Plak de code thuis in de EMS onder Instellingen → Toegang op afstand. Koppel daar "
              "daarna de app op je telefoon.",
    },
    "needs": {
        "en": "You need an EMS at home that you can sign in to as an admin, and the EMS app on "
              "your iPhone. Away from home the app can view, not control.",
        "nl": "Je hebt een EMS thuis nodig waarop je als beheerder kunt inloggen, en de EMS-app "
              "op je iPhone. Onderweg kan de app kijken, niet bedienen.",
    },
    "never_connected": {"en": "Never connected yet", "nl": "Nog nooit verbonden"},
    "home": {"en": "Your home", "nl": "Je huis"},
    "home_n": {"en": "Home {n}", "nl": "Huis {n}"},
    "remove_yes": {"en": "Yes, remove this home", "nl": "Ja, dit huis verwijderen"},
    "code_made": {"en": "Code made {at}", "nl": "Code van {at}"},
    "code_lost": {
        "en": "Lost the code? Revoke it and make a new one: a code is only shown once.",
        "nl": "Code kwijt? Trek hem in en maak een nieuwe: een code wordt maar één keer getoond.",
    },
    "connect_home": {"en": "Connect your home", "nl": "Je huis koppelen"},
    "add_home": {"en": "Add another home", "nl": "Nog een huis toevoegen"},
    "make_code_hint": {
        "en": "Make a code, then paste it in the EMS at home under Settings → Remote access.",
        "nl": "Maak een code en plak hem thuis in de EMS onder Instellingen → Toegang op afstand.",
    },
    "not_pending": {"en": "That account is not waiting for approval.",
                    "nl": "Dat account wacht niet op goedkeuring."},
    "not_yourself": {"en": "You can't do that to your own account.",
                     "nl": "Dat kan niet met je eigen account."},
    "pending_note": {
        "en": "Your account is waiting for approval. We check new accounts by hand; come back "
              "here later. Once it is approved you can make a connection code.",
        "nl": "Je account wacht op goedkeuring. We controleren nieuwe accounts met de hand; kijk "
              "later nog eens. Daarna kun je hier een koppelcode maken.",
    },
    "homes": {"en": "Your homes", "nl": "Je huizen"},
    "no_homes": {"en": "No home is connected yet.", "nl": "Er is nog geen huis gekoppeld."},
    "online": {"en": "online", "nl": "online"},
    "offline": {"en": "offline", "nl": "offline"},
    "last_seen": {"en": "last seen", "nl": "laatst gezien"},
    "address": {"en": "address", "nl": "adres"},
    "remove": {"en": "Remove", "nl": "Verwijderen"},
    "remove_home_note": {
        "en": "Removing a home ends its remote access at once. To use it again, make a new code.",
        "nl": "Verwijderen beëindigt de toegang op afstand direct. Wil je het huis weer "
              "gebruiken, maak dan een nieuwe code.",
    },
    "codes": {"en": "Open connection codes", "nl": "Open koppelcodes"},
    "expires": {"en": "expires", "nl": "verloopt"},
    "make_code": {"en": "Make a connection code", "nl": "Koppelcode maken"},
    "limit_note": {"en": "Homes per account: {n}.", "nl": "Huizen per account: {n}."},
    "new_code": {"en": "Your connection code", "nl": "Je koppelcode"},
    "new_code_note": {
        "en": "Shown once, valid for {h} hours and for one home. Tap the code to select it and "
              "copy it. On the EMS at home, sign in as an admin with your password, open "
              "Settings → Remote access (older versions: Settings → Access & security, at the "
              "bottom) and paste it.",
        "nl": "Wordt één keer getoond, {h} uur geldig en voor één huis. Tik op de code om hem te "
              "selecteren en kopieer hem. Log thuis op de EMS in als beheerder met je wachtwoord, "
              "open Instellingen → Toegang op afstand (oudere versies: Instellingen → Access & "
              "security, onderaan) en plak de code.",
    },
    "change_password": {"en": "Change password", "nl": "Wachtwoord wijzigen"},
    "old_password": {"en": "Current password", "nl": "Huidig wachtwoord"},
    "new_password": {"en": "New password (at least 12 characters)",
                     "nl": "Nieuw wachtwoord (minstens 12 tekens)"},
    "new_password_again": {"en": "New password again", "nl": "Nieuw wachtwoord nogmaals"},
    "password_changed": {"en": "Password changed. You were signed out everywhere else.",
                         "nl": "Wachtwoord gewijzigd. Je bent overal elders afgemeld."},
    "save": {"en": "Save", "nl": "Opslaan"},
    "revoke": {"en": "Revoke", "nl": "Intrekken"},
    "done": {"en": "Done.", "nl": "Gedaan."},
    # errors
    "signup_closed": {"en": "Sign-up is closed at the moment.",
                      "nl": "Aanmelden is op dit moment gesloten."},
    "invalid_email": {"en": "That e-mail address doesn't look right.",
                      "nl": "Dat e-mailadres klopt niet."},
    "too_short": {"en": "The password needs at least 12 characters.",
                  "nl": "Het wachtwoord moet minstens 12 tekens hebben."},
    "too_long": {"en": "The password is too long.", "nl": "Het wachtwoord is te lang."},
    "mismatch": {"en": "The two passwords differ.", "nl": "De twee wachtwoorden verschillen."},
    "rate_limited": {"en": "Too many attempts. Try again later.",
                     "nl": "Te veel pogingen. Probeer het later opnieuw."},
    "unavailable": {"en": "The relay can't reach its storage right now. Try again shortly.",
                    "nl": "De relay kan zijn opslag nu niet bereiken. Probeer het zo opnieuw."},
    "login_failed": {"en": "E-mail address or password is wrong.",
                     "nl": "E-mailadres of wachtwoord klopt niet."},
    "account_disabled": {"en": "This account is disabled.", "nl": "Dit account is uitgeschakeld."},
    "wrong_password": {"en": "The current password is wrong.",
                       "nl": "Het huidige wachtwoord klopt niet."},
    "wrong_password_or_code": {"en": "The current password or the authenticator code is wrong.",
                               "nl": "Het huidige wachtwoord of de authenticator-code klopt niet."},
    "limit_reached": {"en": "You have reached the number of homes for your account.",
                      "nl": "Je hebt het aantal huizen voor je account bereikt."},
    "not_active": {"en": "Your account is not approved yet.",
                   "nl": "Je account is nog niet goedgekeurd."},
    "not_found": {"en": "Not found.", "nl": "Niet gevonden."},
    "bad_request": {"en": "The form was not accepted. Reload the page and try again.",
                    "nl": "Het formulier is niet geaccepteerd. Laad de pagina opnieuw en "
                          "probeer het nog eens."},
}


def lang_of(accept_language: str | None) -> str:
    """"nl" when the browser prefers Dutch over English, else "en"."""
    for part in (accept_language or "").split(","):
        tag = part.split(";")[0].strip().lower()
        if tag.startswith("nl"):
            return "nl"
        if tag.startswith("en"):
            return "en"
    return "en"


def t(key: str, lang: str, **fmt: object) -> str:
    entry = T.get(key)
    if entry is None:
        return key
    text = entry.get(lang) or entry["en"]
    return text.format(**fmt) if fmt else text
