# Veien til 1.0

`1.0.0rc3` er en lanseringskandidat. Den er ikke en ferdig stabil utgivelse.

## Hva 1.0 skal love

Lokal lesing og søk på Mac, med egen innlogging og en AI-klient som støtter
MCP over stdio. Python 3.11 eller nyere kreves. PDF-lesing krever Poppler, og
Word-lesing krever LibreOffice. Førstegangsoppsettet krever teknisk erfaring.

Kommandolinjen, navnene på leseverktøyene og de dokumenterte feltene i svarene
er det offentlige grensesnittet. Brytende endringer varsles med en ny
hovedversjon. Python-modulene er foreløpig interne. Endringer hos
kildetjenestene kan kreve feilrettinger selv om vårt grensesnitt står fast.

FOSS 1.0 skal bare tilby lesing og søk. Sending av meldinger, fravær og
deltakelsessvar inngår ikke. Eksisterende skrivekode beholdes som intern
bibliotekskode, men kan ikke aktiveres gjennom den selvstendige kommandolinjen eller MCP-serveren.

Oversettelse og forklaring gjøres av brukerens AI-assistent. Denne pakken gir
assistenten tilgang til kildene; den inneholder ingen egen språkmodell.

## Windows, Linux, Chrome og Edge

Innlogging kan nå også gjøres på Windows og Linux, og i Google Chrome og Microsoft
Edge i tillegg til Brave. Det er nytt, maskinelt testet og ikke prøvd med ekte
innlogging ennå. Løftet over gjelder Mac til innlogging, liste, meldingsdetalj
og vedlegg er bekreftet på de andre systemene og nettleserne, slik punktene
under krever per tjeneste.

## Prøveordning og valgfrie tillegg utenfor 1.0

Kjerneområdet i 1.0 er lokal MCP over stdio med standardprofil og innebygd
appoppsett. Disse delene ligger i pakken, men inngår ikke i 1.0-løftet og
blokkerer ikke utgivelse:

- **[HTTP og egen vert (`remote`, `deploy fly`)](alltid-pa.md) – prøveordning.**
  Den første prøven på en ekte Fly-vert bekreftet utrulling, flytting av
  innloggingen for Spond, tilkobling fra Claude og ChatGPT på nett og iPhone og
  fra Codex CLI, en planlagt skykjøring og Word-vedlegg. Kildene med
  BankID-innlogging og drift over tid må fortsatt bekreftes særskilt; se
  [Prøvd på ekte vert](alltid-pa.md#prøvd-på-ekte-vert).
- **[Profiler (`--profile`) og passordhjelper (`password`)](personal-profiles.md)
  – valgfritt.** Trengs ikke for vanlig oppsett; passordhjelperen er av som
  standard.
- **Signerte providerpakker (`onboard`) – avansert/internt.** Den åpne pakken
  har ingen innebygde nøkler for providerpakker; bruk innebygd oppsett eller
  egen klientfil.
- **Intern skrivekode i biblioteket.** Kan ikke slås på fra den selvstendige
  CLI-en eller MCP-serveren.

## Før stabil utgivelse

- Den selvstendige CLI-en og MCP-serveren avviser skriving, også fra eldre
  profiler. Den lokale oppsettsveiviseren må kontrolleres med en ny profil.
- En ny bruker må kunne skaffe og importere klientkonfigurasjon uten tilgang
  til utviklerens maskin eller private oppsett. Det er løst for Vigilo,
  Skolemelding, Spond og IST Home, som har innebygd appidentitet, for Flyt, der
  veiviseren spør om kommune, og for Hoopit, der brukeren lager et token selv.
  Se [klientoppsett](klientoppsett.md).
- Innlogging, liste, meldingsdetalj og ett vedlegg må bekreftes per tjeneste som
  skal omtales som klar. Bruk egen konto, eller en uttrykkelig avtalt testkonto,
  og noter versjon, dato og resultat uten personopplysninger. Testene i repoet
  gir ikke denne bekreftelsen, og det gjør heller ikke et innebygd oppsett.
  Ingen ekte skrivehandling trengs for leseløftet.
- Den tekniske sjekken under må bestå på Python 3.11 og 3.14 på Mac.
- Standardinstallasjonen (`install.sh` og `install.ps1`) må knyttes til
  committen som utgis. Se [Knytt installasjonen til en commit](#knytt-installasjonen-til-en-commit).
- Velg utgiverkonto og kanal. Ved publisering under separat identitet må
  også eiernavn, historikk og offentlige lenker være vurdert. Et tomt
  forfatterfelt i pakken endrer ikke eieren av GitHub-repoet.

Felles publiseringsdato eller stort funksjonsomfang er ikke et krav. Tjenester
som mangler fungerende oppsett eller bekreftelse, må merkes som utprøvende.

## Teknisk sjekk

Installer [uv](https://docs.astral.sh/uv/getting-started/installation/) og kjør
fra prosjektmappen:

```sh
python3 scripts/check-release --python python3.11
python3 scripts/check-release --python python3.14
```

Sjekken bygger wheel og kildepakke fra en ren kopi, fjerner lokale fileiernavn
fra kildepakken, installerer wheelen i et nytt miljø og kjører alle testene
mot den installerte pakken. MCP-testen starter serveren med en tom profil og
utfører et verktøykall. Ingen ekte kildetjenester kontaktes. Resultater og
bygde pakker legges i `dist/`; de sendes ingen steder.

GitHub-workflowen kjører samme sjekk på Linux og Windows med begge Python-versjonene,
ved hver push til `main` og hver PR. Tagger starter ingen egen kjøring, fordi
de peker på en commit som alt er kontrollert fra `main`.
Den publiserer ikke pakker og trenger ingen publiseringsnøkkel.

## Knytt installasjonen til en commit

`install.sh` og `install.ps1` henter én bestemt commit og kontrollerer en
SHA-256-sum av alle filene før de kjører noe. Et skript kan ikke inneholde
summen av committen det selv ligger i, så det gjøres i to steg:

1. Commit koden og push den til GitHub.
2. Kjør `python3 scripts/pin-installer COMMIT`, og commit de to skriptene.

Bruk `--repository EIER/NAVN` når koden skal hentes fra et annet repo, for
eksempel en fork. `python3 scripts/pin-installer --check` kontrollerer verdiene.
Nye brukere får ikke endringer på `main` før skriptene er knyttet til en nyere
commit. Slett ikke committen fra GitHub så lenge skriptene peker på den.

## Oppdater avhengighetene

`requirements.lock` låser alle pakkene, også de indirekte, med SHA-256. Endrer du
en versjon i `pyproject.toml` eller `requirements-build.in`, lager du filen på nytt:

```sh
uv pip compile pyproject.toml requirements-build.in --universal \
  --python-version 3.11 --generate-hashes -o requirements.lock
```

`tests/test_dependency_lock.py` feiler hvis filene ikke stemmer overens.

## Når punktene er oppfylt

1. Sett `version` i `pyproject.toml` og `__version__` i pakken til `1.0.0`.
2. Oppdater endringsloggen og kjør den tekniske sjekken på nytt fra riktig commit.
3. Publiser fra den valgte kontoen og merk samme commit med `v1.0.0`.
4. Hvis pakken legges på PyPI, bruk den faktiske repo-adressen i pakkemetadata
   og kontroller README-lenkene der. Bruk PyPIs
   [Trusted Publishing](https://docs.pypi.org/trusted-publishers/) for CI-publisering.

En stabil utgivelse skal ikke flyttes til en annen commit. Feil rettes i en
ny versjon, for eksempel `1.0.1`.
