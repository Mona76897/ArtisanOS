"""Set a new password for one account, from the computer that holds the database.

    python -m core.reset_password you@example.com

Anyone who can run this already has the database file, so it does not weaken privacy. It asks for
the new password without showing it, and also gives the account a new recovery key.
"""

from __future__ import annotations

import getpass
import os
import sys

from core.auth import (
    AuthError,
    check_password_rules,
    clean_email,
    hash_password,
    new_recovery_key,
    normalize_recovery_key,
)
from core.storage import SQLiteStorage


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("Usage: python -m core.reset_password you@example.com")
        return 2
    db = SQLiteStorage(os.environ.get("ARTISAN_DB", "artisan.db"))
    try:
        found = db.find_recovery(clean_email(argv[1]))
    except AuthError as exc:
        print(exc)
        return 2
    if found is None:
        print("No account with that email in this database.")
        return 1
    password = getpass.getpass("New password: ")
    if password != getpass.getpass("Again: "):
        print("The two passwords are different. Nothing was changed.")
        return 1
    try:
        check_password_rules(password)
    except AuthError as exc:
        print(exc)
        return 1
    key = new_recovery_key()
    db.set_credentials(
        found[0].id, hash_password(password), hash_password(normalize_recovery_key(key))
    )
    print(f"Done. Log in with the new password. Your new recovery key is {key} (keep it safe).")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
