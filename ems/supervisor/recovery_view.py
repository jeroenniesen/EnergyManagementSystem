"""Self-contained Dutch recovery views, also bundled inside the host zipapp."""

from datetime import datetime
from html import escape

CSS = """
*{box-sizing:border-box}
:root{color-scheme:dark;--base:#0e191d;--muted:#aec3c5;--mint:#66e5c4;--line:#31474b}
body{margin:0;color:#f1f8f8;background:radial-gradient(ellipse at 68% 0,#173637,transparent 58%),
var(--base);min-height:100vh;font:16px/1.53 -apple-system,BlinkMacSystemFont,system-ui,sans-serif}
main{width:min(840px,92%);margin:auto;padding:32px 0 64px}
header,footer,.row{display:flex;align-items:center;justify-content:space-between;gap:12px}
header{margin-bottom:clamp(36px,8vh,84px)}
strong{display:inline-flex;align-items:center;gap:11px;font-size:20px;letter-spacing:-.4px}
svg{width:32px;color:var(--mint)}
small,.tag{font-size:14px;color:var(--muted)}
.tag{border:1px solid #335553;padding:6px 12px;border-radius:22px;color:var(--mint)}
h1,h2,p{margin:0 0 12px}
h1{font-size:clamp(29px,5vw,41px);letter-spacing:-.04em;line-height:1.16}
h2{font-size:21px;letter-spacing:-.025em}
p{color:var(--muted);max-width:62ch}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(300px,100%),1fr));gap:16px}
section,.notice{padding:clamp(18px,4vw,28px);background:#192a2f;border:1px solid var(--line);
border-radius:22px;margin-top:18px}
.narrow{max-width:510px;margin:auto}
section>form,section>div{margin-top:16px}
label{display:block;font-weight:550;margin-bottom:8px}
input,button{display:block;min-height:48px;width:100%;border-radius:14px;font:inherit;
background:#0e1e22;color:inherit;padding:12px 15px;border:1px solid #446267;margin:10px 0 16px}
button{color:#08241f;background:var(--mint);font-weight:650;cursor:pointer;margin-bottom:0}
button:hover{filter:brightness(1.09)}
button:disabled{opacity:.55;cursor:progress}
:focus-visible{outline:3px solid #8cc9ff;outline-offset:3px}
button.secondary{color:var(--mint);background:transparent}
.row button,footer button{margin:0;width:auto;font-size:15px}
.row form{flex-shrink:0}
dl{margin:16px 0}dl div{display:flex;gap:12px;justify-content:space-between;
padding:10px 0;border-bottom:1px solid var(--line)}
dt{color:var(--muted)}dd{margin:0;text-align:right;font-weight:600;overflow-wrap:anywhere}
.notice{color:var(--mint);border-color:#38665a}
.warn{color:#ffcf91;border-color:#805735}
footer{margin-top:24px;flex-wrap:wrap}
#progress{color:var(--mint);margin-top:14px}
@media(max-width:610px){main{padding-top:18px}.row{align-items:flex-start;flex-direction:column}
.row form,.row button{width:100%}.grid{gap:0}header{margin-bottom:30px}}
"""
JS = """
for (const form of document.forms) form.addEventListener('submit',async e=>{
 const pending = document.querySelector('#progress');
 const button = form.querySelector('button');
 const file = form.querySelector('[type=file]');
 if(file)e.preventDefault();
 button.disabled = true;
 pending.textContent = 'Even geduld. Houd dit venster open.';
 if(file){
   try {
     const res = await fetch('/upload',{method:'POST',headers:{
       'X-EMS-Session':form.elements.session.value,'Content-Type':'application/octet-stream'
     },body:file.files[0]});
     if(!res.ok)throw Error();
     form.submit();
   }catch{
     pending.textContent='Bestand niet ontvangen. Controleer de grootte en je lokale sessie.';
     button.disabled=false;
   }
 }else if(form.action.endsWith('/diagnostics')){
   pending.textContent='De diagnose bevat alleen de installatiestatus.';
   button.disabled=false;
 }else if(form.action.endsWith('/download')){
   pending.textContent='Bewaar het bestand op een andere schijf. Bewaar de sleutel apart.';
   button.disabled=false;
 }
});
"""


def page(content: str, nonce: str) -> bytes:
    return f"""<!doctype html><html lang="nl"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Herstel · EMS</title><style nonce="{nonce}">{CSS}</style><main>
<header><strong><svg viewBox="0 0 32 32" fill="none" stroke="currentColor"
stroke-linejoin="round" stroke-width="2.4" aria-hidden="true">
<path d="M12 28H4V13L16 3l12 10v15h-9"/><path fill="currentColor" stroke="none"
d="M18 9 9 20h6l-2 9 10-13h-7z"/></svg>EMS</strong>
<span class="tag">Lokaal herstel</span></header>
{content}<p role="status" id="progress"></p>
</main><script nonce="{nonce}">{JS}</script></html>""".encode()


def form(action: str, session: str, title: str, fields: str = "", secondary: bool = False) -> str:
    style = "secondary" if secondary else "primary"
    return f"""<form method="post" action="/{action}" autocomplete="off">
<input type="hidden" name="session" value="{session}">{fields}
<button class="{style}">{title}</button></form>"""


def code_field() -> str:
    return """<label for="code">Eenmalige code uit de terminal</label>
<input id="code" name="code" type="password" maxlength="64" required
spellcheck="false" autocapitalize="off" autocomplete="off">"""


def login() -> str:
    return f"""<div class="narrow"><h1>Herstel je EMS</h1>
<p>Controleer je installatie of zet een back-up terug. Dit werkt ook als EMS niet opstart.</p>
<section>{form("login", "", "Herstel openen", code_field())}</section>
<footer><small>Alleen op deze computer · Geen verbinding met de relay</small></footer></div>"""


def notice(message: str, error: bool = False) -> str:
    return f'<div role="alert" class="notice {"warn" if error else ""}">{escape(message)}</div>'


def overview(session: str, report: dict, download: bool) -> str:
    stopped = report["stopped"]
    status = escape(report["label"])
    button = form("refresh", session, "Vernieuwen", secondary=True)
    if report["available"] and (report["idle"] or report.get("can_stop")):
        button += form(
            "start" if stopped else "stop",
            session,
            "EMS starten" if stopped else "EMS stoppen",
            secondary=True,
        )
    copy = (
        form("export-code", session, "Back-up maken")
        if stopped and report.get("initialized", True)
        else ""
    )
    if download:
        copy += form("download", session, "Back-up downloaden", secondary=True)
    fields = """<label for="file">Versleutelde back-up</label>
<input id="file" type="file" accept=".emsbackup" required>
<label for="key">Herstelsleutel</label>
<input id="key" name="key" type="password" required maxlength="64" autocapitalize="off">
<small>De controle verandert je installatie niet.</small>"""
    restore = form("preview", session, "Back-up controleren", fields) if stopped else ""
    if stopped and report.get("rollback_available"):
        restore += form("rollback", session, "Vorige EMS-versie controleren", secondary=True)
    hint = "" if stopped else notice(report["hint"], True)
    return f"""<h1>Back-up en herstel</h1><p>Beheer je gegevens op deze computer.</p>
<section class="row"><div><small>EMS Core</small><h2>{status}</h2></div>{button}</section>
{hint}<div class="grid"><section><h2>Gegevens bewaren</h2>
<p>Bewaar je instellingen, gebruikers en meetgeschiedenis in één versleuteld bestand.</p>
<p>Bewaar de sleutel apart. Zonder de sleutel is herstel niet mogelijk.</p>{copy}</section>
<section><h2>Gegevens terugzetten</h2>
<p>Controleer eerst of je back-up bruikbaar is. Daarna kies je of je wilt herstellen.</p>
{restore}</section></div>
<footer>{form("diagnostics", session, "Diagnose downloaden", secondary=True)}
{form("logout", session, "Sluiten", secondary=True)}</footer>"""


def confirm(session: str, info: dict | None) -> str:
    if info is None:
        title = "Back-up maken"
        details = """<p>Na de controle verschijnt de herstelsleutel één keer in de terminal.
        Bewaar die buiten deze computer voordat je het bestand downloadt.</p>"""
        fields = code_field()
    else:
        rollback = "rollback_at" in info
        title = "Vorige EMS-versie terugzetten" if rollback else "Gegevens terugzetten"
        word = "TERUG" if rollback else "HERSTEL"
        date_label = "Versiewissel" if rollback else "Back-up van"
        when = (
            datetime.fromtimestamp(info.get("rollback_at", info["created"]))
            .astimezone()
            .strftime("%d-%m-%Y · %H:%M %Z")
        )
        details = f"""<h2>Proefherstel geslaagd</h2>
<dl><div><dt>{date_label}</dt><dd>{escape(when)}</dd></div>
<div><dt>EMS-versie</dt><dd>{escape(str(info["version"]))}</dd></div>
<div><dt>Metingen</dt><dd>{int(info["samples"])}</dd></div>
<div><dt>Instellingen</dt><dd>{int(info["settings"])}</dd></div></dl>
<p class="warn">Wijzigingen na dit tijdstip komen niet mee. De huidige opslag blijft bewaard.</p>
<p>De gebruikers en wachtwoorden uit de back-up komen terug. Meld je opnieuw aan en koppel je
telefoon, relay en auto opnieuw. EMS blijft gestopt en start alleen in meekijkmodus.</p>"""
        fields = (
            code_field()
            + f"""<label for="confirm">Typ {word} om te bevestigen</label>
<input id="confirm" name="confirm" required pattern="{word}">"""
        )
    return f"""<div class="narrow"><h1>{title}</h1><section>{details}
{form("apply", session, title, fields)}
{form("refresh", session, "Terug zonder wijzigingen", secondary=True)}</section></div>"""
