"""Vigilo (Oslo: AKS application, holiday sign-up, absence and messages to AKS;
timetable and absence for school). PREPARED, NOT WORKING YET, for the same
reason as Skolemelding: no login exists in the family before school start.

What is known (school pages + familiekilder-mcp, Apache-2.0):
- Sign-in: ID-porten (BankID) through https://auth.prod.vigilo-oas.no
  (/connect/authorize, /token), app redirect app://ch-parent-android.vigilo.no.
  Access tokens last 10 minutes; the refresh token rotates, and has been seen to
  expire after about 19 idle days, so expect a new BankID sign-in now and then.
- API base: https://api-gw-parent-app.prod.vigilo-oas.no/
  api/tenants/{id}, api/children, api/message-threads, api/messages/threads/,
  api/news-feed, api/posts/, api/absences, api/after-school-absences,
  api/student-absences, api/messages/contact-list
- Web version for parents: https://vigilo.no/osloskolen

To finish: connect() with the token hand-over, fetch_messages() (news feed and
posts), fetch_chats() (message threads), and fetch() for dated things such as
meetings and sign-up deadlines.
"""

from __future__ import annotations

NAME = "Vigilo"
LOGIN = "BankID (ID-porten)"


def connected() -> bool:
    return False


def fetch_messages(cfg: dict) -> list[dict]:
    raise NotImplementedError("Vigilo er forberedt, men ikke koblet til ennå.")
