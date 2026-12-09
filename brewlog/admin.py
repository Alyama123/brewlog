"""Emergency tools for the container console.

For when the admin is locked out themselves - in the web UI an admin can only
reset other accounts' passwords. Anyone who can reach the container console
already has access to the database file, so this is not a back door.

In Portainer: container "brewlog" → Console → /bin/sh → Connect, then:

    python -m brewlog.admin users
    python -m brewlog.admin reset-password            # the only admin
    python -m brewlog.admin reset-password <name>

Or from the Docker host:

    docker exec -it brewlog python -m brewlog.admin reset-password

The new password is only printed here, never written to the server log.
Afterwards set your own under Settings → Account.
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
        print("No accounts yet.")
        return 0
    for u in users:
        since = datetime.fromtimestamp(u["createdAtEpochMillis"] / 1000).strftime("%Y-%m-%d")
        role = "admin" if u["isAdmin"] else "user"
        print(f"{u['id']:>4}  {u['username']:<24} {role:<6} since {since}")
    return 0


def cmd_reset_password(conn, username: str | None) -> int:
    if username:
        user = auth.find_user(username, conn)
        if user is None:
            print(f"No account named '{username}'. Existing accounts:", file=sys.stderr)
            cmd_users(conn)
            return 1
    else:
        admins = [u for u in _users(conn) if u["isAdmin"]]
        if len(admins) != 1:
            print("Please give the username:", file=sys.stderr)
            cmd_users(conn)
            return 1
        user = admins[0]

    with db.transaction() as tx:
        password = auth.reset_password(user["id"], tx)
    print(f"New one-time password for {user['username']}:\n\n    {password}\n")
    print("All sessions of this account have been ended. After signing in, set")
    print("your own password under Settings → Account.")
    return 0


USAGE = __doc__.split("In Portainer:")[0].strip() + """

Commands:
  users                       List accounts
  reset-password [name]       Set a one-time password (without a name: the admin)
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
    print(f"Unknown command: {argv[0]}\n", file=sys.stderr)
    print(USAGE, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
