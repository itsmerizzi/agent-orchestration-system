import os

import psycopg
import pytest


@pytest.fixture(scope="session", autouse=True)
def test_db():
    """Fresh database seeded from data/seed.sql; DATABASE_URL points tools at it."""
    admin_url = os.environ["ADMIN_DATABASE_URL"]
    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute("DROP DATABASE IF EXISTS triage_test")
        admin.execute("CREATE DATABASE triage_test")
    url = admin_url.rsplit("/", 1)[0] + "/triage_test"
    with psycopg.connect(url) as conn, open(os.environ["SEED_SQL"]) as f:
        conn.execute(f.read())
    os.environ["DATABASE_URL"] = url
    yield
    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute("DROP DATABASE triage_test")
