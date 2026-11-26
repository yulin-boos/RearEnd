"""Set the first administrator from an existing account using local database access."""
import argparse
import json

from Common.config import Settings
from Common.database import Database
from Common.errors import UserError
from Users.mysql_store import MySQLUserStore
from Users.store import UserStore


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("username", help="An existing registered username")
    args = parser.parse_args()
    settings = Settings.from_env()
    database = Database(settings) if settings.database_backend == "mysql" else None
    try:
        if database:
            database.verify_schema()
        store = MySQLUserStore(database, settings.auth_session_ttl_seconds) if database else UserStore(settings.chat_db_path, settings.auth_session_ttl_seconds)
        store.initialize()
        user = store.bootstrap_admin(args.username)
        print(json.dumps({"id": user.id, "username": user.username, "role": user.role}, ensure_ascii=False))
    except UserError as error:
        parser.exit(1, str(error) + "\n")
    finally:
        if database:
            database.close()


if __name__ == "__main__":
    main()
