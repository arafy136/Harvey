"""Every test starts with an empty database. Making one takes seconds, so it is made once and copied after that."""

import shutil
import tempfile
from pathlib import Path

from app.db import database, schema

_make, _ready = schema.initialize_database, []


def _empty_database():
    path = Path(database.DATABASE_PATH)
    if path.exists():
        return _make()
    if not _ready:
        _make()
        folder = tempfile.TemporaryDirectory()
        shutil.copyfile(path, Path(folder.name) / "empty.db")
        _ready.append(folder)
    else:
        shutil.copyfile(Path(_ready[0].name) / "empty.db", path)


schema.initialize_database = _empty_database
