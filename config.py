"""Cấu hình ứng dụng.

Khóa phiên Flask và khóa HMAC được tách riêng. Khi chạy lần đầu, hai khóa
ngẫu nhiên 32 byte sẽ được tạo trong tệp .env cục bộ (không đưa vào Git).
"""

import os
import secrets
from datetime import timedelta
from pathlib import Path
from urllib.parse import quote_plus

from dotenv import load_dotenv


ENV_FILE = Path(__file__).with_name(".env")


def normalize_database_url(url: str) -> str:
    """Đổi URL Postgres chung sang dialect psycopg của SQLAlchemy."""
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url.removeprefix("postgres://")
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url.removeprefix("postgresql://")
    return url


def build_mysql_url(
    host: str,
    port: str,
    user: str,
    password: str,
    database: str,
) -> str:
    return (
        "mysql+pymysql://"
        f"{quote_plus(user)}:{quote_plus(password)}@{host}:{port}/{quote_plus(database)}"
        "?charset=utf8mb4"
    )


def configured_database_url() -> str:
    """Ưu tiên URL triển khai, sau đó là thông số MySQL local, rồi SQLite."""
    database_url = os.getenv("DATABASE_URL")
    if database_url:
        return normalize_database_url(database_url)

    mysql_host = os.getenv("MYSQL_HOST")
    if mysql_host:
        return build_mysql_url(
            mysql_host,
            os.getenv("MYSQL_PORT", "3306"),
            os.getenv("MYSQL_USER", "root"),
            os.getenv("MYSQL_PASSWORD", ""),
            os.getenv("MYSQL_DATABASE", "qr_attendance"),
        )
    return "sqlite:///attendance.db"


def ensure_local_secrets() -> None:
    """Tạo cấu hình bí mật tối thiểu cho lần chạy cục bộ đầu tiên."""
    if ENV_FILE.exists() or (os.getenv("SECRET_KEY") and os.getenv("HMAC_SECRET_KEY")):
        return

    try:
        ENV_FILE.write_text(
            "SECRET_KEY=" + secrets.token_hex(32) + "\n"
            "HMAC_SECRET_KEY=" + secrets.token_hex(32) + "\n",
            encoding="utf-8",
        )
    except OSError:
        # Môi trường serverless chỉ đọc: khóa phải được cấp qua biến môi trường.
        return


ensure_local_secrets()
load_dotenv(ENV_FILE, override=False)


class Config:
    SECRET_KEY = os.getenv("SECRET_KEY")
    HMAC_SECRET_KEY = os.getenv("HMAC_SECRET_KEY")
    SQLALCHEMY_DATABASE_URI = configured_database_url()
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # Giữ phiên trên chính thiết bị đã đăng nhập; có thể đổi bằng biến môi trường.
    PERMANENT_SESSION_LIFETIME = timedelta(
        days=max(1, int(os.getenv("SESSION_LIFETIME_DAYS", "30")))
    )
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    # Đặt SESSION_COOKIE_SECURE=true khi triển khai qua HTTPS.
    SESSION_COOKIE_SECURE = os.getenv(
        "SESSION_COOKIE_SECURE", "true" if os.getenv("VERCEL") else "false"
    ).lower() == "true"
    AUTO_CREATE_SCHEMA = os.getenv("AUTO_CREATE_SCHEMA", "true").lower() == "true"

    MAX_CONTENT_LENGTH = 2 * 1024 * 1024

    if not SECRET_KEY or not HMAC_SECRET_KEY:
        raise ValueError("Chưa cấu hình SECRET_KEY và HMAC_SECRET_KEY trong .env")

    try:
        hmac_key = bytes.fromhex(HMAC_SECRET_KEY)
    except ValueError as error:
        raise ValueError("HMAC_SECRET_KEY phải là chuỗi hex hợp lệ") from error
    if len(hmac_key) != 32:
        raise ValueError("HMAC_SECRET_KEY phải có đúng 32 byte")
