"""Back up users and add roles to an existing MySQL business database."""
import argparse
from datetime import datetime, timezone
import getpass
import hashlib
import json
from pathlib import Path
import re

import pymysql

from Common.config import PROJECT_ROOT, Settings


def migrate_user_roles(connection, database_name, backup_dir: Path, apply=False):
    if not re.fullmatch(r"[a-zA-Z0-9_]+", database_name):
        raise ValueError("数据库名称不合法。")
    lock_name = "plant_health_roles_" + hashlib.sha256(database_name.encode()).hexdigest()[:32]
    with connection.cursor() as cursor:
        cursor.execute("SELECT DATABASE() AS database_name")
        if cursor.fetchone()["database_name"] != database_name:
            raise ValueError("连接的数据库与迁移目标不一致。")
        cursor.execute("SELECT GET_LOCK(%s,10) AS acquired", (lock_name,))
        if cursor.fetchone()["acquired"] != 1:
            raise RuntimeError("另一个角色迁移正在执行，请稍后重试。")
        try:
            cursor.execute("""SELECT COLUMN_TYPE,IS_NULLABLE,COLUMN_DEFAULT FROM information_schema.COLUMNS
                WHERE TABLE_SCHEMA=%s AND TABLE_NAME='users' AND COLUMN_NAME='role'""", (database_name,))
            column = cursor.fetchone()
            actions = []
            if column is None:
                actions.append("ADD COLUMN role VARCHAR(16) CHARACTER SET ascii COLLATE ascii_bin NOT NULL DEFAULT 'user' AFTER bio")
            else:
                if column != {"COLUMN_TYPE": "varchar(16)", "IS_NULLABLE": "NO", "COLUMN_DEFAULT": "user"}:
                    raise ValueError("已有 role 字段定义不同，拒绝自动覆盖。")
                cursor.execute("SELECT COUNT(*) AS total FROM users WHERE role NOT IN ('user','admin')")
                if cursor.fetchone()["total"]:
                    raise ValueError("存在未知角色，拒绝自动更改已有用户。")
            cursor.execute("""SELECT DISTINCT INDEX_NAME FROM information_schema.STATISTICS
                WHERE TABLE_SCHEMA=%s AND TABLE_NAME='users'""", (database_name,))
            if "ix_users_role_id" not in {row["INDEX_NAME"] for row in cursor.fetchall()}:
                actions.append("ADD KEY ix_users_role_id (role,id)")
            cursor.execute("""SELECT CONSTRAINT_NAME FROM information_schema.TABLE_CONSTRAINTS
                WHERE TABLE_SCHEMA=%s AND TABLE_NAME='users' AND CONSTRAINT_TYPE='CHECK'""", (database_name,))
            if "ck_users_role" not in {row["CONSTRAINT_NAME"] for row in cursor.fetchall()}:
                actions.append("ADD CONSTRAINT ck_users_role CHECK (role IN ('user','admin'))")
            cursor.execute("SELECT COUNT(*) AS total FROM users")
            report = {"database": database_name, "user_count": cursor.fetchone()["total"],
                      "changes": actions, "applied": False}
            if apply and actions:
                backup_dir.mkdir(parents=True, exist_ok=False)
                cursor.execute("SHOW CREATE TABLE users")
                (backup_dir / "users-schema.sql").write_text(cursor.fetchone()["Create Table"] + ";\n", encoding="utf-8")
                cursor.execute("SELECT * FROM users ORDER BY id")
                (backup_dir / "users-before.json").write_text(
                    json.dumps(cursor.fetchall(), ensure_ascii=False, indent=2, default=str), encoding="utf-8")
                cursor.execute("ALTER TABLE users " + ", ".join(actions))
                connection.commit()
                report["applied"] = True
                report["backup_dir"] = str(backup_dir)
                (backup_dir / "migration-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            return report
        finally:
            cursor.execute("SELECT RELEASE_LOCK(%s)", (lock_name,))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Back up users and apply the role migration")
    parser.add_argument("--db-user", default="root", help="Database operator with ALTER privileges")
    args = parser.parse_args()
    settings = Settings.from_env()
    if settings.database_backend != "mysql":
        parser.error("请先配置 DATABASE_BACKEND=mysql。")
    password = getpass.getpass("数据库管理账号密码（不会写入配置）：")
    connection = pymysql.connect(
        host=settings.db_host, port=settings.db_port, user=args.db_user, password=password,
        database=settings.db_name, charset="utf8mb4", cursorclass=pymysql.cursors.DictCursor,
        connect_timeout=settings.db_timeout_seconds, read_timeout=settings.db_timeout_seconds,
        write_timeout=settings.db_timeout_seconds,
        ssl={"ca": settings.db_ssl_ca, "check_hostname": bool(settings.db_ssl_ca)} if settings.db_ssl else None,
        init_command="SET time_zone = '+00:00'",
    )
    try:
        backup = PROJECT_ROOT / ".reorganization-backup" / ("before-user-roles-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ"))
        print(json.dumps(migrate_user_roles(connection, settings.db_name, backup, args.apply), ensure_ascii=False, indent=2))
    finally:
        connection.close()


if __name__ == "__main__":
    main()
