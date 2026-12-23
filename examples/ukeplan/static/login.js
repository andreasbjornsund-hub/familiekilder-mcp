"use strict";
const MSG = {
  "ikke-tilgang": "Denne Google-kontoen har ikke tilgang.",
  avbrutt: "Innloggingen ble avbrutt. Prøv igjen.",
  google: "Fikk ikke kontakt med Google. Prøv igjen.",
  1: "Feil passord.",
};
const feil = new URLSearchParams(location.search).get("feil");
if (feil) {
  const m = document.getElementById("msg");
  m.textContent = MSG[feil] || "Noe gikk galt.";
  m.hidden = false;
}
