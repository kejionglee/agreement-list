"""Legacy backfill helper.

Run from ``backend/`` after taking a database backup. The shared migration
runner creates any missing tables/columns before this script updates values.
"""
from sqlalchemy import text

from app.database import engine
from app.migrate import run_migrations


def fix_and_backfill():
    run_migrations()
    with engine.begin() as conn:
        conn.execute(text("""
            UPDATE agreements
            SET inland_pct_buyer = 30, agent_pct_buyer = 70 
            WHERE inland_pct_buyer IS NULL OR agent_pct_buyer IS NULL
        """))
        conn.execute(text("""
            UPDATE agreements
            SET inland_pct = 0, agent_pct = 100,
                inland_pct_buyer = 0, agent_pct_buyer = 100
            WHERE lower(trim(coalesce(pbb, ''))) = 'yes'
        """))
    print("Migration and buyer-split backfill complete.")


if __name__ == "__main__":
    fix_and_backfill()
