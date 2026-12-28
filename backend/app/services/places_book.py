"""A free list of businesses per city, with their website, email, phone and Facebook page: the Places data of the Overture
Maps Foundation (CDLA Permissive 2.0 and Apache 2.0). Harvey reads one city at a time over the internet and keeps it in
data/places.db, because reading it takes a minute or so. The list can be wrong: nothing in it counts before Harvey
opened the website itself.
"""

import http.client
import json
import re
import sqlite3
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

BOOK = Path(__file__).resolve().parents[3] / "data" / "places.db"
CATALOG = "https://stac.overturemaps.org/"
FRESH_DAYS = 75
PIECE = 1 << 20
WIDE = 0.6                                                  # degrees around the middle of a city, at most
LOCK = threading.Lock()


class BookError(ValueError):
    pass


def _open():
    BOOK.parent.mkdir(parents=True, exist_ok=True)
    book = sqlite3.connect(BOOK, timeout=30)
    book.row_factory = sqlite3.Row
    book.execute("CREATE TABLE IF NOT EXISTS cities (place TEXT PRIMARY KEY, release TEXT NOT NULL, day TEXT NOT NULL, size INTEGER NOT NULL)")
    book.execute("""CREATE TABLE IF NOT EXISTS businesses (place TEXT NOT NULL, key TEXT NOT NULL, phone TEXT NOT NULL, name TEXT NOT NULL, website TEXT NOT NULL,
                    email TEXT NOT NULL, facebook TEXT NOT NULL, instagram TEXT NOT NULL, closed INTEGER NOT NULL, sure REAL NOT NULL)""")
    book.execute("CREATE INDEX IF NOT EXISTS idx_book_phone ON businesses(place, phone)")
    book.execute("CREATE INDEX IF NOT EXISTS idx_book_key ON businesses(place, key)")
    return book


def _get(url, headers=None, size=None, method="GET"):
    """The answer's bytes, or its length for HEAD. A dropped connection is normal in minutes of reading, so it tries again."""
    for wait in (1, 3, 8, 15, 0):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", **(headers or {})}, method=method), timeout=60) as response:
                if method == "HEAD":
                    return int(response.headers["Content-Length"])
                data = response.read()
            if size is None or len(data) == size:
                return data
        except (OSError, http.client.HTTPException):
            if not wait:
                raise
        time.sleep(wait)
    raise OSError("short answer")


def _json(url):
    return json.loads(_get(url))


def _files(box):
    """The addresses of the newest list's files that hold this part of the world."""
    from urllib.parse import urljoin
    releases = sorted(m[1] for m in (re.search(r"(\d{4}-\d\d-\d\d\.\d+)/catalog\.json$", x["href"]) for x in _json(CATALOG + "catalog.json")["links"] if x["rel"] == "child") if m)
    base, files = f"{CATALOG}{releases[-1]}/places/place/", []
    for link in _json(base + "collection.json")["links"]:
        if link["rel"] == "item":
            item = _json(urljoin(base, link["href"]))
            west, south, east, north = item["bbox"]
            if west <= box[2] and east >= box[0] and south <= box[3] and north >= box[1]:
                files += [a["href"] for a in item["assets"].values() if re.match(r"https://overturemaps-[\w.-]+\.amazonaws\.com/", a["href"])][:1]
    if not files:
        raise BookError("The business list has nothing for that place.")
    return releases[-1], files


def _piece(what):
    url, start, end = what
    return _get(url, {"Range": f"bytes={start}-{end - 1}"}, size=end - start)


def _reader(pool):
    """DuckDB, reading over https with Python itself."""
    import duckdb
    from fsspec.spec import AbstractBufferedFile, AbstractFileSystem
    real = lambda path: "https://" + path.split("://", 1)[-1]

    class Remote(AbstractBufferedFile):
        def _fetch_range(self, start, end):
            pieces = [(real(self.path), at, min(at + PIECE, end)) for at in range(start, end, PIECE)]
            return b"".join(pool.map(_piece, pieces))

    class Https(AbstractFileSystem):
        protocol, cachable = "overture", False

        @classmethod
        def _strip_protocol(cls, path):
            return path if "://" in path else "overture://" + path.lstrip("/")

        def info(self, path, **_):
            return {"name": path, "size": _get(real(path), method="HEAD"), "type": "file"}

        def modified(self, path):
            return datetime(2026, 1, 1, tzinfo=timezone.utc)

        def glob(self, path, **_):
            return [path]

        def _open(self, path, mode="rb", block_size=None, **_):
            return Remote(self, path, mode, block_size=1 << 16, cache_type="none")

    reader = duckdb.connect()
    reader.execute("SET autoinstall_known_extensions = false; SET autoload_known_extensions = false; SET threads = 8")
    reader.register_filesystem(Https())
    return reader


def _rows(box):
    """(release, rows) from the internet: name, phones, websites, emails, socials, status, confidence."""
    release, files = _files(box)
    pool = ThreadPoolExecutor(8)
    reader = _reader(pool)
    try:
        source = ", ".join(f"'overture://{f.split('://', 1)[1]}'" for f in files if "'" not in f)
        return release, reader.execute(f"""SELECT names.primary, phones, websites, emails, socials, operating_status, confidence FROM read_parquet([{source}])
            WHERE bbox.xmin BETWEEN ? AND ? AND bbox.ymin BETWEEN ? AND ?""", [box[0], box[2], box[1], box[3]]).fetchall()
    finally:
        reader.close()
        pool.shutdown()


def ready(place):
    if not BOOK.exists():
        return False
    book = _open()
    try:
        row = book.execute("SELECT day FROM cities WHERE place = ?", (place,)).fetchone()
        return bool(row) and row["day"] > (date.today() - timedelta(days=FRESH_DAYS)).isoformat()
    finally:
        book.close()


def load(place, box):
    """Fetch one city's businesses. `box`: (west, south, east, north). Takes about a minute. Returns how many."""
    from app.services.site_finder import _digits, name_key
    from app.services.web_checks import domain_of
    middle, half = ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2), (min((box[2] - box[0]) / 2 + 0.03, WIDE / 2), min((box[3] - box[1]) / 2 + 0.03, WIDE / 2))
    box = (middle[0] - half[0], middle[1] - half[1], middle[0] + half[0], middle[1] + half[1])
    with LOCK:
        try:
            release, rows = _rows(box)
        except BookError:
            raise
        except Exception as error:                          # offline, or a part of it is missing on this PC
            raise BookError(f"The business list could not be read ({type(error).__name__}).") from None
        out = []
        for name, phones, websites, emails, socials, status, sure in rows:
            social = [str(s) for s in [*(socials or []), *(websites or [])]]
            page = lambda host: next((s for s in social if domain_of(s) == host or domain_of(s).endswith("." + host)), "")
            website = next((w for w in websites or [] if not re.search(r"(?:facebook|instagram)\.com", domain_of(w))), "")
            if name and (phones or website or emails or social):
                out += [(place, name_key(name), _digits(p), name[:200], website[:400], (emails or [""])[0].lower()[:200], page("facebook.com")[:300], page("instagram.com")[:300],
                         int(status == "permanently_closed"), float(sure or 0)) for p in (phones or [""])[:3]]
        book = _open()
        try:
            with book:
                book.execute("DELETE FROM businesses WHERE place = ?", (place,))
                book.executemany(f"INSERT INTO businesses VALUES ({', '.join('?' * 10)})", out)
                book.execute("INSERT OR REPLACE INTO cities VALUES (?, ?, ?, ?)", (place, release, date.today().isoformat(), len(rows)))
        finally:
            book.close()
        return len(rows)


def look(lead):
    """What the list says about this business, the surest first: same phone, or the same name in the same city."""
    from app.services.site_finder import _digits, name_key
    if not BOOK.exists():
        return []
    phone, key = _digits(lead.get("phone")), name_key(lead.get("company"))
    book = _open()
    try:
        rows = [dict(r) for r in book.execute("SELECT * FROM businesses WHERE place = ? AND ((phone = ? AND phone != '') OR (key = ? AND key != '')) ORDER BY sure DESC LIMIT 60", (lead.get("place") or "", phone, key))]
    finally:
        book.close()
    first = key.split(" ")[0] if key else ""
    same = [r for r in rows if r["key"] == key or (first and first in r["key"].split())]             # a phone number can move to another business
    return sorted(same, key=lambda r: (r["phone"] != phone or not phone, r["closed"], -r["sure"]))
