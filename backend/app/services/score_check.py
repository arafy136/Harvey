"""Does the lead score work? Compares who was emailed with who answered. It only counts; it changes no weights."""

import math
from datetime import timedelta

from app.services import followup_service as fu, inbox_service as inbox, lead_scoring_line as line

REST_DAYS, ENOUGH, ENOUGH_REPLIES = 5, 40, 5                # a lead gets five days to answer before it counts
GROUPS = [("high", "85 and more"), ("pass", "75 to 84"), ("low", "Below 75"), ("none", "Not scored")]
KEEN = {"interested", "talking", "meeting", "elsewhere", "proposal", "won"}


def _group(score):
    return "none" if score is None else "high" if score >= 85 else "pass" if score >= 75 else "low"


def _surely_more(a, b):
    """True when the reply rate of a is higher than b's by more than chance would explain (about 95 in 100)."""
    pool = (a["replied"] + b["replied"]) / (a["emailed"] + b["emailed"])
    spread = math.sqrt(pool * (1 - pool) * (1 / a["emailed"] + 1 / b["emailed"]))
    return spread > 0 and (a["replied"] / a["emailed"] - b["replied"] / b["emailed"]) / spread > 1.96


def check():
    before = fu._iso(fu._now() - timedelta(days=REST_DAYS))
    leads = [dict(r) for r in fu._db("SELECT * FROM followup_leads WHERE owner_id IS NULL AND first_sent_at IS NOT NULL AND first_sent_at != ''", (), "all")]
    talks = {c["lead_id"]: c for c in inbox._conversations(None) if c["lead_id"]}
    scores = line.scores([(lead["id"], [a.lower() for a in fu._addresses(lead)]) for lead in leads])
    groups = {key: {"key": key, "label": label, "emailed": 0, "replied": 0, "keen": 0} for key, label in GROUPS}
    resting, sides = 0, {True: [], False: []}
    for lead in leads:
        talk, known = talks.get(lead["id"]), scores.get(lead["id"])
        replied = lead["state"] == "replied" or bool(talk and talk["_genuine"])
        if lead["first_sent_at"] > before and not replied:
            resting += 1
            continue
        g = groups[_group(known["score"] if known else None)]
        g["emailed"] += 1
        g["replied"] += replied
        g["keen"] += bool(replied and talk and talk["status"] in KEEN)
        if known:
            sides[replied].append(known["parts"])
    rows = [g for g in groups.values() if g["emailed"] or g["key"] in ("high", "pass")]
    high, low = groups["high"], groups["pass"]
    scored = high["emailed"] + low["emailed"]
    enough = min(high["emailed"], low["emailed"]) >= ENOUGH and high["replied"] + low["replied"] >= ENOUGH_REPLIES
    if not enough:
        verdict = f"Too early to say. {scored} scored leads have been emailed and had {REST_DAYS} days to answer. Harvey needs {ENOUGH} in each of the two top groups and {ENOUGH_REPLIES} replies."
    elif _surely_more(high, low):
        verdict = "It works: leads with 85 or more answer clearly more often than leads with 75 to 84."
    elif _surely_more(low, high):
        verdict = "It does not work well: leads with 75 to 84 answer more often than the ones with 85 or more. The points should change."
    else:
        verdict = "No clear difference yet: leads with 85 or more do not answer more often than leads with 75 to 84."
    parts = []
    if len(sides[True]) >= 10 and len(sides[False]) >= 30:
        def average(side, name):
            values = [p[1] / p[2] * 100 for rows_ in sides[side] for p in rows_ if p[0] == name and p[2]]
            return round(sum(values) / len(values)) if values else None
        for name in dict.fromkeys(p[0] for rows_ in sides[True] for p in rows_):
            parts.append({"name": name, "replied": average(True, name), "silent": average(False, name)})
    return {"groups": rows, "resting": resting, "enough": enough, "verdict": verdict, "parts": parts}
