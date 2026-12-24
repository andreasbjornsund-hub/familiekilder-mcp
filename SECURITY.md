# Sikkerhet

familiekilder-mcp bruker innloggingene dine hos skole, barnehage og fritid og
leser det tjenestene sender familien. En sikkerhetsfeil kan derfor gi andre
tilgang til opplysninger om barn. Meld den privat, ikke i en offentlig sak.

## Slik melder du fra

Bruk GitHubs private rapportering: Åpne fanen **Security** på
[reposiden](https://github.com/familiekilder/familiekilder-mcp) og velg
**Report a vulnerability**. Rapporten kan bare du og vedlikeholderne se.

Prosjektet har ingen e-postadresse for sikkerhet.

Fortell:

- hva som er galt, og hva det kan føre til;
- hvordan feilen kan gjentas, helst med oppdiktede data;
- versjonen (`familiekilder-mcp --version`), operativsystemet og om serveren
  kjører på datamaskinen eller på Fly.io.

## Hva som er en sikkerhetsfeil

Meld privat om alt som kan:

- lekke en innlogging, et passord, et token eller en økt, for eksempel til
  logger, feilmeldinger, filer andre kan lese, eller til andre enn tjenesten;
- la andre enn deg lese familiens beskjeder, aktiviteter eller vedlegg, for
  eksempel fra serveren din på Fly.io;
- få serveren til å endre noe hos en tjeneste: sende, svare, melde på, slette
  eller merke noe som lest. Serveren skal bare lese.

Dette er ikke sikkerhetsfeil. Meld dem som en vanlig sak under **Issues**:

- en kobling som har sluttet å virke, eller en innlogging som er utløpt;
- feil i selve tjenesten, som Spond eller Vigilo. Si fra til tjenesten.

At det assistenten leser, sendes til AI-leverandøren du bruker, er slik
programmet virker, og ingen feil.

## Sikkerhetsgrenser for det lokale oppsettet

`familiekilder-mcp setup` kjører en lokal oppsettsserver på
`http://127.0.0.1:28417` og åpner den faste oppsettssiden
`https://familiekilder.github.io/familiekilder-mcp/oppsett/` på GitHub Pages.
GitHub ser IP-adressen din når nettleseren henter de statiske filene. Siden
laster ingen eksterne skript, stilark eller sporingsressurser, lagrer ingenting i
nettleseren og sender bare forespørsler til `http://127.0.0.1:28417` på din egen
maskin.

Selve veiviseren kjører direkte på oppsettssiden og styrer den lokale serveren
over loopback. Nettleserinnlogging (BankID, Vipps og innlogging hos tjenestene)
skjer fortsatt i et eget lokalt nettleservindu som Python-prosessen åpner; disse
passordene og øktene går ikke gjennom oppsettssiden. Hoopits personlige
tilgangstoken skrives derimot inn i skjemaet på oppsettssiden og sendes derfra
til `http://127.0.0.1:28417/api/token`.

Slik er grensen mellom nettleseren, oppsettssiden og den lokale serveren satt:

- **Statusrute (`GET /status`).** Eksponerer bare
  `{"app": "familiekilder-mcp", "protocol": 2}` — ingen profil, datamappe,
  tjenestestatus, innlogging eller token. Krever nøyaktig `Host`, tillater
  `Origin` bare fra `https://familiekilder.github.io` (nøyaktig opprinnelse,
  aldri `*` og aldri credentials) eller serveren selv, og avviser
  `X-Setup-Instance` dersom `Origin` er til stede.
- **CORS og sesjonsutveksling (`OPTIONS`, `POST /api/session` og `/api/*`).**
  `OPTIONS`-preflight og kryssopprinnelses-kall til `/api/*` tillates bare når
  serveren kjører på fast port `28417` uten `--local`, og utelukkende for
  nøyaktig `Origin: https://familiekilder.github.io`, nøyaktig `Host`, kjente
  API-ruter uten spørrestreng og tillatte hoder (`Content-Type`,
  `X-Setup-Token`), uten credentials. `POST /api/session` (med
  `Content-Type: application/json`) gir ut prosessens `X-Setup-Token` utelukkende
  til `https://familiekilder.github.io`. Alle andre nettsteder avvises med 403
  uten `Access-Control-Allow-Origin`. Alle øvrige `/api/*`-kall krever både
  riktig `Host`, godkjent `Origin` og per-prosess `X-Setup-Token`. Bytter
  prosessen token underveis (`403`), lukker oppsettssiden åpne dialoger og
  tømmer felter og avkryssinger før den nye profilen vises.
- **Rammevern på GitHub Pages.** GitHub Pages sender ikke `X-Frame-Options`
  eller `Content-Security-Policy: frame-ancestors`. `oppsett.js` krever derfor
  et toppnivåvindu (`window.top === window.self`) og forblir passiv uten å sende
  lokale forespørsler dersom siden lastes i en `<iframe>`.
- **Lokal reserve og navigasjonsunntak på `GET /`.** For Safari, avslått lokal
  tilgang, `--local` og opptatt port serverer den lokale prosessen fortsatt hele
  veiviseren på `http://127.0.0.1:28417/`. Toppnivå-navigasjon uten `Origin`
  (`Sec-Fetch-Site: cross-site`, `Sec-Fetch-Mode: navigate`,
  `Sec-Fetch-Dest: document`) slipper gjennom til `/`, så direktelenken fra
  oppsettssiden virker også når nettleseren blokkerer lokal `fetch`. `/` svarer
  med `Cross-Origin-Opener-Policy: same-origin`, `X-Frame-Options: DENY` og
  `frame-ancestors 'none'`, og statiske filer på den lokale serveren gir aldri
  CORS-hoder.
- **Lås og markør.** Prosesslåsen `setup` og den private markøren
  `.private/setup-server.json` (port, tilfeldig kjøre-ID, protokoll og
  kodefingeravtrykk) gjør at en ny `setup`-kommando verifiserer og gjenbruker
  en kjørende veiviser for samme datamappe i stedet for å starte en ny.
- **Installasjonsskript på GitHub Pages.** `install.sh` og `install.ps1`
  ligger på samme opprinnelse (`https://familiekilder.github.io`), kontrollerer
  at Python 3.11+ finnes, laster ned kildekoden til `./familiekilder-mcp`,
  avviser symbolske lenker og stier utenfor målmappen ved utpakking, og overlater
  resten til `scripts/setup.py`. Repoet, committen og en SHA-256-kontrollsum står
  øverst i skriptene. Kontrollsummen dekker navn og innhold for alle filene og
  kontrolleres før noe av koden kjøres. Den verner ikke mot at selve skriptet på
  GitHub Pages byttes ut. Vil du unngå hentede skript, klon repoet selv,
  kontroller koden og kjør `python3 scripts/setup.py --local` (macOS/Linux)
  eller `py scripts\setup.py --local` (Windows). Skriptet lagrer en
  tilfeldig installasjons-ID i `.private/install-id` og i brukerens lokale
  appdatamappe (`installer-state.json`), så omkjøring fra samme mappe starter
  direkte uten spørsmål bare når installasjonen er gjenkjent og uten symbolske
  lenker. Ukjente eksisterende mapper krever eksplisitt bekreftelse (`j`, eller
  `FAMILIEKILDER_REUSE_EXISTING=1` uten terminal) før noen kode i mappen kjøres.
- **Valgfri passordhjelper og BankID.** Ved vanlig innlogging skriver du
  passord og BankID-koder selv i nettleservinduet uten at programmet leser dem.
  Slår du aktivt på den valgfrie passordhjelperen (`familiekilder-mcp password
  set bankid`), lagres passordet i operativsystemets nøkkelring og fylles inn
  automatisk over den isolerte CDP-pipen bare på godkjente opprinnelser
  (`bankid.no`), og aldri på sider som nevner signering eller passordbytte.
  Finner hjelperen én passende knapp, kan den også sende skjemaet automatisk.
  Hjelperen er av som standard og anbefales å la stå av; vurder selv bruken opp
  mot BankIDs vilkår.
- **Delt Pages-opprinnelse.** Alle GitHub Pages-sider under organisasjonen
  `familiekilder` deler opprinnelsen `https://familiekilder.github.io`, som har
  CORS-tilgang til oppsetts-API-et på `127.0.0.1:28417` mens veiviseren kjører.
  Organisasjonen publiserer derfor ikke andre Pages-sider under samme opprinnelse
  uten egen sikkerhetsvurdering. Vil du unngå at nettsiden hentes fra GitHub
  Pages, bruk `--local` (`python3 scripts/setup.py --local` eller
  `familiekilder-mcp setup --local`). Hvis en veiviser allerede kjører med
  Pages-tilgang, nekter `--local` å gjenbruke den og ber deg avslutte den først.
- **Andre OS-brukere på samme maskin.** En annen OS-bruker eller et lokalt
  program på samme maskin kan kontakte `127.0.0.1:28417` mens veiviseren
  kjører, eller binde porten først. Andre lokale OS-brukere regnes som betrodde
  i første versjon.
- **Ettklikksfelle (dobbeltklikkfelle).** Navigasjonsunntaket på `/` betyr at
  ethvert nettsted kan åpne `http://127.0.0.1:28417/` i en ny fane (uten å
  kunne lese innholdet) og i teorien lure brukeren til ett klikk der, for
  eksempel på «Slå av» eller «Avslutt». Innlogging krever dialog og
  eksplisitte avkryssinger. Denne restrisikoen er kjent og godtatt i første
  versjon.
- **Lokal tolkning av ubetrodde vedlegg.** Word- og PDF-vedlegg fra andre
  foreldre, lærere og trenere konverteres lokalt med LibreOffice (`soffice`),
  Poppler (`pdftotext`/`pdftoppm`) og Pillow med prosessens rettigheter uten
  egen OS-sandkasse. LibreOffice kjøres i en engangsprofil med
  `MacroSecurityLevel=3`, deaktivert lenkeoppdatering og privat midlertidig
  mappe, men feil i selve dokumenttolkerne kjører under brukerkontoen din.
  Pillow får bare åpne JPEG, PNG, GIF og WebP, uansett hva filen heter. Bilder
  som trenger mer enn 100 MiB utpakket (et RGB-bilde på rundt 26 megapiksler), og
  Word-tekst over 8 MiB utpakket, avvises før de fyller minnet.
- **Dynamiske vedleggsverter (IST Home) og enhetsregistrering (Skolemelding).**
  IST Home laster ned vedlegg fra HTTPS-adresser i vedleggsmetadata uten fast
  vertsliste (bare offentlige IP-adresser etter DNS-kontroll, uten bearer-token
  og uten omdirigeringer). Ved innlogging sender Skolemelding OS- og
  appmetadata til portalens enhetsregistrering.
- **Bibliotekskode som ikke brukes av `familiekilder-mcp` selv.**
  Python-pakken er også laget for å kunne importeres som bibliotek av andre
  programmer. Derfor inneholder pakken intern skrivekode (`WRITE`-verktøy i
  `live_*.py` og `action_ledger.py`), utvidelseskroker i `source_server.py`
  (`build_server(..., read_only=False)`, `extensions`, `finalize`), støtte for
  `FAMILIEKILDER_HOSTED=1` (nettleserinnlogging i en isolert Xvfb-økt) og
  CLI-kommandoen `onboard --bundle` (`provider_bundle.py`,
  `provider_contract.py`). Når du kjører `familiekilder-mcp`, er lesemodus
  alltid på (`read_only=True`), `FAMILIEKILDER_HOSTED` er ikke satt, og
  `PINNED_PROVIDER_KEYS` er tom slik at `onboard --bundle` avviser alle pakker.
- **Kodeagenter under samme OS-bruker.** Hvis MCP-serveren kobles til en lokal
  kodeagent med fil- eller terminaltilgang (for eksempel Claude Code eller
  Codex), kjører agenten under samme brukerkonto som eier `.private/` og
  Python-miljøet. En slik agent begrenses ikke av MCP-serverens lesemodus.

## Granske koden selv

Før du kjører et installasjonsskript eller logger inn med BankID, kan du se
gjennom hele kildekoden lokalt uten å bruke GitHub Pages:

1. Klon repoet og sjekk hvilken revisjon du står på:
   `git clone https://github.com/familiekilder/familiekilder-mcp && cd familiekilder-mcp && git rev-parse HEAD`
   (eller `git checkout <commit>`).
2. Gransk koden — selv eller med en lokal kodeagent — **før** du installerer
   noe. Søk gjerne gjennom hele kodebasen; sentrale startpunkter er:
   - [`pages/install.sh`](pages/install.sh), [`pages/install.ps1`](pages/install.ps1),
     [`scripts/setup.py`](scripts/setup.py) og [`pyproject.toml`](pyproject.toml)
     — installasjon, utpakking, venv-oppsett og avhengigheter
   - [`src/familiekilder/setup_web.py`](src/familiekilder/setup_web.py),
     [`src/familiekilder/setup_clients.py`](src/familiekilder/setup_clients.py)
     og [`pages/oppsett/`](pages/oppsett/) — lokal veiviser, GitHub Pages-tilgang
     og klientoppsett
   - [`src/familiekilder/browser_bootstrap.py`](src/familiekilder/browser_bootstrap.py),
     [`src/familiekilder/browsers.py`](src/familiekilder/browsers.py),
     [`src/familiekilder/password_autofill.py`](src/familiekilder/password_autofill.py),
     [`src/familiekilder/login_passwords.py`](src/familiekilder/login_passwords.py)
     og [`src/familiekilder/hoopit_auth.py`](src/familiekilder/hoopit_auth.py) —
     nettleserinnlogging, signatursjekk, valgfri passordhjelper og Hoopit-token
   - [`src/familiekilder/api_transport.py`](src/familiekilder/api_transport.py),
     [`src/familiekilder/data/client-defaults.json`](src/familiekilder/data/client-defaults.json),
     [`src/familiekilder/private_state.py`](src/familiekilder/private_state.py)
     og [`src/familiekilder/live_attachments.py`](src/familiekilder/live_attachments.py)
     — nettverkskontroll, appidentitet, lokal lagring og vedleggstolking
   - [`src/familiekilder/source_server.py`](src/familiekilder/source_server.py),
     [`src/familiekilder/live_actions.py`](src/familiekilder/live_actions.py),
     [`src/familiekilder/remote_http.py`](src/familiekilder/remote_http.py),
     [`src/familiekilder/remote_auth.py`](src/familiekilder/remote_auth.py),
     [`src/familiekilder/session_move.py`](src/familiekilder/session_move.py) og
     [`src/familiekilder/deploy_fly.py`](src/familiekilder/deploy_fly.py) —
     lesemodus, intern bibliotekskode og valgfri egen vert
3. Når du er klar, start oppsettet uten GitHub Pages:
   `python3 scripts/setup.py --local` (`py scripts\setup.py --local` på Windows).

En gjennomgang gjelder bare committen du har klonet — ikke senere endringer på
`main` eller GitHub Pages. `--local` slår av GitHub Pages-tilgang og kjører fra
din lokale kopi. `scripts/setup.py` henter Python-avhengighetene fra PyPI (eller
konfigurert pakkeindeks), og bare pakkene i `requirements.lock` med riktig
SHA-256. Bildet for egen vert bygges ennå uten slik låsing.

Eksempelprompt for en lokal kodeagent:

```text
Gjør en kritisk, statisk gjennomgang av kildekoden i denne lokale klonen uten å endre filer eller røre brukerøkter.
Oppgi git-revisjonen, oppgi fil og linjenummer for hvert funn, skill verifisert kode fra antakelser, og noter kort hva du ikke kunne verifisere her.
Undersøk: installasjon og avhengigheter, utgående nettverkstrafikk, lokal lagring og innlogging (inkludert BankID og passordhjelper), lesemodus og øvrig kode i pakken, samt de største sikkerhets-, personvern- og vilkårsrisikoene.
```

## Del aldri hemmeligheter

Lim aldri inn tokens, øktfiler, callback-adresser fra innloggingen, passord,
navn på barn eller innhold fra ekte beskjeder, verken i saker, diskusjoner,
pull requests eller i den private rapporten. Beskriv feilen uten dem. Står noe
slikt i en feilmelding, bytt det ut med `…`.

Har du delt noe slikt ved et uhell, slett det med en gang. Bytt passordet hos
tjenesten, eller trekk tilbake tokenet der du laget det.

## Versjoner som får rettinger

Bare nyeste kode på `main` får sikkerhetsrettinger. Eldre versjoner rettes ikke
for seg. Se hvilken versjon du har, med `familiekilder-mcp --version`.
