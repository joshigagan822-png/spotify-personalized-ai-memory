"""Authentication and single-use account recovery, compatible with Node scrypt."""
import hashlib
import hmac
import re
import secrets
import uuid

from .database import transaction
from .store import blank, digest, ensure, issue_session, limit

def derive(password, salt):
    # Node used the ASCII hex salt string (not the decoded hex bytes).
    return hashlib.scrypt(password.encode("utf-8"), salt=salt.encode("utf-8"), n=16384, r=8, p=1, dklen=64, maxmem=33554432).hex()

def account_session(db, action, data):
    email = str(data.get("email") or "").strip().lower()
    password = data.get("password")
    ensure(len(email) <= 254 and re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email), "invalid_email")
    ensure(isinstance(password, str) and len(password) <= 128, "invalid_password")
    limit(db, "account-total", 60)
    limit(db, "account-attempt/" + email, 10)
    row = db.execute("SELECT * FROM accounts WHERE email=?", (email,)).fetchone()
    if action == "signup":
        ensure(len(password) >= 4, "use_at_least_4_characters")
        salt = secrets.token_hex(16)
        subject = str(uuid.uuid4())
        result = db.execute("INSERT OR IGNORE INTO accounts(email,subject,salt,hash) VALUES(?,?,?,?)", (email, subject, salt, derive(password, salt)))
        ensure(result.rowcount == 1, "email_unavailable", 409)
    else:
        supplied = derive(password, row["salt"] if row else "missing-account")
        ensure(row and hmac.compare_digest(supplied, row["hash"]), "invalid_login", 401)
        subject = row["subject"]
    return issue_session(db, "account/"+subject, subject, subject, blank())

def new_key():
    value = secrets.token_hex(16)
    return "-".join(value[i:i+4] for i in range(0, len(value), 4))

def fingerprint(code):
    return digest(str(code).strip().lower().replace("-", ""))

def issue_recovery(db, subject):
    code = new_key()
    result = db.execute("INSERT OR IGNORE INTO recovery_keys(subject,digest) VALUES(?,?)", (subject, fingerprint(code)))
    return code if result.rowcount == 1 else None

def reset_password(db, data):
    email = str(data.get("email") or "").strip().lower()
    password = data.get("password")
    ensure(len(email) <= 254 and isinstance(password, str) and 4 <= len(password) <= 128, "use_4_to_128_characters")
    limit(db, "reset-total", 60)
    limit(db, "reset/"+email, 8)
    old = fingerprint(data.get("code"))
    row = db.execute("SELECT a.subject FROM accounts a JOIN recovery_keys r ON r.subject=a.subject WHERE a.email=? AND r.digest=?", (email, old)).fetchone()
    ensure(row, "invalid_email_or_recovery_code", 400)
    subject = row["subject"]
    salt = secrets.token_hex(16)
    password_hash = derive(password, salt)
    code = new_key()
    with transaction(db):
        result = db.execute("UPDATE recovery_keys SET digest=? WHERE subject=? AND digest=?", (fingerprint(code), subject, old))
        ensure(result.rowcount == 1, "invalid_email_or_recovery_code", 400)
        db.execute("UPDATE accounts SET salt=?,hash=? WHERE subject=?", (salt, password_hash, subject))
        db.execute("DELETE FROM sessions WHERE workspace_id=?", ("account/"+subject,))
    return code
