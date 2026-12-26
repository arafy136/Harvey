"""Invoices and the payments the owner received. Harvey makes the invoice and keeps count; it never takes or moves money.

A payment is written down by the owner after seeing it in their own account, or by itself when the client pays the card link
(see card_service).
"""

import html
import json
from datetime import date, timedelta

from app.services import card_service as cards, deal_service as deals, followup_service as fu

FollowupError = fu.FollowupError
HOW = ["Bank transfer", "PayPal", "Payoneer", "Wise", "Card", "Upwork", "Cash", "Other"]


def create_invoice_tables(cursor):
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS invoices (
            id INTEGER PRIMARY KEY AUTOINCREMENT,       -- never used twice, so a number is not either
            number TEXT NOT NULL DEFAULT '',
            proposal_id INTEGER,
            part TEXT NOT NULL DEFAULT '',              -- of the proposal: upfront, rest, full, month 2027-01
            lead_id INTEGER,
            company TEXT NOT NULL,
            person TEXT NOT NULL DEFAULT '',
            title TEXT NOT NULL DEFAULT '',
            items TEXT NOT NULL,
            currency TEXT NOT NULL,
            total REAL NOT NULL,
            issued TEXT NOT NULL,
            due TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',       -- draft, sent, void
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS payments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            invoice_id INTEGER NOT NULL REFERENCES invoices(id),
            amount REAL NOT NULL,
            at TEXT NOT NULL,
            how TEXT NOT NULL DEFAULT '',
            note TEXT NOT NULL DEFAULT ''
        )""")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_payments_invoice ON payments(invoice_id)")


def _view(row, paid, links):
    row = dict(row)
    row["link"] = links.get(row["id"])
    row["items"], row["payments"] = json.loads(row["items"]), paid.get(row["id"], [])
    row["paid"] = round(sum(p["amount"] for p in row["payments"]), 2)
    row["open"] = max(0, round(row["total"] - row["paid"], 2)) if row["status"] == "sent" else 0
    row["state"] = row["status"] if row["status"] != "sent" else "paid" if row["open"] <= 0 else "late" if row["due"] < date.today().isoformat() else "part" if row["paid"] else "sent"
    return row


def _rows(where="1 = 1", args=()):
    paid = {}
    for p in fu._db("SELECT * FROM payments ORDER BY at, id", (), "all"):
        paid.setdefault(p["invoice_id"], []).append(dict(p))
    links = cards.links()
    return [_view(r, paid, links) for r in fu._db(f"SELECT * FROM invoices WHERE {where} ORDER BY id DESC LIMIT 1000", args, "all")]


def invoice(invoice_id):
    found = _rows("id = ?", (invoice_id,))
    if not found:
        raise FollowupError("That invoice is gone.")
    return found[0]


def overview():
    rows, month, sums = _rows(), date.today().isoformat()[:7], {}
    for r in rows:
        s = sums.setdefault(r["currency"], {"currency": r["currency"], "open": 0, "late": 0, "month": 0})
        s["open"] += r["open"]
        s["late"] += r["open"] if r["state"] == "late" else 0
        s["month"] += sum(p["amount"] for p in r["payments"] if p["at"][:7] == month)
    ready = [{"id": p["id"], "company": p["company"], "title": p["title"], "parts": parts(p, rows)} for p in deals.proposals()["proposals"] if p["status"] == "accepted"]
    rules = deals.rules()
    return {"invoices": rows, "sums": [{**s, **{k: round(s[k], 2) for k in ("open", "late", "month")}} for s in sums.values()], "ready": [r for r in ready if r["parts"]],
            "how": HOW, "card": cards.status(), "currency": rules["currency"], "pay_to": bool(rules["pay_to"]), "leads": deals.leads()}


# ---------------------------------------------------------------- making one

def parts(proposal, rows=None):
    """What of an accepted proposal can still be invoiced: [[part, label, amount]]."""
    mine = [r for r in (rows if rows is not None else _rows()) if r["proposal_id"] == proposal["id"] and r["status"] != "void"]
    t, out = proposal["totals"], []
    left = round(t["total"] - sum(r["total"] for r in mine if not r["part"].startswith("month")), 2)
    if left > 0:
        fresh = left == t["total"]
        if fresh and 0 < t["upfront"] < t["total"]:
            out.append(["upfront", f"Upfront payment ({proposal['upfront']:g}%)", t["upfront"]])
        out.append(["full", "The whole amount", left] if fresh else ["rest", "The rest", left])
    if t["monthly"]:
        month = f"month {date.today().isoformat()[:7]}"
        if all(r["part"] != month for r in mine):
            out.append([month, f"Monthly work, {date.today().strftime('%B %Y')}", t["monthly"]])
    return out


def _add(fields, days):
    if not 0 <= days <= 120:
        raise FollowupError("Give them between 0 and 120 days to pay.")
    today = date.today()
    fields |= {"issued": today.isoformat(), "due": (today + timedelta(days=days)).isoformat(), "items": json.dumps(fields["items"], ensure_ascii=False)}
    invoice_id = fu._db(f"INSERT INTO invoices ({', '.join(fields)}) VALUES ({', '.join('?' * len(fields))})", tuple(fields.values()))
    fu._db("UPDATE invoices SET number = ? WHERE id = ?", (f"INV-{today.year}-{invoice_id:03d}", invoice_id))
    return invoice(invoice_id)


def from_proposal(proposal_id, part, days=7):
    p = deals.proposal(proposal_id)
    if p["status"] != "accepted":
        raise FollowupError("Only an accepted proposal can be invoiced.")
    found = next((x for x in parts(p) if x[0] == part), None)
    if not found:
        raise FollowupError("This part already has an invoice.")
    _, label, amount = found
    line = lambda service, price, qty=1: {"service": service, "details": "", "price": price, "qty": qty}
    if part == "full":
        items = [{**line(i["service"], i["price"], i["qty"]), "details": i["details"]} for i in p["items"] if i["unit"] != "month"]
        items += [line(f"Discount ({p['discount']:g}%)", -p["totals"]["off"])] if p["totals"]["off"] else []
    elif part.startswith("month"):
        items = [line(f"{i['service']}, {date.today().strftime('%B %Y')}", i["price"], i["qty"]) for i in p["items"] if i["unit"] == "month"]
    else:
        items = [line(f"{p['title']}: {label[0].lower() + label[1:]}", amount)]
    return _add({"proposal_id": p["id"], "part": part, "lead_id": p["lead_id"], "company": p["company"], "person": p["person"], "title": p["title"], "items": items, "currency": p["currency"], "total": amount}, days)


def create(values):
    """An invoice for work without a proposal."""
    lead, items = deals._lead(values["lead_id"]) if values.get("lead_id") else {}, []
    for raw in values["items"]:
        service = " ".join(str(raw.get("service") or "").split())[:160]
        if service:
            items.append({"service": service, "details": str(raw.get("details") or "").strip()[:1500], "price": deals._money(raw.get("price") or 0, service), "qty": deals._money(raw.get("qty") or 1, "The quantity")})
    company = " ".join(str(values.get("company") or lead.get("company") or "").split())[:160]
    if not company:
        raise FollowupError("Write the client's name.")
    total = round(sum(i["price"] * i["qty"] for i in items), 2)
    if total <= 0:
        raise FollowupError("Add at least one service with its price.")
    return _add({"lead_id": lead.get("id"), "company": company, "person": str(values.get("person") or lead.get("name") or "").strip()[:120], "title": str(values.get("title") or "").strip()[:160] or items[0]["service"],
                 "items": items, "currency": deals.rules()["currency"], "total": total}, values.get("days", 7))


# ---------------------------------------------------------------- what happened to it

def set_status(invoice_id, status):
    item = invoice(invoice_id)
    if status not in {"draft": ("sent",), "sent": ("draft", "void"), "void": ()}[item["status"]]:
        raise FollowupError("That is not possible for this invoice.")
    if item["payments"]:
        raise FollowupError("This invoice has payments. Take those out first if they were a mistake.")
    if status == "void":
        cards.close(invoice_id)
    fu._db("UPDATE invoices SET status = ? WHERE id = ?", (status, invoice_id))
    return invoice(invoice_id)


def delete(invoice_id):
    if invoice(invoice_id)["status"] != "draft":
        raise FollowupError("Only a draft can be deleted. Cancel this one instead, so its number stays explained.")
    cards.close(invoice_id)
    if invoice(invoice_id)["payments"]:
        raise FollowupError("The client has just paid this invoice.")
    fu._db("DELETE FROM card_links WHERE invoice_id = ?", (invoice_id,))
    fu._db("DELETE FROM invoices WHERE id = ?", (invoice_id,))


def pay(invoice_id, amount, at, how="", note=""):
    item, amount = invoice(invoice_id), deals._money(amount, "The amount")
    if item["status"] != "sent":
        raise FollowupError("Mark the invoice as sent first.")
    if not 0 < amount <= item["open"]:
        raise FollowupError(f"Write an amount up to {deals._amount(item, item['open'])}: that is what is still open.")
    try:
        if date.fromisoformat(at) > date.today():
            raise FollowupError("A payment cannot be in the future.")
    except (TypeError, ValueError) as error:
        raise error if isinstance(error, FollowupError) else FollowupError("Pick the day the money arrived.") from None
    cards.close(invoice_id)                                 # its link asks for the old amount: the client must not pay twice
    fu._db("INSERT INTO payments (invoice_id, amount, at, how, note) VALUES (?, ?, ?, ?, ?)", (invoice_id, amount, at, how if how in HOW else "", str(note or "").strip()[:300]))
    done = invoice(invoice_id)
    if done["state"] == "paid":
        _tick(done)
    return done


def card_paid(invoice_id, link_id, amount, at):
    """The client paid the card link. The same link never counts twice."""
    fu._db("UPDATE invoices SET status = 'sent' WHERE id = ? AND status = 'draft'", (invoice_id,))
    fu._db("INSERT OR IGNORE INTO payments (invoice_id, amount, at, how, note, card_link_id) VALUES (?, ?, ?, 'Card', 'Payment Studio', ?)", (invoice_id, amount, at, link_id))
    done = invoice(invoice_id)
    if done["state"] == "paid":
        _tick(done)


def unpay(payment_id):
    row = fu._db("SELECT invoice_id FROM payments WHERE id = ?", (payment_id,), "one")
    if not row:
        raise FollowupError("That payment is already gone.")
    cards.close(row["invoice_id"])
    fu._db("DELETE FROM payments WHERE id = ?", (payment_id,))
    return invoice(row["invoice_id"])


def _tick(item):
    """A paid invoice ticks the payment steps on the client's checklist, when the owner's list has them."""
    if not item["lead_id"] or not item["proposal_id"]:
        return
    steps = ["upfront payment"] if item["part"] in ("upfront", "full") else []
    offer = deals.proposal(item["proposal_id"])
    mine = [r for r in _rows("proposal_id = ?", (item["proposal_id"],)) if not r["part"].startswith("month") and r["status"] == "sent"]
    if offer["totals"]["total"] and round(sum(r["paid"] for r in mine), 2) >= offer["totals"]["total"]:
        steps.append("final payment")
    for step in steps:
        fu._db("""UPDATE onboarding_tasks SET status = 'completed' WHERE status != 'completed' AND lower(title) LIKE ?
                  AND onboarding_id IN (SELECT id FROM client_onboardings WHERE lead_id = ?)""", (f"%{step}%", item["lead_id"]))


# ---------------------------------------------------------------- for the client

def card_url(item):
    """The link the client can really pay with now. A test link is never shown to a client."""
    link = item["link"]
    return link["url"] if link and link["status"] == "pending" and link["mode"] == "live" else ""


_day = lambda text: date.fromisoformat(text).strftime("%d %B %Y")


def as_text(invoice_id):
    """The email that goes with the invoice, or a reminder when it is late. The owner sends it."""
    i, r = invoice(invoice_id), deals.rules()
    hello, money = f"Hi {i['person'].split()[0]}," if i["person"] else "Hi,", lambda v: deals._amount(i, v)
    if i["state"] == "paid":
        body = [f"Thank you, your payment for invoice {i['number']} has arrived. Nothing is open any more."]
    elif i["state"] == "late":
        body = [f"A short reminder about invoice {i['number']} for {i['title']}. {money(i['open'])} was due on {_day(i['due'])}.", "If you have already paid, please ignore this. If something is not clear, just reply and we will sort it out."]
    else:
        body = [f"Please find attached invoice {i['number']} for {i['title']}: {money(i['open'] or i['total'])}, due on {_day(i['due'])}."]
    if card_url(i):
        body.append(f"Pay by card here:\n{card_url(i)}")
    if r["pay_to"] and i["state"] != "paid":
        body.append(f"How to pay:\n{r['pay_to']}")
    return "\n\n".join([hello, *body, r["business"]])


def as_html(invoice_id):
    i, r = invoice(invoice_id), deals.rules()
    e, money = lambda v: html.escape(str(v)).replace("\n", "<br>"), lambda v: html.escape(deals._amount(i, v))
    rows = "".join(f"<tr><td><b>{e(x['service'])}</b>{'<p>' + e(x['details']) + '</p>' if x['details'] else ''}</td><td>{x['qty']:g}</td><td>{money(x['price'])}</td><td>{money(x['price'] * x['qty'])}</td></tr>" for x in i["items"])
    sums = [("Total", money(i["total"]))] + ([("Paid", money(i["paid"])), ("Open", money(i["open"]))] if i["paid"] else [])
    after = f"<p>Invoice date {_day(i['issued'])}. Please pay by <b>{_day(i['due'])}</b>.</p>" + (f'<div class="terms"><b>How to pay</b><br>{e(r["pay_to"])}</div>' if r["pay_to"] else "")
    after += f'<p><b>Pay by card:</b> <a href="{html.escape(card_url(i), quote=True)}">{html.escape(card_url(i))}</a></p>' if card_url(i) else ""
    return deals.page(f"Invoice {i['number']}", f"For {e(i['company'])}{', ' + e(i['person']) if i['person'] else ''}", r["contact"], i["title"], rows, sums, after, r["business"])


def save_pdf(invoice_id, show=True):
    i = invoice(invoice_id)
    return deals.print_pdf(as_html(invoice_id), f"{i['number']} - {i['company']}", show)
