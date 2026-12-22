"""Connection to the isolated local Shwas-v2 database."""

from pathlib import Path
import pymysql
from dotenv import dotenv_values

BACKEND = Path(__file__).resolve().parents[2]


def connect():
    env = dotenv_values(BACKEND / ".env")
    if (
        env.get("MYSQL_DATABASE") != "shwas_v2"
        or env.get("MYSQL_HOST") not in ("localhost", "127.0.0.1")
        or env.get("MYSQL_PORT") != "3306"
    ):
        raise ValueError("Unexpected database target")
    return pymysql.connect(
        host=env["MYSQL_HOST"],
        port=3306,
        user=env["MYSQL_USER"],
        password=env["MYSQL_PASSWORD"],
        database="shwas_v2",
        charset="utf8mb4",
        cursorclass=pymysql.cursors.DictCursor,
        connect_timeout=5,
        read_timeout=90,
        write_timeout=90,
    )
