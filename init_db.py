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
            credentials = initialize_demo_data()
        else:
            ensure_database_schema()
            credentials = None
    print("Database schema is ready.")
    if credentials:
        print("Demo credentials (shown once):")
        for username, password in credentials.items():
            print(f"- {username}: {password}")
