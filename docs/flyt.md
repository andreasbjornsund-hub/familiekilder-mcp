# Flyt: innlogging og lesing

Flyt Foresatt er Vismas app for foresatte i barnehage, skole og SFO. Integrasjonen
bruker de samme API-rutene som Flyt Foresatt-appen for Android, og leser bare.
Innlogging og lesing av barnehage er prøvd mot en ekte konto i Oslo kommune
13. november 2026. Resultatet stemte med appen: beskjeder, dagbok med alle
bilder, kalender, meldingstråd, fravær og inn-/utsjekk.

**Innlogging.** Du velger kommune først. I veiviseren skjer det i
innloggingsdialogen. Er kommunen lagret fra før, står den ferdig utfylt. Har du
valgt feil kommune, velger du en annen i feltet før du logger inn; det nye valget
erstatter det lagrede. Samme kommune som før slås ikke opp på nytt.

Har Flyt en lagret innlogging, bytter du kommune med «Logg inn på nytt». Velg
den nye kommunen og kryss av for «Erstatt den eksisterende innloggingen».
Veiviseren slår først opp kommunen. Finnes den ikke, eller kan listen ikke
hentes, endres ingenting. Ellers logges du ut av Flyt med en gang, den nye
kommunen lagres, og innloggingen starter. En innlogging hører til én kommune,
så den gamle kan ikke beholdes. Avbryter du den nye innloggingen, er du logget
ut og har den nye kommunen lagret. Dialogen sier fra om dette når du velger en
annen kommune. Avbryter du før utloggingen, endres ingenting. Med samme kommune
gjelder det vanlige: den gamle innloggingen beholdes til den nye er fullført.
«Slå av» i veiviseren sletter ikke innloggingen. Fra
kommandolinjen importerer du en fil med `{"municipality": "Kommunenavn"}` (eller
organisasjonsnummeret) med `auth flyt configure --client-file`. Navnet må være
likt navnet i Flyts kommuneliste; «kommune» på slutten kan sløyfes. Ligner navnet
bare på noen i listen, lagres ingenting, og du får forslag med
organisasjonsnummer. Kommunelisten
(`GET https://api.guardian.mobile.skole.visma.no/v1/municipalities`) er åpen og
krever ikke innlogging. Valget lagres i `.private/credentials/flyt-client.json`:
organisasjonsnummer, kundenavn (`customerName`), visningsnavn og
innloggingskontekst (`vismaConnectClientContext`). Innloggingen går til Visma
Connect med Authorization Code og PKCE (S256), og Visma Connect sender deg videre
til ID-porten. Kommunen følger med som `client_context` (kontekstverdien fra
listen, uendret) og `onbehalfof=vismaflytskole-<organisasjonsnummer>`. For Oslo
har kontekstverdien et annet nummer enn organisasjonsnummeret, og innloggingen
virket med nettopp denne kombinasjonen. ID-porten med BankID ba om fødselsnummer
i nettleseren, godkjenning i BankID-appen og deretter BankID-passordet i
nettleseren. ID-tokenet fra tokenutvekslingen må ha `iss` lik
`https://connect.visma.com`, appens klient-ID i `aud` og samme `nonce` som
innloggingen sendte; ellers lagres ingenting, og innloggingen må startes på nytt.
Signaturen kontrolleres ikke, siden tokenet kommer rett fra tokenendepunktet.
Etter tokenutvekslingen åpner integrasjonen én økt hos Flyt med
`POST v2/session` (`deviceId`, `osType`), slik appen gjør. Svaret er bare
status per system (`{"school": 3, "kindergarten": 1}` for en konto med bare
barnehage), uten økt-ID i svar eller hodefelt. Enhets-ID-en er tilfeldig og lagres i
`flyt-device.json`. Tokenene fornyes med Visma Connects `refresh_token` én gang
ved HTTP 401; et nytt refresh-token erstatter det gamle, og uten nytt beholdes
det gamle. Kontoidentiteten lagres bare som et SHA-256-avtrykk av `sub`.

**Hodefelt.** Hvert lesekall mot API-verten har `Authorization: Bearer`,
`Customer-Key` (kommunens `customerName`, for eksempel `oslo`) og
`Accept-Language: nb-NO`. Lesing virker uten `Session-Id`; integrasjonen sender
den bare hvis `v2/session` en gang returnerer en økt-ID. Bearer-token og
`Customer-Key` sendes bare til API-verten og bare på lesekall, aldri ved
vedleggsnedlasting. Dagbokbilder og beskjedvedlegg ligger på
`scdn.barnehage.visma.no` som signerte CloudFront-lenker (`Policy`,
`Signature`, `Key-Pair-Id`, og for beskjedvedlegg også `d` og
`isMetadataRemoveEnabled`; gyldige i rundt ett døgn for dagbokbilder). De hentes
uten token og uten Flyt-hodefelt, slik appen gjør; en utløpt lenke krever et
nytt oppslag. Andre verter avvises — også API-verten, siden ingen vedleggssti
der er observert (atferdsendring: tidligere ble API-verten godtatt for vedlegg,
nå gir den en tydelig feil). Nedlastingen krever HTTP 200 og ikke-tom kropp,
følger ikke omdirigeringer og stoler ikke på filsvarets `Content-Type`-hodefelt
(som er observert med den ugyldige verdien `image/[object Object]`).

**Lesing.** For hver barnehageplass (`kindergartenData.placementId` fra
`GET v1/children`):

| Innhold | Rute | Elementtype |
|---|---|---|
| Beskjeder | `POST vfk/v1/children/{plass}/announcements/search`, `GET vfk/v1/children/{plass}/announcements/{id}` (bare ved nedlasting av vedlegg) | `announcement` |
| Dagbok | `POST vfk/v1/children/{plass}/diary-posts/search`, `GET .../diary-posts/{id}` for innlegg med bilder | `announcement` (emne «Dagbok») |
| Meldinger | `GET vfk/v1/children/{plass}/messages?Count=25&FromMessageId=` | `message` |
| Kalender | `POST .../calendar/events/counts`, `POST .../calendar/events/search` per dag, `POST vfk/v2/children/{plass}/calendar/events/{id}` | `event` |
| Fravær | `POST vfk/v1/children/{plass}/absences/search` | `absence` |
| Inn-/utsjekk | `POST vfk/v1/children/{plass}/attendances/search` (50 per side) | `attendance` (emne «Inn-/utsjekk») |

Barna leses fra `kindergartenData` i `GET v1/children`: `placementId` er nåværende
plass, og `placements` lister alle plassene (den nåværende også). Alle plassene
leses.

Det integrasjonen tar hensyn til fra ekte svar:

- Dagboksøket viser bare det første bildet, og bare som miniatyr
  (`thumbnailUrl`, 150x150). Detaljoppslaget har alle bildene med `previewUrl`
  (1920x1920), så integrasjonen henter detaljen for hvert innlegg med bilder i
  vinduet (høyst 200 per kjøring). `get_item` for dagbok er ett detaljoppslag.
  Listen bygger et innlegg med bilder fra detaljen alene, ikke blandet med
  søkeraden, så listen og `get_item` gir samme element og samme innholdshash.
  Uten bilder brukes søkeraden; den hadde de samme feltene som detaljen.
- `get_item` for en kalenderhendelse søker først på forekomstens norske dato og
  så på UTC-datoen. En heldagshendelse starter kl. 22 eller 23 UTC dagen før.
- Beskjedsøket svarer `totalCount: 0` ved siden av ekte rader. Totalen avslutter
  derfor bare blaingen når den er minst like stor som det som allerede er lest;
  ellers stopper en side som ikke er full. På uleste beskjeder mangler nøkkelen
  `seenDate` i søkeraden (den finnes bare på leste rader).
- Vedleggsrader i beskjedsøket har bare `id` og `fileName`, ikke `url`. Listen
  bygger vedleggsmetadata fra `{id, fileName}` uten detaljoppslag, og offentlige
  metadata inneholder ingen `url`. Tvetydige eller ufullstendige vedleggslister
  (duplikat kilde-ID, ugyldige rader eller `hasAttachments: true` med tom liste)
  merker beskjeden med `content_complete=false`, og duplikate kilde-ID-er
  utelates fra nedlasting.
- Først når et beskjedvedlegg skal lastes ned, kalles
  `GET vfk/v1/children/{plass}/announcements/{id}` uten spørringsparametere og
  utenfor snapshot-mellomlagring (`memo_read`), så detaljsvaret og signerte
  lenker aldri lagres i snapshot eller cache. Før nedlasting kontrollerer
  koblingen at beskjed-ID-en stemmer og at detaljen har nøyaktig én vedleggsrad
  med forventet ID, uendret `fileName` og en godkjent HTTPS-adresse på
  `scdn.barnehage.visma.no`. Reserverte navn (`search`, `unread-count`, `seen`,
  `badges`) avvises som beskjed-ID før nettverk.
- Kalenderens `counts` tar ikke med dagen i `to`. Integrasjonen sender derfor
  midnatt etter siste dag (`to=2026-12-02T00:00:00Z` for et område som slutter
  1. desember). Samme dag i `from` og `to` gir «Date range is invalid».
  `childIds` er barnets `childId`, ikke plass-ID-en.
- Søkene kommer nyeste først. Tidspunkter er UTC med eller uten
  millisekunder.

Søkene er `POST`, men leser bare. `flyt.READ_ROUTES` lister metode og eksakt
sti for hver lesing; alt annet stoppes før nettverket. Det gjelder blant annet
`PUT .../announcements/{id}/seen` og `POST .../messages/seen` (merker som lest),
`POST .../messages` (sender), fravær (`POST/PUT/DELETE .../absences`), samtykker,
`register-device` og `DELETE v2/session`. Lesing endret ikke ulest-status:
`GET v1/children/badges` og `.../announcements/unread-count` var like før og
etter lister, detaljoppslag og bildenedlasting, og `seenDate` på beskjedene var
uendret. Beskjedens detalj-GET (`GET vfk/v1/children/{plass}/announcements/{id}`)
brukes bare ved nedlasting av beskjedvedlegg, og ikke ved listing.

Belegg for beskjedvedlegg (14. desember 2026):

- **Appundersøkelse** (dekompilerte Android-pakker, ikke kjørt): `com.flyt.foresatt`
  1.0.7 (base-APK SHA-256
  `525f7d7ae80963f54f868e54597c326040811768473412358b3e454fea6f525e`) og
  kryssjekk mot `com.visma.mykindergartenguardian` 1.2.26 (base-APK SHA-256
  `e9c64332d9987196ed575a548ed7151f5e65598ce3f05281a6a3630d0db7b310`). Appen
  henter vedleggs-URL fra `GET vfk/v1/children/{plass}/announcements/{id}` og
  sender `PUT .../announcements/{id}/seen` som et eget kall etterpå.
- **Måling mot en ekte barnehagekonto** (14. desember 2026): Nøkkelen `seenDate`
  fantes på alle leste søkerader og ikke på den uleste. Detaljoppslaget på en
  ulest beskjed ga signerte HTTPS-lenker på `scdn.barnehage.visma.no` med
  spørringsparametrene `Key-Pair-Id`, `Policy`, `Signature`, `d` og
  `isMetadataRemoveEnabled`. Nedlasting uten Flyt-hodefelt svarte HTTP 200 med
  full kropp (lik `Content-Length`) og ugyldig `Content-Type`
  (`image/[object Object]`). Verken søkeradene, `GET v1/children/badges` eller
  `.../announcements/unread-count` endret seg etter detaljoppslaget eller etter
  nedlastingen, verken straks eller etter to minutter.

Grenser: 25 per side, høyst 20 sider og 500 elementer per strøm og barn,
kalender fra starten av vinduet til 60 dager fram (høyst 62 dager med hendelser
og 200 hendelsesdetaljer) og 20 MB per vedlegg. Kjent begrensning:
nedlastingsbudsjettet på 100 MB opprettes per vedleggsnedlasting og er ikke en
samlet grense på tvers av MCP-kall. Når en grense nås eller en strøm feiler,
blir listen merket ufullstendig (`complete=false`), men resten av innholdet
leveres.

**Skole og SFO** (`vfs/`-rutene) er ikke med ennå. Nye ruter legges til i
`READ_ROUTES` og får egne hentefunksjoner i `flyt.py`.

**Ikke kontrollert ennå** (kontoen som ble prøvd, hadde ikke slikt innhold):

- Hvordan `FromMessageId` blar i en meldingstråd (tråden var tom), og hvordan en
  melding ser ut.
- Hvor vedlegg til kalenderhendelser ligger, og hvordan vedleggsradene ser ut.
  Søkeraden har `attachmentCount` og detaljsvaret har `attachments`, men ingen
  hendelse med vedlegg er sett i en ekte konto (14. desember 2026). Bare rader
  med `url` på `scdn.barnehage.visma.no` blir til vedlegg; API-verten og andre
  verter gir en tydelig feil. Sier `attachmentCount` at hendelsen har flere
  vedlegg enn de som ble listet, merkes hendelsen `content_complete=false`, så
  et vedlegg uten adresse ikke forsvinner stille.
- Fravær, flere barn, flere kommuner og skole/SFO.

Skriving er ikke implementert: ingen meldinger, fravær, samtykker eller
«lest»-markering.
