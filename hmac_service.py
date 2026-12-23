"""Tạo và xác minh dữ liệu QR được bảo vệ bằng HMAC-SHA256."""

import base64
import hashlib
import hmac
import io
import json

import qrcode
from flask import current_app


def get_secret_key() -> bytes:
    key = bytes.fromhex(current_app.config["HMAC_SECRET_KEY"])
    if len(key) != 32:
        raise ValueError("Khóa HMAC phải có 32 byte")
    return key


def normalize_data(data: dict) -> bytes:
    """Chuẩn hóa JSON để hai bên luôn ký cùng một chuỗi byte."""
    return json.dumps(
        data,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def generate_hmac(data: dict) -> str:
    return hmac.new(get_secret_key(), normalize_data(data), hashlib.sha256).hexdigest()


def verify_hmac(data: dict, received_hmac: object) -> bool:
    if not isinstance(received_hmac, str) or len(received_hmac) != 64:
        return False
    try:
        int(received_hmac, 16)
    except ValueError:
        return False
    return hmac.compare_digest(generate_hmac(data), received_hmac)


def create_qr_data(
    attendance_session,
    nonce: str | None = None,
    nonce_expires_at: str | None = None,
) -> dict:
    data = {
        "session_id": attendance_session.id,
        "class_id": attendance_session.class_id,
        "expires_at": attendance_session.expires_at.isoformat() + "Z",
    }
    if nonce is not None and nonce_expires_at is not None:
        data["nonce"] = nonce
        data["nonce_expires_at"] = nonce_expires_at
    return {"data": data, "hmac": generate_hmac(data)}


def generate_qr_image(qr_data: dict) -> str:
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=10,
        border=4,
    )
    qr.add_data(json.dumps(qr_data, separators=(",", ":"), ensure_ascii=False))
    qr.make(fit=True)
    image = qr.make_image(fill_color="black", back_color="white")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def verify_qr_data(qr_data: object) -> bool:
    """Chỉ chấp nhận đúng định dạng QR do hệ thống phát hành."""
    if not isinstance(qr_data, dict) or set(qr_data) != {"data", "hmac"}:
        return False

    data = qr_data["data"]
    static_fields = {"session_id", "class_id", "expires_at"}
    dynamic_fields = static_fields | {"nonce", "nonce_expires_at"}
    if not isinstance(data, dict) or frozenset(data) not in {frozenset(static_fields), frozenset(dynamic_fields)}:
        return False
    if not isinstance(data["session_id"], str) or not data["session_id"]:
        return False
    if type(data["class_id"]) is not int or data["class_id"] < 1:
        return False
    if not isinstance(data["expires_at"], str) or not data["expires_at"]:
        return False
    if set(data) == dynamic_fields:
        if not isinstance(data["nonce"], str) or len(data["nonce"]) < 16:
            return False
        if not isinstance(data["nonce_expires_at"], str) or not data["nonce_expires_at"]:
            return False

    return verify_hmac(data, qr_data["hmac"])
