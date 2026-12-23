# Ukeplan

Ukeplan er en liten nettside for én familie. Den samler det dere må huske fra
kalendere, barnehage og fritidsaktiviteter på ett sted, og kan stå på telefonen,
et nettbrett eller en skjerm på kjøkkenet.

Ukeplan er et eksempel bygget ved siden av familiekilder-mcp. Den bruker ikke
MCP-serveren, men leser de samme typene kilder direkte og viser dem som en tavle.
Koden er skrevet for én familie og er ikke prøvd av andre.

## Hva den viser

- **I dag og de neste sju dagene**, og «Viktig fremover» for det som ligger lenger frem.
- **Dagens oppsummering**: tre til seks punkter skrevet av Claude.
- **Meldinger** fra KidPlan-tavla og Spond, med vedlegg lagret i appen.
- **Samtaler** i KidPlan og Spond.
- **Barnehageuka**: ukeplanen per barn fra KidPlan.
- **Middag**: én linje per dag, med forslag for tomme dager.
- **Vær** fra MET Norge.

## Kilder

| Kilde | Slik hentes den | Innlogging |
| --- | --- | --- |
| Google Kalender | Googles API | Google-konto, se [Google-innlogging](docs/google-innlogging.md) |
| Andre kalendere | Kalenderlenke (ICS) i `feeds` | Ingen |
| KidPlan | Nettsidene foreldre ser på app.kidplan.com | Brukernavn og passord, skrives inn på tavla |
| Spond | Appens eget API | E-post og passord som hemmeligheter, pluss engangskode på tavla |
| Skolekalender i Oslo | Skolens åpne kalenderside på osloskolen.no | Ingen |
| MET Norge | Åpent API | Ingen |

Skolemelding og Vigilo er forberedt i `tavle/sources/`, men virker ikke. Begge
krever BankID, og filene beskriver bare det som er kjent.

Koblingene til KidPlan og Spond er uoffisielle. De kan slutte å virke uten
varsel og kan stride mot tjenestenes vilkår.

## Bare lesing som standard

Ukeplan leser. Den markerer ingenting som lest i KidPlan eller Spond.

Det finnes én skrivehandling: å svare i en samtale. Den er av som standard og
slås på med `"allow_replies": true` i oppsettet. Da kan familiemedlemmer sende
ett svar om gangen fra tavla, med bekreftelse før sending og høyst tolv
meldinger i timen. Inviterte gjester kan aldri sende.

## Personvern

- Innhold fra kildene lagres i en SQLite-fil på serveren (`/data`).
- Med en Anthropic-nøkkel sendes meldingstekst, vedleggstekst og kalenderinnhold
  til Anthropic for å lage oppsummering, tolke meldinger og foreslå middag. Uten
  nøkkel er disse delene av.
- Meldingene inneholder navn på egne og andres barn. Tenk over hvem dere gir tilgang.
- Legg aldri `config.json`, `.env` eller innhold fra `data/` i Git.

## Kjør lokalt

```sh
python -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python app.py
```

Siden åpner på http://127.0.0.1:8765 med oppdiktede eksempeldata til det finnes
en `config.json`. Kopier `config.example.json` og fyll inn.

Testene bruker bare oppdiktede data og kontakter ingen tjeneste:

```sh
.venv/bin/pip install pytest
.venv/bin/python -m pytest tests
```

## Oppsett

Oppsettet er ett JSON-dokument. Det leses fra miljøvariabelen `TAVLE_CONFIG_JSON`,
ellers fra `/data/config.json` eller `config.json`.

| Nøkkel | Betydning |
| --- | --- |
| `children` | Barna: `name`, `age`, `color` og `aliases` (lag eller klasse, som «3B») |
| `weather` | `lat`, `lon` og `place` |
| `admins` | Google-kontoer som kan gi andre tilgang |
| `allowed_emails` | Google-kontoer med full bruk |
| `calendar_account` | Kontoen som gir tavla lesetilgang til Google Kalender |
| `google_calendars` | Kalendere som leses: `id`, `name`, `label`, og eventuelt `routine` (mønster for faste vakter) |
| `feeds` | Kalenderlenker: `name`, `label`, `url` |
| `school_calendars` | Skolekalender på osloskolen.no: `key`, `name`, `url`, `from` |
| `spond`, `kidplan` | `{"enabled": true}` slår kilden på |
| `allow_replies` | `true` lar familien svare i samtaler fra tavla |
| `refresh_minutes` | Hvor ofte kalenderne hentes når tavla er i bruk |

Hemmeligheter settes som miljøvariabler, aldri i oppsettet:

| Variabel | Brukes til |
| --- | --- |
| `TAVLE_SECRET` | Signering av innloggingskapsler |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `TAVLE_BASE_URL` | Google-innlogging og kalender |
| `SPOND_EMAIL`, `SPOND_PASSWORD` | Spond |
| `ANTHROPIC_API_KEY` | Oppsummering, meldingstolking og middagsforslag |
| `TAVLE_INGEST_TOKEN` | Valgfritt: la et skript legge inn hendelser på `/api/ingest` |
| `TAVLE_PASSWORD` | Bare uten Google-innlogging: ett felles passord |

## På Fly.io

```sh
fly launch --no-deploy --copy-config --name <navn>
fly volumes create tavle_data --size 1
fly secrets set TAVLE_SECRET=... TAVLE_BASE_URL=https://<navn>.fly.dev TAVLE_CONFIG_JSON="$(cat config.json)"
fly deploy
```

Oppsettet i `fly.toml` bruker én liten maskin med 512 MB minne som står på hele
tiden. Tavla henter bare fra kildene når noen har den åpen.

## Telefon, nettbrett og skjerm

- På telefon vises én del om gangen: I dag, I morgen, Uka og Fremover. Siden kan
  legges på Hjem-skjermen.
- På nettbrett vises to kolonner i begge retninger.
- «Skjermmodus» nederst på siden fyller skjermen, viser klokka og ber nettleseren
  holde skjermen på.
- Overganger kan slås av per enhet med `?fx=0` bak adressen, og for alle med
  konstanten `MOTION` øverst i `static/app.js`.

## Hvor ofte kildene kontaktes

| Kilde | Høyst |
| --- | --- |
| Google Kalender og kalenderlenker | Hver halvtime |
| Spond | Én gang i timen |
| KidPlan | Hver tredje time |
| Skolekalender | Én gang i døgnet |

Hver kilde bruker én økt som gjenbrukes. Tavla logger ikke inn på nytt for hver henting.
