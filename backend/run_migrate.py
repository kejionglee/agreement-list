#!/usr/bin/env python3
"""
Run database migrations manually (add new columns to existing DB).
Usage: from backend dir: python run_migrate.py
Or: python -m run_migrate (from backend)
"""
import sys

# Ensure app is importable
sys.path.insert(0, "." if __name__ == "__main__" else "")

from app.migrate import run_migrations

if __name__ == "__main__":
    run_migrations()
    print("Migration complete.")
