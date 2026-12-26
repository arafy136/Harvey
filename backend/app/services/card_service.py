"""Card links for invoices, made in the owner's own Payment Studio (WordPress and Stripe).

Harvey asks the website for a link and later asks if it is paid. It has no Stripe key, and cannot charge or refund.
A payment in test mode is never counted as money.
"""

import html
import json
import logging
import re
import threading
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime
from urllib.parse import urlsplit

import keyring

from app.services import followup_service as fu

FollowupError = fu.FollowupError
SECRET, EVERY = "harvey.payment-studio", 300
ACTIVE = ("making", "pending", "processing")
LOCK = threading.RLock()
JOB = {"running": False, "at": 0.0}
logger = logging.getLogger("harvey.cards")


def create_card_tables(cursor):
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS card_links (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            invoice_id INTEGER NOT NULL REFERENCES invoices(id),
            ref TEXT NOT NULL UNIQUE,
            url TEXT NOT NULL DEFAULT '',
            amount REAL NOT NULL,
            currency TEXT NOT NULL,
            mode TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'making',      -- making, pending, processing, paid, canceled, left
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
    if "card_link_id" not in [r[1] for r in cursor.execute("PRAGMA table_info(payments)").fetchall()]:
        cursor.execute("ALTER TABLE payments ADD COLUMN card_link_id INTEGER")
    cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_payments_card_link ON payments(card_link_id)")      # one link, one payment


# ---------------------------------------------------------------- the connection

def _secret():
    try:
        return json.loads(keyring.get_password(SECRET, "link") or "null")
    except (keyring.errors.KeyringError, ValueError):
        return None


def status():
    link = _secret()
    return {"connected": bool(link), "site": urlsplit(link["url"]).hostname if link else "", "notify": link["notify"] if link else ""}


class _Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None                                         # the key must not travel to another address


def _call(payload, link=None):
    link = link or _secret()
    if not link:
        raise FollowupError("Connect Payment Studio first, on the Invoices page.")
    request = urllib.request.Request(link["url"], data=json.dumps(payload).encode(), headers={**fu.SHEET_HEADERS, "Content-Type": "application/json", "X-Harvey-Key": link["key"]})
    try:
        with urllib.request.build_opener(_Stay).open(request, timeout=45) as response:
            answer = json.loads(response.read(1_000_000).decode("utf-8", "replace"))
    except urllib.error.HTTPError as error:
        raise FollowupError({401: "Your website does not accept this connection code any more. Create a new one there and connect again.", 404: "The Harvey Link plugin does not answer on your website. Check that it is active."}
                            .get(error.code, f"Your website answered with error {error.code}. Try again in a few minutes.")) from None
    except OSError:
        raise FollowupError("Harvey could not reach your website. Check the internet connection and try again.") from None
    except ValueError:
        raise FollowupError("Your website did not answer as expected. Check that the Harvey Link plugin is active.") from None
    if not isinstance(answer, dict) or answer.get("error"):
        raise FollowupError(f"Payment Studio said: {str(answer.get('error') if isinstance(answer, dict) else 'an unknown answer')[:300]}")
    return answer


def connect(code, notify):
    url, _, key = str(code or "").strip().partition("#")
    parts = urlsplit(url)
    safe = parts.scheme == "https" or parts.hostname in ("127.0.0.1", "localhost")
    if not safe or not parts.hostname or parts.username or "harvey-link/v1/run" not in url or not re.fullmatch(r"[a-f0-9]{64}", key):
        raise FollowupError("That is not a connection code. Copy it from WordPress: Payments, Harvey, Create connection code.")
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", str(notify or "").strip()):
        raise FollowupError("Write the email address that gets the payment emails.")
    link = {"url": url, "key": key, "notify": notify.strip()}
    said = _call({"action": "hello"}, link)
    if not said.get("ready"):
        raise FollowupError("Payment Studio has no Stripe keys yet. Add them in WordPress under Payments, Settings.")
    keyring.set_password(SECRET, "link", json.dumps(link))
    return {**status(), "mode": "live" if said.get("mode") == "live" else "test"}


def disconnect():
    """Harvey forgets the code. Open links keep working on the website, so the owner is told how many there are."""
    with LOCK:
        left = fu._db(f"SELECT COUNT(*) AS n FROM card_links WHERE status IN {ACTIVE}", (), "one")["n"]
        fu._db(f"UPDATE card_links SET status = 'left' WHERE status IN {ACTIVE}")
        try:
            keyring.delete_password(SECRET, "link")
        except keyring.errors.PasswordDeleteError:
            pass
    return {**status(), "left": left}


# ---------------------------------------------------------------- links

def _view(row):
    return {k: row[k] for k in ("id", "url", "amount", "currency", "mode", "status", "created_at")}


def links():
    """The newest link of every invoice."""
    return {r["invoice_id"]: _view(r) for r in fu._db("SELECT * FROM card_links ORDER BY id", (), "all")}


def _open(invoice_id=None):
    where, args = (" AND invoice_id = ?", (invoice_id,)) if invoice_id else ("", ())
    return [dict(r) for r in fu._db(f"SELECT * FROM card_links WHERE status IN {ACTIVE}{where} ORDER BY id", args, "all")]


def _learn(row, said):
    """Write down what the website says about one link. A live payment is recorded once."""
    from app.services import invoice_service as invoices
    state = {"missing": "canceled", "unknown": row["status"]}.get(said.get("status"), said.get("status"))
    if state not in ("pending", "processing", "paid", "canceled"):
        return
    mode, url = ("live" if said.get("mode") == "live" else "test") if said.get("mode") else row["mode"], str(said.get("url") or row["url"])
    if not url.startswith(("https://", "http://127.0.0.1", "http://localhost")):
        url = row["url"]
    if state == "paid" and mode == "live":
        try:
            day = datetime.fromtimestamp(int(said.get("paid_at") or 0) or time.time()).date().isoformat()
        except (OverflowError, OSError, ValueError, TypeError):
            day = datetime.now().date().isoformat()
        if str(said.get("currency")).upper() != row["currency"]:
            raise FollowupError(f"Payment Studio reports another currency for this link. Look at it in WordPress, under Payments.")
        invoices.card_paid(row["invoice_id"], row["id"], round(int(said["amount"]) / 100, 2), day)
    fu._db("UPDATE card_links SET status = ?, mode = ?, url = ? WHERE id = ?", (state, mode, url, row["id"]))


def make(invoice_id, email=""):
    """A link for what is still open on this invoice."""
    from app.services import deal_service as deals, invoice_service as invoices
    with LOCK:
        lost = any(r["status"] == "making" for r in _open(invoice_id))
        check(invoice_id)
        item = invoices.invoice(invoice_id)
        amount = item["total"] if item["status"] == "draft" else item["open"]
        if item["status"] == "void" or amount <= 0:
            raise FollowupError("Nothing is open on this invoice.")
        lead = fu._db("SELECT email FROM followup_leads WHERE id = ?", (item["lead_id"],), "one") if item["lead_id"] else None
        email = str(email or (lead["email"] if lead else "")).strip()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            raise FollowupError("Write the client's email. Stripe sends the receipt there.")
        waiting = _open(invoice_id)
        if lost and waiting and waiting[-1]["status"] == "pending" and waiting[-1]["amount"] == amount:
            return item                                     # the last try did make it, only its answer was lost
        if waiting and waiting[-1]["status"] != "making":
            raise FollowupError("This invoice has a card link already.")
        if waiting and waiting[-1]["amount"] == amount:
            row = waiting[-1]                               # the last try got no answer: ask for the same link again
        else:
            close(invoice_id)
            row_id = fu._db("INSERT INTO card_links (invoice_id, ref, amount, currency) VALUES (?, ?, ?, ?)", (invoice_id, uuid.uuid4().hex, amount, item["currency"]))
            row = dict(fu._db("SELECT * FROM card_links WHERE id = ?", (row_id,), "one"))
        lines = "".join(f"<li>{html.escape(x['service'])}</li>" for x in item["items"])
        try:
            said = _call({"action": "create", "ref": row["ref"], "amount": amount, "currency": item["currency"].lower(), "client_name": item["person"] or item["company"], "client_email": email, "manager_email": (_secret() or {}).get("notify", ""),
                          "services": ["Other"], "other_service": item["title"][:160], "description": f"<p>Invoice {item['number']}, {html.escape(item['company'])}</p><ul>{lines}</ul>"})
        except FollowupError as error:
            if str(error).startswith(("Payment Studio said", "Connect ")):
                fu._db("UPDATE card_links SET status = 'canceled' WHERE id = ?", (row["id"],))      # refused, so nothing was made
            raise
        if int(said.get("amount") or 0) != round(amount * 100):
            raise FollowupError("Payment Studio made a link with another amount. Cancel it in WordPress, under Payments.")
        _learn(row, said)
        return invoices.invoice(invoice_id)


def check(invoice_id=None):
    """Ask the website about open links. Returns how many changed."""
    with LOCK:
        rows, changed = _open(invoice_id), 0
        for start in range(0, len(rows), 20):
            part = rows[start:start + 20]
            said = _call({"action": "status", "refs": [r["ref"] for r in part]}).get("links") or {}
            for row in part:
                answer = said.get(row["ref"]) or {}
                if row["status"] == "making" and answer.get("status") == "missing":
                    continue                                # it was never made; the next try makes it
                _learn(row, answer)
                changed += answer.get("status") not in (row["status"], "unknown", None)
        return changed


def close(invoice_id):
    """Cancel the open link, before the invoice changes. Refused when the client has just paid with it."""
    with LOCK:
        for row in _open(invoice_id):
            said = _call({"action": "cancel", "ref": row["ref"]})
            _learn(row, said)
            if said.get("status") in ("paid", "processing"):
                raise FollowupError("The client has just paid with the card link. Look at the invoice again." if said["status"] == "paid" else "The client's card payment is being processed. Wait until it is done.")
            if said.get("status") not in ("canceled", "missing"):
                raise FollowupError("The card link could not be cancelled. Try again.")


def schedule():
    now = time.monotonic()
    if JOB["running"] or now - JOB["at"] < EVERY or not _open() or not _secret():
        return

    def work():
        try:
            check()
        except FollowupError as error:
            logger.warning("Card links not checked: %s", error)
        except Exception:
            logger.exception("Card links could not be checked")
        finally:
            JOB["running"] = False
    JOB.update(running=True, at=now)
    threading.Thread(target=work, daemon=True).start()
