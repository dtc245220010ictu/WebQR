"""Ứng dụng điểm danh QR có xác thực HMAC-SHA256."""

import base64
import csv
import io
import json
import os
import re
import secrets
import unicodedata
from datetime import timedelta
from threading import Lock

from flask import Flask, abort, flash, jsonify, redirect, render_template, request, send_file, session, url_for
from flask_login import LoginManager, current_user, login_required, login_user, logout_user
from flask_wtf import CSRFProtect
from openpyxl import Workbook, load_workbook
from sqlalchemy import or_, text
from sqlalchemy.exc import IntegrityError

from config import Config
from hmac_service import create_qr_data, generate_qr_image, verify_qr_data
from models import AttendanceRecord, AttendanceSession, ClassStudent, Classroom, OutsideRosterScan, SessionQrPolicy, SessionStudent, User, db, utc_now


app = Flask(__name__)
app.config.from_object(Config)
csrf = CSRFProtect(app)
db.init_app(app)

login_manager = LoginManager(app)
login_manager.login_view = "login"

USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_.-]{3,30}$")
PASSWORD_MIN_LENGTH = 8
PASSWORD_MAX_LENGTH = 128
DEFAULT_STUDENT_PASSWORD = "sv123456"
DEFAULT_TEACHER_PASSWORD = "gv123456"
MAX_ROSTER_ROWS = 500
QR_DYNAMIC_TTL_SECONDS = 15
schema_lock = Lock()
schema_initialized = False


def ensure_database_schema() -> None:
    """Khởi tạo bảng một lần cho mỗi instance, kể cả Vercel Function."""
    global schema_initialized
    if schema_initialized or not app.config["AUTO_CREATE_SCHEMA"]:
        return
    with schema_lock:
        if not schema_initialized:
            db.create_all()
            schema_initialized = True


@app.before_request
def initialize_schema_before_request():
    ensure_database_schema()


@login_manager.user_loader
def load_user(user_id: str):
    return db.session.get(User, int(user_id))


@app.template_filter("vn_datetime")
def format_vietnam_time(value):
    if value is None:
        return ""
    return (value + timedelta(hours=7)).strftime("%d/%m/%Y %H:%M:%S")


@app.after_request
def add_security_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "same-origin"
    if current_user.is_authenticated:
        response.headers["Cache-Control"] = "no-store"
    return response


@app.errorhandler(403)
def forbidden(_error):
    return render_template("error.html", code=403, message="Bạn không có quyền truy cập nội dung này."), 403


@app.errorhandler(404)
def not_found(_error):
    return render_template("error.html", code=404, message="Không tìm thấy nội dung yêu cầu."), 404


@app.errorhandler(413)
def request_too_large(_error):
    flash("Dữ liệu gửi lên quá lớn.", "error")
    return redirect(request.referrer or url_for("dashboard"))


def notify(message: str, category: str = "success", endpoint: str = "dashboard", **values):
    flash(message, category)
    return redirect(url_for(endpoint, **values))


def require_teacher() -> None:
    if current_user.role != "teacher":
        abort(403)


def owned_class(class_id: int) -> Classroom:
    require_teacher()
    return Classroom.query.filter_by(id=class_id, teacher_id=current_user.id).first_or_404()


def create_user(username: str, full_name: str, password: str, role: str = "student") -> User:
    user = User(
        username=username,
        full_name=full_name,
        student_code=username if role == "student" else None,
        role=role,
    )
    user.set_password(password)
    db.session.add(user)
    db.session.flush()
    return user


def normalized_label(value) -> str:
    """So sánh nhãn cột tiếng Việt không phụ thuộc dấu hoặc viết hoa."""
    text_value = unicodedata.normalize("NFD", str(value or "").strip().lower())
    return "".join(character for character in text_value if not unicodedata.combining(character))


def parse_roster_rows(rows) -> list[tuple[str, str]]:
    """Đọc mã sinh viên và họ tên từ hai cột đầu của danh sách điểm danh."""
    students = []
    seen_codes = set()
    header_names = {"ma sinh vien", "mssv", "student code", "username", "tai khoan"}

    for row_number, row in enumerate(rows, start=1):
        values = list(row)
        code = str(values[0] or "").strip().lower() if values else ""
        name = str(values[1] or "").strip() if len(values) > 1 else ""
        if not code:
            continue
        if row_number == 1 and normalized_label(code) in header_names:
            continue
        if not USERNAME_PATTERN.fullmatch(code):
            raise ValueError(f"Dòng {row_number}: mã sinh viên không hợp lệ.")
        if len(name) > 100:
            raise ValueError(f"Dòng {row_number}: họ tên không được quá 100 ký tự.")
        if code in seen_codes:
            continue
        seen_codes.add(code)
        students.append((code, name or f"Sinh viên {code}"))
        if len(students) > MAX_ROSTER_ROWS:
            raise ValueError(f"Danh sách tối đa {MAX_ROSTER_ROWS} sinh viên.")

    if not students:
        raise ValueError("Danh sách tải lên chưa có mã sinh viên hợp lệ.")
    return students


def parse_roster_upload(upload) -> list[tuple[str, str]]:
    """Đọc danh sách .xlsx hoặc .csv trong bộ nhớ, không lưu tệp lên máy chủ."""
    if upload is None or not upload.filename:
        raise ValueError("Hãy chọn tệp danh sách điểm danh.")

    filename = upload.filename.lower()
    if filename.endswith(".csv"):
        try:
            text_value = upload.read().decode("utf-8-sig")
        except UnicodeDecodeError as error:
            raise ValueError("Tệp CSV cần được lưu theo mã hóa UTF-8.") from error
        return parse_roster_rows(csv.reader(io.StringIO(text_value)))

    if not filename.endswith(".xlsx"):
        raise ValueError("Chỉ hỗ trợ tệp Excel .xlsx hoặc CSV .csv.")

    workbook = None
    try:
        workbook = load_workbook(upload, read_only=True, data_only=True)
        rows = list(workbook.active.iter_rows(values_only=True))
    except Exception as error:
        raise ValueError("Không thể đọc tệp Excel. Hãy dùng tệp .xlsx hợp lệ.") from error
    finally:
        if workbook is not None:
            workbook.close()
    return parse_roster_rows(rows)


def build_uploaded_roster(classroom: Classroom, upload) -> list[User]:
    """Tạo tài khoản mặc định nếu cần, thêm vào lớp và trả danh sách của phiên."""
    roster = []
    member_ids = {membership.student_id for membership in classroom.members}
    for code, full_name in parse_roster_upload(upload):
        student = User.query.filter(or_(User.username == code, User.student_code == code)).first()
        if student is not None and student.role != "student":
            raise ValueError(f"Mã {code} đang thuộc một tài khoản không phải sinh viên.")
        if student is None:
            student = create_user(code, full_name, DEFAULT_STUDENT_PASSWORD)
        if student.id not in member_ids:
            db.session.add(ClassStudent(classroom=classroom, student=student))
            member_ids.add(student.id)
        roster.append(student)
    return roster


def add_student_to_open_session_rosters(classroom: Classroom, student: User) -> int:
    """Đồng bộ sinh viên mới vào các phiên đang mở của chính lớp đó."""
    added_count = 0
    for attendance_session in classroom.sessions:
        if not attendance_session.is_valid():
            continue
        roster_item = SessionStudent.query.filter_by(
            session_id=attendance_session.id, student_id=student.id
        ).first()
        if roster_item is None:
            db.session.add(
                SessionStudent(
                    session_id=attendance_session.id,
                    student_id=student.id,
                    student_code=student.student_code or student.username,
                    full_name=student.full_name,
                )
            )
            added_count += 1
        else:
            roster_item.full_name = student.full_name
    return added_count


def current_qr_data(attendance_session: AttendanceSession):
    """Trả về QR đang hợp lệ; QR động hết lượt sẽ không được chấp nhận."""
    policy = attendance_session.qr_policy
    if policy is None or policy.qr_mode == "share":
        return create_qr_data(attendance_session)
    if not policy.qr_nonce or not policy.nonce_expires_at or utc_now() >= policy.nonce_expires_at:
        return None
    return create_qr_data(
        attendance_session,
        nonce=policy.qr_nonce,
        nonce_expires_at=policy.nonce_expires_at.isoformat() + "Z",
    )


def refresh_qr_data(attendance_session: AttendanceSession):
    """Làm mới QR động khi đã hết 15 giây; QR chia sẻ không bị thay đổi."""
    policy = attendance_session.qr_policy
    if policy is not None and policy.qr_mode == "dynamic":
        if not policy.nonce_expires_at or utc_now() >= policy.nonce_expires_at:
            policy.qr_nonce = secrets.token_urlsafe(18)
            policy.nonce_expires_at = utc_now() + timedelta(seconds=QR_DYNAMIC_TTL_SECONDS)
            db.session.commit()
    return current_qr_data(attendance_session)


def initialize_demo_data() -> dict[str, str] | None:
    """Tạo các tài khoản demo riêng biệt ở lần khởi chạy đầu tiên."""
    ensure_database_schema()
    if User.query.first():
        return None

    credentials = {
        "gv01": DEFAULT_TEACHER_PASSWORD,
        "sv01": DEFAULT_STUDENT_PASSWORD,
        "sv02": DEFAULT_STUDENT_PASSWORD,
    }
    teacher = create_user("gv01", "Giảng viên demo", credentials["gv01"], "teacher")
    classroom = Classroom(class_code="CNTT1", class_name="Mật mã học", teacher_id=teacher.id)
    db.session.add(classroom)
    for code, name in (("sv01", "Trần Thanh Hà"), ("sv02", "Lê Minh Quân")):
        student = create_user(code, name, credentials[code])
        db.session.add(ClassStudent(classroom=classroom, student=student))
    db.session.commit()
    return credentials


@app.route("/")
def index():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard"))
    return redirect(url_for("login"))


@app.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard"))

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        user = User.query.filter_by(username=username).first()
        if user is None or not user.check_password(password):
            flash("Sai tên đăng nhập hoặc mật khẩu.", "error")
            return render_template("login.html"), 401
        session.clear()
        login_user(user)
        session.permanent = True
        return redirect(url_for("dashboard"))
    return render_template("login.html")


@app.post("/logout")
@login_required
def logout():
    logout_user()
    session.clear()
    return redirect(url_for("login"))


@app.route("/account/password", methods=["GET", "POST"])
@login_required
def change_own_password():
    """Cho phép mọi tài khoản tự đổi mật khẩu sau khi đăng nhập."""
    if request.method == "POST":
        current_password = request.form.get("current_password", "")
        new_password = request.form.get("new_password", "")
        confirmation = request.form.get("confirmation", "")
        if not current_user.check_password(current_password):
            return notify("Mật khẩu hiện tại không đúng.", "error", "change_own_password")
        if not PASSWORD_MIN_LENGTH <= len(new_password) <= PASSWORD_MAX_LENGTH:
            return notify(
                f"Mật khẩu mới phải từ {PASSWORD_MIN_LENGTH} đến {PASSWORD_MAX_LENGTH} ký tự.",
                "error",
                "change_own_password",
            )
        if new_password != confirmation:
            return notify("Xác nhận mật khẩu mới chưa khớp.", "error", "change_own_password")
        current_user.set_password(new_password)
        db.session.commit()
        return notify("Đã đổi mật khẩu. Hãy giữ mật khẩu mới của bạn an toàn.", endpoint="change_own_password")
    return render_template("account_password.html")


@app.get("/dashboard")
@login_required
def dashboard():
    if current_user.role == "teacher":
        classes = (
            Classroom.query.filter_by(teacher_id=current_user.id)
            .order_by(Classroom.created_at.desc())
            .all()
        )
        return render_template("dashboard.html", classes=classes)

    memberships = (
        ClassStudent.query.filter_by(student_id=current_user.id)
        .join(Classroom)
        .order_by(Classroom.class_code)
        .all()
    )
    records = (
        AttendanceRecord.query.filter_by(student_id=current_user.id)
        .order_by(AttendanceRecord.check_in_time.desc())
        .limit(10)
        .all()
    )
    return render_template("dashboard.html", memberships=memberships, records=records)


@app.route("/classes", methods=["GET", "POST"])
@login_required
def classes():
    require_teacher()
    if request.method == "POST":
        class_code = request.form.get("class_code", "").strip().upper()
        class_name = request.form.get("class_name", "").strip()
        if not class_code or not class_name or len(class_code) > 30 or len(class_name) > 100:
            return notify("Mã lớp hoặc tên lớp không hợp lệ.", "error", "classes")
        db.session.add(Classroom(class_code=class_code, class_name=class_name, teacher_id=current_user.id))
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            return notify("Mã lớp đã tồn tại.", "error", "classes")
        return notify("Đã tạo lớp học.", endpoint="classes")

    class_list = (
        Classroom.query.filter_by(teacher_id=current_user.id)
        .order_by(Classroom.created_at.desc())
        .all()
    )
    return render_template("classes.html", classes=class_list)


@app.route("/classes/<int:class_id>", methods=["GET", "POST"])
@login_required
def class_detail(class_id: int):
    classroom = owned_class(class_id)
    if request.method == "POST":
        class_name = request.form.get("class_name", "").strip()
        if not class_name or len(class_name) > 100:
            return notify("Tên lớp không hợp lệ.", "error", "class_detail", class_id=class_id)
        classroom.class_name = class_name
        db.session.commit()
        return notify("Đã cập nhật tên lớp.", endpoint="class_detail", class_id=class_id)
    sessions = sorted(classroom.sessions, key=lambda item: item.created_at, reverse=True)
    return render_template("students.html", classroom=classroom, sessions=sessions)


@app.post("/classes/<int:class_id>/delete")
@login_required
def delete_class(class_id: int):
    classroom = owned_class(class_id)
    if classroom.members or classroom.sessions:
        return notify("Chỉ xóa được lớp trống chưa có phiên điểm danh.", "error", "class_detail", class_id=class_id)
    db.session.delete(classroom)
    db.session.commit()
    return notify("Đã xóa lớp học.", endpoint="classes")


@app.route("/classes/<int:class_id>/students", methods=["GET", "POST"])
@login_required
def students(class_id: int):
    classroom = owned_class(class_id)
    if request.method == "POST":
        username = request.form.get("username", "").strip().lower()
        full_name = request.form.get("full_name", "").strip()
        if not USERNAME_PATTERN.fullmatch(username):
            return notify("Tài khoản sinh viên dài 3–30 ký tự, chỉ gồm chữ, số, ., _ hoặc -.", "error", "students", class_id=class_id)

        student = User.query.filter(
            or_(User.username == username, User.student_code == username), User.role == "student"
        ).first()
        created_new_student = student is None
        if full_name and len(full_name) > 100:
            return notify(
                "Họ tên không được quá 100 ký tự.",
                "error",
                "students",
                class_id=class_id,
            )
        if student is None:
            if not full_name:
                return notify(
                    "Tài khoản mới cần họ tên hợp lệ.",
                    "error",
                    "students",
                    class_id=class_id,
                )
            student = create_user(username, full_name, DEFAULT_STUDENT_PASSWORD)
            db.session.flush()
        elif full_name:
            student.full_name = full_name

        membership = ClassStudent.query.filter_by(
            class_id=classroom.id, student_id=student.id
        ).first()
        if membership is None:
            db.session.add(ClassStudent(classroom=classroom, student=student))
        synced_count = add_student_to_open_session_rosters(classroom, student)
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            return notify("Không thể thêm sinh viên. Kiểm tra lại dữ liệu.", "error", "students", class_id=class_id)
        message = "Đã thêm sinh viên vào lớp." if membership is None else "Sinh viên đã thuộc lớp này."
        if created_new_student:
            message += f" Tài khoản mới dùng mật khẩu mặc định {DEFAULT_STUDENT_PASSWORD}."
        if synced_count:
            message += f" Đã thêm vào {synced_count} phiên điểm danh đang mở."
        return notify(message, endpoint="students", class_id=class_id)

    memberships = sorted(classroom.members, key=lambda item: item.student.student_code or "")
    return render_template("student.html", classroom=classroom, memberships=memberships)


@app.post("/classes/<int:class_id>/students/<int:membership_id>/name")
@login_required
def update_student_name(class_id: int, membership_id: int):
    """Giảng viên cập nhật tên hiển thị của sinh viên thuộc lớp mình."""
    classroom = owned_class(class_id)
    membership = ClassStudent.query.filter_by(id=membership_id, class_id=classroom.id).first_or_404()
    full_name = request.form.get("full_name", "").strip()
    if not full_name or len(full_name) > 100:
        return notify(
            "Họ tên phải có từ 1 đến 100 ký tự.",
            "error",
            "students",
            class_id=class_id,
        )
    membership.student.full_name = full_name
    for attendance_session in classroom.sessions:
        if not attendance_session.is_valid():
            continue
        roster_item = SessionStudent.query.filter_by(
            session_id=attendance_session.id, student_id=membership.student_id
        ).first()
        if roster_item is not None:
            roster_item.full_name = full_name
    db.session.commit()
    return notify("Đã cập nhật họ tên sinh viên.", endpoint="students", class_id=class_id)


@app.post("/classes/<int:class_id>/students/<int:membership_id>/password")
@login_required
def reset_student_password(class_id: int, membership_id: int):
    """Giảng viên đặt lại mật khẩu của sinh viên thuộc lớp mình."""
    classroom = owned_class(class_id)
    membership = ClassStudent.query.filter_by(id=membership_id, class_id=classroom.id).first_or_404()
    password = request.form.get("password", "")
    if not PASSWORD_MIN_LENGTH <= len(password) <= PASSWORD_MAX_LENGTH:
        return notify(
            f"Mật khẩu mới phải từ {PASSWORD_MIN_LENGTH} đến {PASSWORD_MAX_LENGTH} ký tự.",
            "error",
            "students",
            class_id=class_id,
        )
    membership.student.set_password(password)
    db.session.commit()
    return notify(
        f"Đã đặt lại mật khẩu cho {membership.student.student_code}. Hãy gửi mật khẩu mới cho sinh viên qua kênh riêng.",
        endpoint="students",
        class_id=class_id,
    )


@app.post("/classes/<int:class_id>/students/<int:membership_id>/remove")
@login_required
def remove_student(class_id: int, membership_id: int):
    classroom = owned_class(class_id)
    if classroom.sessions:
        return notify("Không thể gỡ sinh viên sau khi lớp đã có phiên; điều này bảo toàn lịch sử.", "error", "students", class_id=class_id)
    membership = ClassStudent.query.filter_by(id=membership_id, class_id=classroom.id).first_or_404()
    db.session.delete(membership)
    db.session.commit()
    return notify("Đã gỡ sinh viên khỏi lớp.", endpoint="students", class_id=class_id)


@app.route("/classes/<int:class_id>/sessions", methods=["GET", "POST"])
@login_required
def sessions(class_id: int):
    classroom = owned_class(class_id)
    if request.method == "POST":
        minutes = request.form.get("minutes", type=int)
        qr_mode = request.form.get("qr_mode", "share")
        roster_source = request.form.get("roster_source", "")
        if minutes is None or not 1 <= minutes <= 180:
            return notify("Thời hạn phải từ 1 đến 180 phút.", "error", "sessions", class_id=class_id)
        if qr_mode not in {"share", "dynamic"}:
            return notify("Chế độ QR không hợp lệ.", "error", "sessions", class_id=class_id)
        if roster_source == "class":
            roster_students = [membership.student for membership in classroom.members]
            if not roster_students:
                return notify(
                    "Danh sách lớp đang trống. Hãy thêm sinh viên hoặc tải danh sách lên.",
                    "error",
                    "sessions",
                    class_id=class_id,
                )
        elif roster_source == "upload":
            try:
                roster_students = build_uploaded_roster(classroom, request.files.get("roster_file"))
            except ValueError as error:
                db.session.rollback()
                return notify(str(error), "error", "sessions", class_id=class_id)
        else:
            return notify(
                "Hãy chọn danh sách lớp có sẵn hoặc tải danh sách điểm danh lên.",
                "error",
                "sessions",
                class_id=class_id,
            )
        attendance_session = AttendanceSession(
            classroom=classroom,
            expires_at=utc_now() + timedelta(minutes=minutes),
        )
        db.session.add(attendance_session)
        db.session.flush()
        policy = SessionQrPolicy(session_id=attendance_session.id, qr_mode=qr_mode)
        if qr_mode == "dynamic":
            policy.qr_nonce = secrets.token_urlsafe(18)
            policy.nonce_expires_at = utc_now() + timedelta(seconds=QR_DYNAMIC_TTL_SECONDS)
        db.session.add(policy)
        for student in roster_students:
            db.session.add(
                SessionStudent(
                    session_id=attendance_session.id,
                    student_id=student.id,
                    student_code=student.student_code,
                    full_name=student.full_name,
                )
            )
        db.session.commit()
        return redirect(url_for("session_detail", session_id=attendance_session.id))

    session_list = sorted(classroom.sessions, key=lambda item: item.created_at, reverse=True)
    return render_template("sessions.html", classroom=classroom, sessions=session_list)


def owned_session(session_id: str) -> AttendanceSession:
    require_teacher()
    attendance_session = db.get_or_404(AttendanceSession, session_id)
    if attendance_session.classroom.teacher_id != current_user.id:
        abort(403)
    return attendance_session


def attendance_rows(attendance_session: AttendanceSession):
    checked_in = {record.student_id: record for record in attendance_session.records}
    roster_student_ids = {item.student_id for item in attendance_session.roster}
    approved_outside_student_ids = {
        scan.student_id for scan in attendance_session.outside_roster_scans
    }
    rows = []
    for roster_item in sorted(attendance_session.roster, key=lambda item: item.student_code):
        record = checked_in.get(roster_item.student_id)
        rows.append(
            {
                "code": roster_item.student_code,
                "name": roster_item.full_name,
                "record": record,
                "status": "Có mặt" if record else ("Chưa điểm danh" if attendance_session.is_valid() else "Vắng"),
            }
        )
    # Khi giảng viên đồng ý một lượt quét ngoài danh sách, bản ghi đó cũng
    # phải có mặt trong kết quả và tệp xuất, dù sinh viên không nằm trong
    # ảnh chụp danh sách ban đầu của phiên.
    for record in sorted(
        (item for item in attendance_session.records if item.student_id not in roster_student_ids),
        key=lambda item: item.student.student_code or item.student.username,
    ):
        rows.append(
            {
                "code": record.student.student_code or record.student.username,
                "name": record.student.full_name,
                "record": record,
                "status": (
                    "Có mặt (GV xác nhận)"
                    if record.student_id in approved_outside_student_ids
                    else "Có mặt"
                ),
            }
        )
    return rows


def attendance_history_entries(student_id: int):
    """Gộp lịch sử điểm danh chính thức và lượt quét đang chờ duyệt."""
    records = (
        AttendanceRecord.query.filter_by(student_id=student_id)
        .order_by(AttendanceRecord.check_in_time.desc())
        .all()
    )
    outside_scans = (
        OutsideRosterScan.query.filter_by(student_id=student_id)
        .order_by(OutsideRosterScan.scanned_at.desc())
        .all()
    )
    records_by_session = {record.session_id: record for record in records}
    outside_scans_by_session = {scan.session_id: scan for scan in outside_scans}
    entries = []

    for scan in outside_scans:
        record = records_by_session.get(scan.session_id)
        entries.append(
            {
                "attendance_session": scan.attendance_session,
                "time": scan.scanned_at,
                "status": "Có mặt (GV xác nhận)" if record else "Chờ giảng viên xác nhận",
                "is_pending": record is None,
                "is_teacher_approved": record is not None,
            }
        )

    for record in records:
        if record.session_id in outside_scans_by_session:
            continue
        entries.append(
            {
                "attendance_session": record.attendance_session,
                "time": record.check_in_time,
                "status": "Có mặt",
                "is_pending": False,
                "is_teacher_approved": False,
            }
        )

    return sorted(entries, key=lambda item: item["time"], reverse=True)


@app.get("/sessions/<session_id>")
@login_required
def session_detail(session_id: str):
    attendance_session = owned_session(session_id)
    qr_data = refresh_qr_data(attendance_session) if attendance_session.is_valid() else None
    qr_image = generate_qr_image(qr_data) if qr_data else None
    outside_roster_scans = sorted(
        attendance_session.outside_roster_scans,
        key=lambda scan: scan.scanned_at,
        reverse=True,
    )
    approved_student_ids = {
        record.student_id for record in attendance_session.records
    }
    return render_template(
        "qr.html",
        attendance_session=attendance_session,
        qr_image=qr_image,
        qr_is_dynamic=bool(
            attendance_session.qr_policy and attendance_session.qr_policy.qr_mode == "dynamic"
        ),
        rows=attendance_rows(attendance_session),
        outside_roster_scans=outside_roster_scans,
        approved_student_ids=approved_student_ids,
    )


@app.post("/sessions/<session_id>/outside-roster-scans/<int:scan_id>/approve")
@login_required
def approve_outside_roster_scan(session_id: str, scan_id: int):
    """Giảng viên xác nhận có mặt cho sinh viên quét ngoài danh sách."""
    attendance_session = owned_session(session_id)
    scan = OutsideRosterScan.query.filter_by(
        id=scan_id, session_id=attendance_session.id
    ).first_or_404()
    existing_record = AttendanceRecord.query.filter_by(
        session_id=attendance_session.id, student_id=scan.student_id
    ).first()
    if existing_record:
        return notify(
            "Sinh viên này đã được xác nhận điểm danh.",
            "info",
            "session_detail",
            session_id=attendance_session.id,
        )

    db.session.add(
        AttendanceRecord(
            session_id=attendance_session.id,
            student_id=scan.student_id,
        )
    )
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return notify(
            "Sinh viên này đã được xác nhận điểm danh.",
            "info",
            "session_detail",
            session_id=attendance_session.id,
        )
    return notify(
        f"Đã xác nhận điểm danh cho {scan.student.full_name}.",
        endpoint="session_detail",
        session_id=attendance_session.id,
    )


@app.get("/sessions/<session_id>/qr-image")
@login_required
def refresh_session_qr_image(session_id: str):
    """Cấp ảnh QR mới cho màn hình giảng viên khi chọn QR động."""
    attendance_session = owned_session(session_id)
    if not attendance_session.is_valid():
        return jsonify({"error": "Phiên đã kết thúc."}), 410
    qr_data = refresh_qr_data(attendance_session)
    if qr_data is None:
        return jsonify({"error": "QR không còn hợp lệ."}), 410
    policy = attendance_session.qr_policy
    valid_until = (
        policy.nonce_expires_at.isoformat() + "Z"
        if policy and policy.qr_mode == "dynamic"
        else attendance_session.expires_at.isoformat() + "Z"
    )
    return jsonify({"image": generate_qr_image(qr_data), "valid_until": valid_until})


@app.get("/sessions/<session_id>/qr-download")
@login_required
def download_session_qr_image(session_id: str):
    """Tải ảnh PNG của QR hiện đang hợp lệ cho giảng viên sở hữu phiên."""
    attendance_session = owned_session(session_id)
    if not attendance_session.is_valid():
        return notify("Phiên đã kết thúc nên không thể tải QR.", "error", "session_detail", session_id=session_id)
    qr_data = refresh_qr_data(attendance_session)
    if qr_data is None:
        return notify("QR không còn hợp lệ.", "error", "session_detail", session_id=session_id)
    image_bytes = base64.b64decode(generate_qr_image(qr_data))
    return send_file(
        io.BytesIO(image_bytes),
        as_attachment=True,
        download_name=f"qr-diem-danh-{attendance_session.classroom.class_code}-{attendance_session.id[:8]}.png",
        mimetype="image/png",
    )


@app.post("/sessions/<session_id>/close")
@login_required
def close_session(session_id: str):
    attendance_session = owned_session(session_id)
    if attendance_session.status == "closed":
        return notify("Phiên đã được đóng trước đó.", "info", "session_detail", session_id=session_id)
    attendance_session.status = "closed"
    db.session.commit()
    return notify("Đã đóng phiên điểm danh.", endpoint="session_detail", session_id=session_id)


@app.get("/sessions/<session_id>/results")
@login_required
def results(session_id: str):
    attendance_session = owned_session(session_id)
    return render_template("results.html", attendance_session=attendance_session, rows=attendance_rows(attendance_session))


@app.get("/sessions/<session_id>/export")
@login_required
def export_results(session_id: str):
    attendance_session = owned_session(session_id)
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "Điểm danh"
    worksheet.append(["Lớp", attendance_session.classroom.class_code, "Phiên", attendance_session.id])
    worksheet.append(["Mã sinh viên", "Họ và tên", "Trạng thái", "Thời gian điểm danh (UTC+7)"])
    for row in attendance_rows(attendance_session):
        worksheet.append(
            [
                row["code"],
                row["name"],
                row["status"],
                format_vietnam_time(row["record"].check_in_time) if row["record"] else "",
            ]
        )
    for column, width in {"A": 20, "B": 30, "C": 18, "D": 28}.items():
        worksheet.column_dimensions[column].width = width
    output = io.BytesIO()
    workbook.save(output)
    output.seek(0)
    return send_file(
        output,
        as_attachment=True,
        download_name=f"diem-danh-{attendance_session.classroom.class_code}-{attendance_session.id[:8]}.xlsx",
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@app.get("/scan")
@login_required
def scan():
    if current_user.role != "student":
        abort(403)
    return render_template("scan.html")


@app.post("/attendance/check")
@login_required
def check_attendance():
    if current_user.role != "student":
        abort(403)

    raw_payload = request.form.get("qr", "")
    if not raw_payload or len(raw_payload) > 8192:
        return notify("Dữ liệu QR không hợp lệ.", "error", "scan")
    try:
        qr_data = json.loads(raw_payload)
    except (TypeError, ValueError, RecursionError):
        return notify("QR không phải dữ liệu JSON hợp lệ.", "error", "scan")
    if not verify_qr_data(qr_data):
        return notify("QR sai định dạng hoặc HMAC không hợp lệ.", "error", "scan")

    try:
        # SQLite chỉ có một writer; các ràng buộc unique trong bản ghi điểm
        # danh và cảnh báo ngoài danh sách giúp chặn dữ liệu trùng.
        db.session.rollback()
        if db.engine.dialect.name == "sqlite":
            db.session.execute(text("BEGIN IMMEDIATE"))
        attendance_session = db.session.get(AttendanceSession, qr_data["data"]["session_id"])
        expected_qr_data = current_qr_data(attendance_session) if attendance_session else None
        if expected_qr_data is None and attendance_session and attendance_session.qr_policy and attendance_session.qr_policy.qr_mode == "dynamic":
            db.session.rollback()
            return notify("QR động đã được làm mới. Hãy quét lại mã đang hiển thị.", "error", "scan")
        if attendance_session is None or qr_data != expected_qr_data:
            db.session.rollback()
            return notify("Thông tin QR không khớp với phiên trên máy chủ.", "error", "scan")
        if attendance_session.status != "open":
            db.session.rollback()
            return notify("Phiên điểm danh đã đóng.", "error", "scan")
        if not attendance_session.is_valid():
            db.session.rollback()
            return notify("QR đã hết hạn.", "error", "scan")
        roster_item = SessionStudent.query.filter_by(
            session_id=attendance_session.id, student_id=current_user.id
        ).first()
        if roster_item is None:
            approved_record = AttendanceRecord.query.filter_by(
                session_id=attendance_session.id, student_id=current_user.id
            ).first()
            if approved_record:
                db.session.rollback()
                return redirect(url_for("attendance_success", record_id=approved_record.id))
            # Mỗi sinh viên chỉ tạo một cảnh báo trong một phiên để không làm
            # giảng viên nhận nhiều thông báo khi người dùng quét lại QR.
            existing_alert = OutsideRosterScan.query.filter_by(
                session_id=attendance_session.id, student_id=current_user.id
            ).first()
            if existing_alert is None:
                existing_alert = OutsideRosterScan(
                    session_id=attendance_session.id,
                    student_id=current_user.id,
                )
                db.session.add(existing_alert)
                db.session.commit()
            else:
                alert_id = existing_alert.id
                db.session.rollback()
                return redirect(url_for("attendance_pending", scan_id=alert_id))
            return redirect(url_for("attendance_pending", scan_id=existing_alert.id))
        if AttendanceRecord.query.filter_by(
            session_id=attendance_session.id, student_id=current_user.id
        ).first():
            db.session.rollback()
            return notify("Bạn đã điểm danh trong phiên này.", "info", "scan")

        record = AttendanceRecord(session_id=attendance_session.id, student_id=current_user.id)
        db.session.add(record)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        pending_scan = OutsideRosterScan.query.filter_by(
            session_id=qr_data["data"]["session_id"], student_id=current_user.id
        ).first()
        if pending_scan:
            return redirect(url_for("attendance_pending", scan_id=pending_scan.id))
        return notify("Bạn đã điểm danh trong phiên này.", "info", "scan")
    except Exception:
        db.session.rollback()
        raise
    return redirect(url_for("attendance_success", record_id=record.id))


@app.get("/attendance/success/<int:record_id>")
@login_required
def attendance_success(record_id: int):
    """Màn hình xác nhận dành riêng cho sinh viên vừa điểm danh."""
    if current_user.role != "student":
        abort(403)
    record = AttendanceRecord.query.filter_by(id=record_id, student_id=current_user.id).first_or_404()
    return render_template("attendance_success.html", record=record)


@app.get("/attendance/pending/<int:scan_id>")
@login_required
def attendance_pending(scan_id: int):
    """Thông báo lớn cho sinh viên đang chờ giảng viên duyệt lượt quét."""
    if current_user.role != "student":
        abort(403)
    scan = OutsideRosterScan.query.filter_by(
        id=scan_id, student_id=current_user.id
    ).first_or_404()
    record = AttendanceRecord.query.filter_by(
        session_id=scan.session_id, student_id=current_user.id
    ).first()
    return render_template("attendance_pending.html", scan=scan, record=record)


@app.get("/attendance/pending/<int:scan_id>/status")
@login_required
def attendance_pending_status(scan_id: int):
    """Trả trạng thái để thông báo chờ tự cập nhật sau khi giảng viên duyệt."""
    if current_user.role != "student":
        abort(403)
    scan = OutsideRosterScan.query.filter_by(
        id=scan_id, student_id=current_user.id
    ).first_or_404()
    record = AttendanceRecord.query.filter_by(
        session_id=scan.session_id, student_id=current_user.id
    ).first()
    if record:
        return jsonify(
            {
                "status": "approved",
                "success_url": url_for("attendance_success", record_id=record.id),
            }
        )
    return jsonify({"status": "pending"})


@app.get("/history")
@login_required
def history():
    if current_user.role != "student":
        abort(403)
    entries = attendance_history_entries(current_user.id)
    return render_template(
        "history.html",
        entries=entries,
        has_teacher_approved=any(item["is_teacher_approved"] for item in entries),
    )


if __name__ == "__main__":
    with app.app_context():
        demo_credentials = initialize_demo_data()
    if demo_credentials:
        print("Tài khoản demo và mật khẩu riêng (chỉ hiển thị lần đầu):")
        for username, password in demo_credentials.items():
            print(f"- {username}: {password}")
    app.run(host="127.0.0.1", port=int(os.getenv("PORT", "5050")), debug=False)
