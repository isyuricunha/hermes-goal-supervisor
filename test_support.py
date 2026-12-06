"""Shared transaction fixtures that always release their SQLite handle."""
from contextlib import closing, contextmanager
import sqlite3

@contextmanager
def transaction(*args, **kwargs):
    with closing(sqlite3.connect(*args, **kwargs)) as db, db:
        yield db
