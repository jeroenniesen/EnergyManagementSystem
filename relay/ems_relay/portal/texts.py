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
    "pending_note": {
        "en": "Your account is waiting for approval. You can make connection codes once it is "
              "approved.",
        "nl": "Je account wacht op goedkeuring. Daarna kun je koppelcodes maken.",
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
        "en": "Shown once, valid for {h} hours and for one home. On the EMS at home, sign in as "
              "an admin, open Settings → Access & security → Remote access and paste this code.",
        "nl": "Wordt één keer getoond, {h} uur geldig en voor één huis. Log thuis op de EMS in "
              "als beheerder, open Instellingen → Access & security → Toegang op afstand en "
              "plak deze code.",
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
