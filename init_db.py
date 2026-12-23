"""Khởi tạo schema cho PostgreSQL/Neon trước hoặc sau lần deploy đầu tiên."""

import argparse

from app import app, ensure_database_schema, initialize_demo_data


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--seed-demo",
        action="store_true",
        help="Tạo gv01, sv01 và sv02 nếu database còn trống.",
    )
    arguments = parser.parse_args()
    with app.app_context():
        if arguments.seed_demo:
            password = initialize_demo_data()
        else:
            ensure_database_schema()
            password = None
    print("Database schema is ready.")
    if password:
        print("Demo password (shown once):", password)
