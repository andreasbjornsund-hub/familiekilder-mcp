# Endringer

## Ikke utgitt

- Sikkerhet: Pillow er oppdatert til 13.0.0, som retter kjente sårbarheter i bildetolkingen. Bildevedlegg leses bare som JPEG, PNG, GIF eller WebP, uansett hva filen heter.
- Sikkerhet: bilder og Word-tekst som ville fylt minnet, avvises før de pakkes ut. Grensen er rundt 26 megapiksler for et vanlig bilde.
- Sikkerhet: installasjonsskriptene henter én bestemt commit og kontrollerer SHA-256 før noe kjøres. `scripts/setup.py` og `scripts/bootstrap-local-venv` installerer bare pakkene i `requirements.lock` ([utgivelse](docs/release.md#knytt-installasjonen-til-en-commit)).
- Flyt: en kalenderhendelse som oppgir flere vedlegg (`attachmentCount`) enn de som kunne listes, merkes nå som ufullstendig i stedet for å se komplett ut ([Flyt](docs/flyt.md)).
- Ny fast oppsettsside på `https://familiekilder.github.io/familiekilder-mcp/oppsett/` og fast lokal port `28417` for `familiekilder-mcp setup` (`--local` og `--port` for lokal reserve; se [Kom tilbake til oppsettet](docs/kom-i-gang.md#kom-tilbake-til-oppsettet)).
- Veiviseren viser nå hvilke av Claude Desktop, Claude Code og ChatGPT / Codex som finnes på maskinen, med «Koble til» og «Koble fra» (inkludert støtte for Claude Code i `~/.claude.json`).
- Gmail er fjernet; bruk assistentens egen Gmail-tilkobling i stedet. Eldre profiler med Gmail starter som før.
- Spond-innloggingen fortsetter automatisk så snart du er logget inn i nettleservinduet, med «Jeg er logget inn» / Enter som reserve.
- Hoopit bruker nå personlig tilgangstoken mot Hoopits offisielle API; gamle verktøy for chatter, vedlegg, varsler og skriving er fjernet for Hoopit ([Hoopit](docs/hoopit-ingestion.md)).
- Støtte for Windows og Linux i tillegg til macOS, samt Google Chrome og Microsoft Edge i tillegg til Brave (maskinelt testet; ennå ikke prøvd med ekte innlogging på Windows/Linux, se [nettleseren](docs/kom-i-gang.md#nettleseren)).
- Lagrede passord bruker nå Legitimasjonsbehandling på Windows og Secret Service på Linux (enhetstestet).
- `familiekilder-mcp deploy fly --word` legger til LibreOffice og 512 MB swap for Word-vedlegg på egen Fly.io-vert ([alltid-på-oppsettet](docs/alltid-pa.md#word-vedlegg-på-verten)).
- LibreOffice bruker nå vedleggets private arbeidsmappe for midlertidige filer.
- Ny side med [prompter som virker](docs/oppskrifter.md).
- Offentlig CI (`Kontroller pakken`) kjører på både Linux og Windows, og tekstfiler leses/skrives alltid med eksplisitt UTF-8-tegnsett.
- Internt: støtte for eksterne tjenester via `sources.register` ([tjenester utenfor pakken](docs/adding-a-service.md#tjenester-utenfor-pakken-internt-api)).
- Windows: opprydding av midlertidige vedleggsmapper sender ikke lenger et avbruddssignal (Ctrl-C) til serveren etter at et vedlegg er lest.
- Flyt leser nå vedlegg på barnehagebeskjeder: listen bygger vedlegg fra søkeradenes ID og filnavn uten detaljoppslag, og nedlasting henter fersk signert adresse på `scdn.barnehage.visma.no` via beskjedens detaljrute utenom snapshot-mellomlagring, med krav om HTTP 200 og ikke-tom kropp.
- Flyt (atferdsendring): vedleggsnedlasting fra API-verten (`api.guardian.mobile.skole.visma.no`), som aldri er observert, er fjernet og gir nå en tydelig feil; bearer-token og `Customer-Key` sendes aldri på vedleggsnedlasting, bare på lesekall mot API-verten ([Flyt](docs/flyt.md)).

## 1.0.0rc3

- Prøveordning for egen Linux-vert, utenfor løftet for 1.0: lesende MCP over
  streamable HTTP med OAuth, eierkode, roterende refresh-token, kryptert
  flytting av innlogginger fra Mac og veiledet Fly.io-oppsett med
  `familiekilder-mcp deploy fly`. Lokal stdio er fortsatt standard. Prøvd
  17. november 2026 på en ekte Fly-vert: utrulling, stopp og start ved kall,
  flyttede innlogginger for Spond og Hoopit, lesing på verten og tilkobling fra
  Claude på nett og Codex CLI. ChatGPT på nett og Claude på mobil er ennå ikke
  prøvd, og heller ikke de andre kildene på verten. Se
  [alltid-på-oppsettet](docs/alltid-pa.md).
- Tre feil som den ekte prøven avdekket, er rettet. `deploy fly` fant ikke
  Dockerfile med `flyctl` v0.5.11, så bygget feilet. Når Fly stopper en ubrukt
  maskin, avslutter serveren nå rolig med status 0 uten traceback i loggen,
  også ved SIGTERM. Godkjenningssiden stoppet Brave og Chrome fra å sende
  svaret tilbake til assistenten etter «Godkjenn» eller «Avvis», så ingen
  tilkobling gjennom nettleseren kunne fullføres. Nå kan siden sende svaret til
  akkurat den adressen assistenten oppga, og ingen andre steder. Sender du
  skjemaet en gang til etter svaret, står det nå at forespørselen allerede er
  besvart, ikke at den er utløpt.
- Veiviseren logger inn med ett klikk. Vigilo, Skolemelding, Spond, Hoopit og
  IST Home har innebygd appidentitet fra leverandørens offisielle app, så
  «Logg inn» trenger ingen oppsettsfil. Flyt spør om kommune i
  innloggingsdialogen, og Gmail trenger fortsatt din egen Google-fil.
  «Legg til oppsett» og «Oppsett og innlogging» er fjernet fra veiviseren;
  andre oppsettsfiler importeres med kommandolinjen. Se
  [klientoppsett](docs/klientoppsett.md).
- I veiviseren kan du velge en annen kommune for Flyt og en annen Google-fil
  for Gmail før du logger inn. Med en lagret Flyt-innlogging bytter du kommune
  med «Logg inn på nytt»; da logges du ut av Flyt først.
- Et klientoppsett som veiviseren har lagt inn fra pakkens innebygde oppsett,
  byttes nå ut av seg selv når en nyere pakke har et nyere. Det skjer når
  veiviseren åpnes og når MCP-serveren starter. Oppsett du har importert eller
  endret selv, byttes aldri, og innloggingen slettes ikke. Et oppsett
  veiviseren la inn i 1.0.0rc1 eller 1.0.0rc2 (i praksis Spond), har ikke merke
  og behandles som ditt eget. Se
  [klientoppsett](docs/klientoppsett.md#nytt-innebygd-oppsett-etter-en-pakkeoppdatering).
- Flyt velger bare en kommune når navnet er likt navnet i Flyts kommuneliste
  («kommune» på slutten kan sløyfes) eller organisasjonsnummeret stemmer. Før
  kunne en del av et navn velge en annen kommune med et lignende navn. Nå får du
  i stedet forslag med organisasjonsnummer, og ingenting lagres.
- Forespørsler til tjenestene oppgir ikke lenger pakkens navn i User-Agent.
  Alle kilder sender samme User-Agent som Brave eller Chrome på maskinen, med
  Chromium-versjonen fra den installerte nettleseren.
- Pakkesjekken på GitHub kjører nå på Linux med Python 3.11 og 3.14.

## 1.0.0rc2

- Ny kilde: Flyt (Flyt Foresatt fra Visma) for barnehage. Leser beskjeder,
  dagbok, meldinger, kalender, fravær og inn- og utsjekk, med vedlegg og bilder.
  Bare lesing; ingenting merkes som lest. Velg kommune med en oppsettsfil som
  `{"municipality": "Kommunenavn"}`, og logg inn med `auth flyt browser-login`.
  Prøvd mot en ekte barnehagekonto. Skole og SFO kommer senere.
- Innlogging gjennom Android over ADB (`android-login` og `android-device`) er
  fjernet. Logg inn i Brave med `browser-login` eller `browser-bootstrap`.
  Pakken trenger ikke lenger `websocket-client`.
- Veiledningen for nye tjenester forklarer hvordan du kartlegger tjenesten,
  begrenser kallene til lesing, holder listen og `get_item` like og tester mot
  egen konto.

## 1.0.0rc1

Første lanseringskandidat for familiekilder-mcp.

- Lokal MCP-server og kommandolinje for å lese beskjeder, aktiviteter og vedlegg.
- Egen innlogging, private profiler og mellomlagring på maskinen din.
- `familiekilder-mcp --version` viser pakkens versjon uten å åpne profilen.
- MCP-serveren oppgir samme versjon som pakken.
- Kort norsk introduksjon og egen oppsettsveiledning.
- Lanseringssjekk som bygger pakken, installerer den separat og kjører testene
  mot den installerte pakken, inkludert en faktisk MCP-tilkobling.
- Lokal webveiviser for oppsettsfiler, innlogging og tilkobling til Claude
  Desktop og lokal ChatGPT / Codex. Start med `scripts/setup`.
- Spond klargjøres uten en oppsettsfil; IST Home kan hente oppsettet fra egen Mac-app.
- Den selvstendige serveren tilbyr bare lesing, også med eldre skriverettigheter.
- Den selvstendige CLI-en bruker egen datarot, `familiekilder-mcp`. Eldre profiler
  kan fortsatt brukes med en eksplisitt `--root`.

Før stabil 1.0 gjenstår oppsett og praktisk kontroll som beskrevet i
[lanseringsplanen](docs/release.md).
