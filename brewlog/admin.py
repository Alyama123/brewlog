"""Notfall-Werkzeuge für die Konsole des Containers.

Für den Fall, dass der Verwalter selbst nicht mehr hineinkommt - in der
Weboberfläche kann er nur die Passwörter anderer zurücksetzen. Wer an die
Konsole des Containers kommt, hat ohnehin Zugriff auf die Datenbankdatei;
eine Hintertür ist das also nicht.

In Portainer: Container "brewlog" → Console → /bin/sh → Connect, dann:

    python -m brewlog.admin users
    python -m brewlog.admin reset-password            # der einzige Verwalter
    python -m brewlog.admin reset-password <name>

Oder vom Docker-Host aus:

    docker exec -it brewlog python -m brewlog.admin reset-password

Das neue Passwort erscheint nur hier in der Ausgabe, nicht in den
Server-Protokollen. Danach unter Einstellungen → Konto ein eigenes setzen.
"""

from __future__ import annotations

import sys
from datetime import datetime

from . import auth, db


def _users(conn) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT id, username, isAdmin, createdAtEpochMillis FROM users ORDER BY id")]


def cmd_users(conn) -> int:
    users = _users(conn)
    if not users:
        print("Noch kein Konto angelegt.")
        return 0
    for u in users:
        since = datetime.fromtimestamp(u["createdAtEpochMillis"] / 1000).strftime("%Y-%m-%d")
        role = "Verwalter" if u["isAdmin"] else "Benutzer"
        print(f"{u['id']:>4}  {u['username']:<24} {role:<10} seit {since}")
    return 0


def cmd_reset_password(conn, username: str | None) -> int:
    if username:
        user = auth.find_user(username, conn)
        if user is None:
            print(f"Kein Konto namens „{username}“. Vorhanden:", file=sys.stderr)
            cmd_users(conn)
            return 1
    else:
        admins = [u for u in _users(conn) if u["isAdmin"]]
        if len(admins) != 1:
            print("Bitte den Benutzernamen angeben:", file=sys.stderr)
            cmd_users(conn)
            return 1
        user = admins[0]

    with db.transaction() as tx:
        password = auth.reset_password(user["id"], tx)
    print(f"Neues Einmal-Passwort für {user['username']}:\n\n    {password}\n")
    print("Alle Sitzungen dieses Kontos sind beendet. Nach dem Anmelden bitte unter")
    print("Einstellungen → Konto ein eigenes Passwort setzen.")
    return 0


USAGE = __doc__.split("In Portainer:")[0].strip() + """

Befehle:
  users                       Konten auflisten
  reset-password [name]       Einmal-Passwort setzen (ohne Name: der Verwalter)
"""


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(USAGE)
        return 0
    db.init_db()
    auth.init_auth()
    conn = db.get_connection()
    if argv[0] == "users":
        return cmd_users(conn)
    if argv[0] == "reset-password":
        return cmd_reset_password(conn, argv[1] if len(argv) > 1 else None)
    print(f"Unbekannter Befehl: {argv[0]}\n", file=sys.stderr)
    print(USAGE, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
