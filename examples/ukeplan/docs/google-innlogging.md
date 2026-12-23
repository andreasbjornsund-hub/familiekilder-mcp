# Google-innlogging og Google Kalender

Ukeplan bruker Google til to ting:

1. **Innlogging.** Bare Google-kontoene dere lister opp, kommer inn på tavla.
2. **Kalender.** Én konto gir tavla lesetilgang til kalenderne dere vil vise.

Begge deler bruker samme OAuth-klient i Google Cloud. Oppsettet tar omtrent et
kvarter og gjøres én gang.

## Det du trenger

- En Google-konto som kan opprette et prosjekt i Google Cloud. Det koster ingenting.
- Adressen tavla skal ha, for eksempel `https://<navn>.fly.dev`.

## 1. Lag prosjektet

1. Gå til [console.cloud.google.com](https://console.cloud.google.com) og lag et
   nytt prosjekt, eller velg et du har.
2. Åpne **APIs & Services > Library**, søk opp **Google Calendar API** og trykk
   **Enable**.

## 2. Sett opp samtykkeskjermen

1. Åpne **Google Auth Platform** (eldre navn: OAuth consent screen).
2. Velg **External**, og gi appen et navn og en kontaktadresse.
3. Publiser appen til **In production**.

Det siste steget er viktig. Står appen i **Testing**, utløper kalendertilgangen
etter sju dager, hver gang.

Appen blir stående som «ikke verifisert». For en privat app betyr det bare en
advarsel første gang hver konto godkjenner, og en grense på hundre brukere.

## 3. Lag OAuth-klienten

1. Åpne **Clients** (eldre navn: Credentials) og velg **Create client**.
2. Type: **Web application**.
3. Under **Authorized redirect URIs**, legg inn:

   ```text
   https://<navn>.fly.dev/auth/callback
   ```

   Adressen må stemme tegn for tegn med `TAVLE_BASE_URL` pluss `/auth/callback`.
   For lokal prøving kan du legge til `http://localhost:8765/auth/callback`.
4. Kopier **Client ID** og **Client secret**.

## 4. Gi verdiene til tavla

Sett dem som hemmeligheter. Legg dem aldri i Git eller i `config.json`.

```sh
fly secrets set GOOGLE_CLIENT_ID=... GOOGLE_CLIENT_SECRET=... TAVLE_BASE_URL=https://<navn>.fly.dev
```

Når disse er satt, er innlogging med felles passord slått av.

## 5. Bestem hvem som slipper inn

I oppsettet (`config.json` eller `TAVLE_CONFIG_JSON`):

```json
{
  "admins": ["forelder1@example.com"],
  "allowed_emails": ["forelder1@example.com", "forelder2@example.com"]
}
```

Det finnes tre roller:

| Rolle | Hvem | Kan |
| --- | --- | --- |
| Administrator | `admins` | Alt, og gi andre tilgang under «Tilgang» nederst på tavla |
| Familie | `allowed_emails` | Alt unntatt å styre tilgang |
| Gjest | De en administrator legger til på tavla | Se tavla, ikke endre noe |

En gjest som fjernes fra listen, blir logget ut neste gang siden henter noe.
Adressen må være den personen faktisk logger inn hos Google med.

## 6. Koble til kalenderne

Kalenderne leses gjennom én konto, `calendar_account`. Den trenger lesetilgang
til hver kalender som skal vises.

1. Velg kontoen, for eksempel en av foreldrene eller en egen familiekonto.
2. Del de andre kalenderne med den kontoen i Google Kalender:
   **Innstillinger > kalenderen > Del med bestemte personer**, med rettigheten
   **Se alle aktivitetsdetaljer**.
3. List kalenderne i oppsettet:

   ```json
   {
     "calendar_account": "forelder1@example.com",
     "google_calendars": [
       {"id": "forelder1@example.com", "name": "forelder1", "label": "Forelder 1 sin kalender"},
       {"id": "forelder2@example.com", "name": "forelder2", "label": "Forelder 2 sin kalender"}
     ]
   }
   ```

4. Logg inn på tavla og trykk **Koble til Google Kalender** nederst. Godkjenn
   som `calendar_account`. Du kan være logget inn på tavla som en annen konto;
   det er bare godkjenningen som må komme fra `calendar_account`.

Tavla ber bare om lesetilgang (`calendar.readonly`). Den lagrer en
fornyelsesnøkkel i `/data/google_token.json` og henter kalenderne hver halvtime
når tavla er i bruk.

Hendelser som finnes i flere av kalenderne samme dag med samme tittel, vises én
gang. En hendelse som heter «Middag: taco», blir dagens middag i stedet for en
vanlig rad.

## Når må dere godkjenne på nytt?

Vanligvis aldri, så lenge appen står i **In production**. Det må gjøres på nytt
hvis

- noen fjerner appens tilgang i Google-kontoens sikkerhetsinnstillinger
- tilgangen står ubrukt i seks måneder
- klienthemmeligheten byttes eller klienten slettes

Da viser tavla lenken **Koble til Google Kalender** igjen.

## Feilsøking

| Det du ser | Årsak |
| --- | --- |
| «redirect_uri_mismatch» hos Google | Adressen i steg 3 stemmer ikke med `TAVLE_BASE_URL` |
| «Denne Google-kontoen har ikke tilgang» | Adressen står ikke i `admins`, `allowed_emails` eller gjestelisten |
| «Kalender: logg inn som …» | Godkjenningen kom fra en annen konto enn `calendar_account` |
| Kalenderne forsvinner etter en uke | Appen står i **Testing**; publiser den |
| En kalender er tom | Den er ikke delt med `calendar_account`, eller `id` er feil |
