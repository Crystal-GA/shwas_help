"""Connect to local MySQL; use --init to create the Shwas v2 database."""

import argparse
from pathlib import Path

import pymysql
from dotenv import dotenv_values, set_key
from sqlalchemy.engine import URL

ENV_PATH = Path(__file__).resolve().parents[1] / ".env"
DATABASE = "shwas_v2"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--init", action="store_true", help="Create the database and save DATABASE_URL."
    )
    args = parser.parse_args()
    env = dotenv_values(ENV_PATH)

    try:
        host = env.get("MYSQL_HOST", "127.0.0.1")
        port = int(env.get("MYSQL_PORT", "3306"))
        user, password = env.get("MYSQL_USER"), env.get("MYSQL_PASSWORD")
        if (
            host not in ("localhost", "127.0.0.1")
            or port != 3306
            or env.get("MYSQL_DATABASE") != DATABASE
        ):
            raise ValueError("Use local MySQL on port 3306 with database shwas_v2.")
        if not user or not password:
            raise ValueError("Set MYSQL_USER and MYSQL_PASSWORD in backend/.env.")

        with pymysql.connect(
            host=host,
            port=port,
            user=user,
            password=password,
            charset="utf8mb4",
            connect_timeout=5,
            read_timeout=10,
            write_timeout=10,
            autocommit=True,
        ) as connection:
            with connection.cursor() as cursor:
                if args.init:
                    cursor.execute(
                        "CREATE DATABASE IF NOT EXISTS `shwas_v2` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci"
                    )
                connection.select_db(DATABASE)
                cursor.execute("SET time_zone = '+00:00'")
                cursor.execute("SELECT VERSION()")
                version = cursor.fetchone()[0]
                cursor.execute(
                    "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema=%s",
                    (DATABASE,),
                )
                tables = cursor.fetchone()[0]

        if args.init:
            url = URL.create(
                "mysql+pymysql",
                username=user,
                password=password,
                host=host,
                port=port,
                database=DATABASE,
                query={"charset": "utf8mb4"},
            )
            set_key(
                str(ENV_PATH),
                "DATABASE_URL",
                url.render_as_string(hide_password=False),
                quote_mode="always",
            )
        print(
            f"Connected: {DATABASE} at {host}:{port} | MySQL {version} | {tables} tables | UTC"
        )
        return 0
    except ValueError as error:
        print(f"Configuration error: {error}")
    except pymysql.MySQLError as error:
        code = (
            error.args[0]
            if error.args and isinstance(error.args[0], int)
            else "unknown"
        )
        print(
            f"MySQL error {code}: check the server, credentials and database permissions."
        )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
