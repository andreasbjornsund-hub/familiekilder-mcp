"""Skolemelding (Oslo schools: messages school <-> home, absence, weekly plans as
attachments). PREPARED, NOT WORKING YET: nobody in the family has a login until
school start, so nothing here has run.

What is known (from the school's own pages and the open-source familiekilder-mcp,
Apache-2.0, which reads the same service):
- Parents sign in with ID-porten (BankID). There is no username/password route,
  so the dashboard cannot sign in by itself the way it does for KidPlan.
  The workable route is the one familiekilder uses: a one-time BankID sign-in in
  a browser on a computer, catching the app's redirect
  (com.cgi.oslomelding.foresatte://oauth), exchanging it for tokens, registering
  the "device" (/api/deviceinfo/save, or refresh fails with invalid_grant), and
  then moving the refresh token to the server.
- API base: https://portal.skoleplattform.no
  /api/exchange-app-token, /token, /api/v1/mobilesettings,
  /api/MyProfile/GetChildInfo, /api/MyChildsTeachers,
  POST /api/messagesearchmobile/, /api/message/GetMessageWithId
- Web version for parents: https://portal.skoleplattform.no

To finish: implement connect() with the token hand-over, then fetch_messages()
returning the same rows as kidplan.fetch_messages (id, kind, title, body, grp,
child, at, url, extra.files), and optionally fetch_chats()/send().
"""

from __future__ import annotations

NAME = "Skolemelding"
LOGIN = "BankID (ID-porten)"


def connected() -> bool:
    return False


def fetch_messages(cfg: dict) -> list[dict]:
    raise NotImplementedError("Skolemelding er forberedt, men ikke koblet til ennå.")
