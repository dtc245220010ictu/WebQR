from flask_sqlalchemy import SQLAlchemy
from flask_login import UserMixin
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime, timezone
import uuid

db = SQLAlchemy()


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


# 1. Bảng tài khoản
class User(UserMixin, db.Model):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)

    username = db.Column(
        db.String(50), unique=True, nullable=False
    )

    password_hash = db.Column(
        db.String(255), nullable=False
    )

    full_name = db.Column(
        db.String(100), nullable=False
    )

    student_code = db.Column(
        db.String(30), unique=True, nullable=True
    )

    role = db.Column(
        db.String(20), nullable=False
    )

    created_at = db.Column(
        db.DateTime, default=utc_now
    )

    __table_args__ = (
        db.CheckConstraint(
            "role IN ('teacher', 'student')"
        ),
    )

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(
            self.password_hash, password
        )


# 2. Bảng lớp học
class Classroom(db.Model):
    __tablename__ = "classes"

    id = db.Column(db.Integer, primary_key=True)

    class_code = db.Column(
        db.String(30), unique=True, nullable=False
    )

    class_name = db.Column(
        db.String(100), nullable=False
    )

    teacher_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=False
    )

    created_at = db.Column(
        db.DateTime, default=utc_now
    )

    teacher = db.relationship(
        "User", backref="teaching_classes"
    )


# 3. Bảng sinh viên thuộc lớp
class ClassStudent(db.Model):
    __tablename__ = "class_students"

    id = db.Column(db.Integer, primary_key=True)

    class_id = db.Column(
        db.Integer,
        db.ForeignKey("classes.id"),
        nullable=False
    )

    student_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=False
    )

    classroom = db.relationship(
        "Classroom", backref="members"
    )

    student = db.relationship(
        "User", backref="enrollments"
    )

    __table_args__ = (
        db.UniqueConstraint(
            "class_id",
            "student_id",
            name="unique_class_student"
        ),
    )


# 4. Bảng phiên điểm danh
class AttendanceSession(db.Model):
    __tablename__ = "attendance_sessions"

    id = db.Column(
        db.String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4())
    )

    class_id = db.Column(
        db.Integer,
        db.ForeignKey("classes.id"),
        nullable=False
    )

    created_at = db.Column(
        db.DateTime, default=utc_now, nullable=False
    )

    expires_at = db.Column(
        db.DateTime, nullable=False
    )

    status = db.Column(
        db.String(20),
        default="open",
        nullable=False
    )

    classroom = db.relationship(
        "Classroom", backref="sessions"
    )

    __table_args__ = (
        db.CheckConstraint(
            "status IN ('open', 'closed')"
        ),
    )

    def is_valid(self):
        return (
            self.status == "open"
            and utc_now() < self.expires_at
        )


# 5. Bảng kết quả điểm danh
class SessionStudent(db.Model):
    """Ảnh chụp danh sách lớp tại thời điểm mở phiên điểm danh."""

    __tablename__ = "session_students"

    id = db.Column(db.Integer, primary_key=True)

    session_id = db.Column(
        db.String(36),
        db.ForeignKey("attendance_sessions.id"),
        nullable=False,
    )

    student_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=False,
    )

    student_code = db.Column(db.String(30), nullable=False)

    full_name = db.Column(db.String(100), nullable=False)

    attendance_session = db.relationship(
        "AttendanceSession", backref="roster"
    )

    student = db.relationship("User")

    __table_args__ = (
        db.UniqueConstraint(
            "session_id",
            "student_id",
            name="unique_session_student",
        ),
    )


class OutsideRosterScan(db.Model):
    """Lần quét QR hợp lệ của sinh viên không thuộc danh sách phiên."""

    __tablename__ = "outside_roster_scans"

    id = db.Column(db.Integer, primary_key=True)

    session_id = db.Column(
        db.String(36),
        db.ForeignKey("attendance_sessions.id"),
        nullable=False,
    )

    student_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=False,
    )

    scanned_at = db.Column(db.DateTime, default=utc_now, nullable=False)

    attendance_session = db.relationship(
        "AttendanceSession", backref="outside_roster_scans"
    )

    student = db.relationship("User")

    __table_args__ = (
        db.UniqueConstraint(
            "session_id",
            "student_id",
            name="unique_outside_roster_scan",
        ),
    )


class SessionQrPolicy(db.Model):
    """Chính sách phát QR riêng của một phiên điểm danh."""

    __tablename__ = "session_qr_policies"

    id = db.Column(db.Integer, primary_key=True)

    session_id = db.Column(
        db.String(36),
        db.ForeignKey("attendance_sessions.id"),
        unique=True,
        nullable=False,
    )

    # share: QR giữ nguyên đến hết phiên; dynamic: QR làm mới liên tục.
    qr_mode = db.Column(db.String(20), nullable=False, default="share")

    qr_nonce = db.Column(db.String(128), nullable=True)

    nonce_expires_at = db.Column(db.DateTime, nullable=True)

    attendance_session = db.relationship(
        "AttendanceSession",
        backref=db.backref("qr_policy", uselist=False),
    )

    __table_args__ = (
        db.CheckConstraint("qr_mode IN ('share', 'dynamic')"),
    )


class AttendanceRecord(db.Model):
    __tablename__ = "attendance_records"

    id = db.Column(db.Integer, primary_key=True)

    session_id = db.Column(
        db.String(36),
        db.ForeignKey("attendance_sessions.id"),
        nullable=False
    )

    student_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id"),
        nullable=False
    )

    check_in_time = db.Column(
        db.DateTime, default=utc_now, nullable=False
    )

    attendance_session = db.relationship(
        "AttendanceSession", backref="records"
    )

    student = db.relationship(
        "User", backref="attendance_records"
    )

    __table_args__ = (
        db.UniqueConstraint(
            "session_id",
            "student_id",
            name="unique_attendance"
        ),
    )
