"""Persistent publication choices for imported catalogs and platform services."""
from contextlib import closing
from pathlib import Path
import sqlite3


class PublicationStore:
    def __init__(self, path: Path):
        self.path = path

    def initialize(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS disabled_items (
                section TEXT NOT NULL, item_id TEXT NOT NULL, PRIMARY KEY(section, item_id))""")

    def disabled(self, section: str) -> set[str]:
        with closing(sqlite3.connect(self.path)) as db:
            return {row[0] for row in db.execute("SELECT item_id FROM disabled_items WHERE section=?", (section,))}

    def set_enabled(self, section: str, item_id: str, enabled: bool):
        with closing(sqlite3.connect(self.path)) as db, db:
            if enabled:
                db.execute("DELETE FROM disabled_items WHERE section=? AND item_id=?", (section, item_id))
            else:
                db.execute("INSERT OR IGNORE INTO disabled_items(section,item_id) VALUES(?,?)", (section, item_id))
