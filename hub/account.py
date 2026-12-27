"""One local dashboard account. Run python -m hub.account inside the hub for recovery."""
import getpass
import hashlib
import hmac
import os
from pathlib import Path
import re
from threading import Lock

from hub.storage import Store


# Bound memory consumption on small servers, even during simultaneous login attempts.
hash_lock = Lock()


def hasher():
    from argon2 import PasswordHasher, Type
    return PasswordHasher(time_cost=3, memory_cost=32768, parallelism=1, type=Type.ID)


def current(store):
    with store.lock:
        return store.db.execute("SELECT username,password_hash FROM administrator WHERE id=1").fetchone()


def verify(account, initial_hash, password):
    if not password or len(password) > 256:
        return False
    if account is None:
        return hmac.compare_digest(hashlib.sha256(password.encode()).hexdigest(), initial_hash)
    from argon2.exceptions import VerificationError
    try:
        with hash_lock:
            return hasher().verify(account[1], password)
    except VerificationError:
        return False


def save(store, previous, username, password, confirmation):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,31}", username):
        raise ValueError("Use 1 to 32 letters, digits, dots, underscores or hyphens. Start with a letter or digit.")
    if not 15 <= len(password) <= 256 or not password.strip():
        raise ValueError("Use a password of 15 to 256 characters.")
    if password != confirmation:
        raise ValueError("The new passwords do not match.")
    with hash_lock:
        encoded = hasher().hash(password)
    # Recovery may run in another process while a browser is changing the password.
    with store.lock, store.db:
        store.db.execute("BEGIN IMMEDIATE")
        if current(store) != previous:
            raise ValueError("Account changed. Sign in again.")
        store.db.execute("INSERT OR REPLACE INTO administrator VALUES(1,?,?)", (username, encoded))


def recover():
    if not (os.environ.get("MUSTER_ADMIN_HASH") or os.environ.get("MUSTER_SETUP_HASH")):
        raise SystemExit("Password sign-in is not enabled on this hub.")
    path = Path(os.environ.get("MUSTER_DATA") or "/data") / "muster.db"
    if not path.is_file():
        raise SystemExit("No existing Muster database found.")
    store = Store(str(path))
    try:
        previous = current(store)
        username = previous[0] if previous else "admin"
        print("Resetting the password for", username)
        new = getpass.getpass("New password (15 to 256 characters): ")
        save(store, previous, username, new, getpass.getpass("Confirm password: "))
        print("Password saved. All dashboard sessions have ended.")
    except ValueError as error:
        raise SystemExit(str(error))
    finally:
        store.db.close()


if __name__ == "__main__":
    recover()
