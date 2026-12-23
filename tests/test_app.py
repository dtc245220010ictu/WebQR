"""Kiểm thử luồng nghiệp vụ và các tình huống QR an toàn."""

import io
import json
import os
import unittest
from datetime import timedelta

from openpyxl import Workbook, load_workbook

# Phải đặt trước khi app được import: Flask-SQLAlchemy khởi tạo engine ngay
# khi extension được gắn vào ứng dụng.
os.environ["DATABASE_URL"] = "sqlite://"

from app import app, current_qr_data
from config import build_mysql_url, normalize_database_url
from hmac_service import create_qr_data
from models import AttendanceRecord, AttendanceSession, ClassStudent, Classroom, OutsideRosterScan, SessionQrPolicy, SessionStudent, User, db, utc_now


class AttendanceAppTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        app.config.update(
            TESTING=True,
            WTF_CSRF_ENABLED=False,
            SECRET_KEY="test-session-secret",
        )

    def setUp(self):
        self.context = app.app_context()
        self.context.push()
        db.drop_all()
        db.create_all()

        self.teacher = User(username="gvtest", full_name="Giảng viên", role="teacher")
        self.teacher.set_password("teacher-password")
        self.student = User(username="svtest", full_name="Sinh viên", student_code="svtest", role="student")
        self.student.set_password("student-password")
        self.other_student = User(username="svother", full_name="Sinh viên khác", student_code="svother", role="student")
        self.other_student.set_password("other-password")
        db.session.add_all([self.teacher, self.student, self.other_student])
        db.session.flush()

        self.classroom = Classroom(class_code="TEST01", class_name="Lớp kiểm thử", teacher_id=self.teacher.id)
        db.session.add(self.classroom)
        db.session.flush()
        db.session.add(ClassStudent(class_id=self.classroom.id, student_id=self.student.id))
        self.attendance_session = AttendanceSession(
            class_id=self.classroom.id,
            expires_at=utc_now() + timedelta(minutes=5),
        )
        db.session.add(self.attendance_session)
        db.session.flush()
        db.session.add(
            SessionStudent(
                session_id=self.attendance_session.id,
                student_id=self.student.id,
                student_code=self.student.student_code,
                full_name=self.student.full_name,
            )
        )
        db.session.commit()
        self.session_id = self.attendance_session.id
        self.student_id = self.student.id
        self.client = app.test_client()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.context.pop()

    def login(self, username, password):
        return self.client.post("/login", data={"username": username, "password": password}, follow_redirects=True)

    def qr_payload(self):
        session_item = db.session.get(AttendanceSession, self.session_id)
        return json.dumps(create_qr_data(session_item))

    def test_valid_qr_then_duplicate_is_rejected(self):
        self.login("svtest", "student-password")
        response = self.client.post("/attendance/check", data={"qr": self.qr_payload()}, follow_redirects=True)
        self.assertIn("Điểm danh thành công", response.get_data(as_text=True))
        self.assertIn("Sinh viên", response.get_data(as_text=True))
        self.assertIn("TEST01 · Lớp kiểm thử", response.get_data(as_text=True))
        self.assertEqual(AttendanceRecord.query.count(), 1)

        response = self.client.post("/attendance/check", data={"qr": self.qr_payload()}, follow_redirects=True)
        self.assertIn("Bạn đã điểm danh", response.get_data(as_text=True))
        self.assertEqual(AttendanceRecord.query.count(), 1)

    def test_modified_qr_is_rejected_by_hmac(self):
        self.login("svtest", "student-password")
        payload = json.loads(self.qr_payload())
        payload["data"]["class_id"] = 999
        response = self.client.post("/attendance/check", data={"qr": json.dumps(payload)}, follow_redirects=True)
        self.assertIn("HMAC không hợp lệ", response.get_data(as_text=True))
        self.assertEqual(AttendanceRecord.query.count(), 0)

    def test_expired_qr_is_rejected(self):
        session_item = db.session.get(AttendanceSession, self.session_id)
        session_item.expires_at = utc_now() - timedelta(seconds=1)
        db.session.commit()
        self.login("svtest", "student-password")
        response = self.client.post("/attendance/check", data={"qr": self.qr_payload()}, follow_redirects=True)
        self.assertIn("QR đã hết hạn", response.get_data(as_text=True))
        self.assertEqual(AttendanceRecord.query.count(), 0)

    def test_closed_session_is_rejected_and_outside_student_creates_alert(self):
        session_item = db.session.get(AttendanceSession, self.session_id)
        session_item.status = "closed"
        db.session.commit()
        self.login("svtest", "student-password")
        response = self.client.post("/attendance/check", data={"qr": self.qr_payload()}, follow_redirects=True)
        self.assertIn("Phiên điểm danh đã đóng", response.get_data(as_text=True))

        self.client.post("/logout")
        session_item.status = "open"
        db.session.commit()
        self.login("svother", "other-password")
        response = self.client.post("/attendance/check", data={"qr": self.qr_payload()}, follow_redirects=True)
        self.assertIn("Đang chờ giảng viên xác nhận", response.get_data(as_text=True))
        self.assertIn("Đóng thông báo", response.get_data(as_text=True))
        self.assertEqual(AttendanceRecord.query.count(), 0)
        self.assertEqual(OutsideRosterScan.query.count(), 1)
        alert = OutsideRosterScan.query.one()
        status = self.client.get(f"/attendance/pending/{alert.id}/status")
        self.assertEqual(status.get_json()["status"], "pending")
        history = self.client.get("/history")
        self.assertIn("Chờ giảng viên xác nhận", history.get_data(as_text=True))

        # Quét lại không tạo thêm thông báo trùng cho cùng một phiên.
        response = self.client.post("/attendance/check", data={"qr": self.qr_payload()}, follow_redirects=True)
        self.assertIn("Đang chờ giảng viên xác nhận", response.get_data(as_text=True))
        self.assertEqual(OutsideRosterScan.query.count(), 1)

        self.client.post("/logout")
        self.login("gvtest", "teacher-password")
        response = self.client.get(f"/sessions/{self.session_id}")
        page = response.get_data(as_text=True)
        self.assertIn("Lượt quét ngoài danh sách (1)", page)
        self.assertIn("svother", page)

        response = self.client.post(
            f"/sessions/{self.session_id}/outside-roster-scans/{alert.id}/approve",
            follow_redirects=True,
        )
        self.assertIn("Đã xác nhận điểm danh", response.get_data(as_text=True))
        self.assertEqual(AttendanceRecord.query.count(), 1)
        self.assertEqual(
            AttendanceRecord.query.one().student_id,
            self.other_student.id,
        )
        self.assertIn("ĐÃ XÁC NHẬN", response.get_data(as_text=True))
        results = self.client.get(f"/sessions/{self.session_id}/results")
        self.assertIn("Có mặt (GV xác nhận)", results.get_data(as_text=True))

        # Sau khi giảng viên đồng ý, sinh viên quét lại sẽ nhận màn hình thành công.
        self.client.post("/logout")
        self.login("svother", "other-password")
        status = self.client.get(f"/attendance/pending/{alert.id}/status")
        self.assertEqual(status.get_json()["status"], "approved")
        history = self.client.get("/history")
        self.assertIn("Giảng viên đã xác nhận điểm danh cho bạn", history.get_data(as_text=True))
        self.assertIn("Có mặt (GV xác nhận)", history.get_data(as_text=True))
        response = self.client.post("/attendance/check", data={"qr": self.qr_payload()}, follow_redirects=True)
        self.assertIn("Điểm danh thành công", response.get_data(as_text=True))

    def test_student_added_to_class_is_synced_to_open_session_and_can_be_renamed(self):
        self.login("gvtest", "teacher-password")
        response = self.client.post(
            f"/classes/{self.classroom.id}/students",
            data={"username": "svother", "full_name": "Sinh viên đã đổi tên"},
            follow_redirects=True,
        )
        self.assertIn("Đã thêm vào 1 phiên điểm danh đang mở", response.get_data(as_text=True))
        membership = ClassStudent.query.filter_by(
            class_id=self.classroom.id, student_id=self.other_student.id
        ).one()
        self.assertEqual(membership.student.full_name, "Sinh viên đã đổi tên")
        roster_item = SessionStudent.query.filter_by(
            session_id=self.session_id, student_id=self.other_student.id
        ).one()
        self.assertEqual(roster_item.full_name, "Sinh viên đã đổi tên")

        response = self.client.post(
            f"/classes/{self.classroom.id}/students/{membership.id}/name",
            data={"full_name": "Sinh viên tên mới"},
            follow_redirects=True,
        )
        self.assertIn("Đã cập nhật họ tên sinh viên", response.get_data(as_text=True))
        self.assertEqual(membership.student.full_name, "Sinh viên tên mới")
        self.assertEqual(roster_item.full_name, "Sinh viên tên mới")

        self.client.post("/logout")
        self.login("svother", "other-password")
        response = self.client.post("/attendance/check", data={"qr": self.qr_payload()}, follow_redirects=True)
        self.assertIn("Điểm danh thành công", response.get_data(as_text=True))

    def test_teacher_can_export_results(self):
        db.session.add(AttendanceRecord(session_id=self.session_id, student_id=self.student_id))
        db.session.commit()
        self.login("gvtest", "teacher-password")
        response = self.client.get(f"/sessions/{self.session_id}/export")
        self.assertEqual(response.status_code, 200)
        workbook = load_workbook(io.BytesIO(response.data))
        sheet = workbook.active
        self.assertEqual(sheet["A3"].value, "svtest")
        self.assertEqual(sheet["C3"].value, "Có mặt")

    def test_teacher_can_download_current_qr_image(self):
        self.login("gvtest", "teacher-password")
        response = self.client.get(f"/sessions/{self.session_id}/qr-download")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "image/png")
        self.assertIn("attachment", response.headers["Content-Disposition"])
        self.assertTrue(response.data.startswith(b"\x89PNG\r\n\x1a\n"))

    def test_teacher_can_set_a_student_specific_password(self):
        membership = ClassStudent.query.filter_by(class_id=self.classroom.id, student_id=self.student_id).one()
        self.login("gvtest", "teacher-password")
        response = self.client.post(
            f"/classes/{self.classroom.id}/students/{membership.id}/password",
            data={"password": "new-student-password"},
            follow_redirects=True,
        )
        self.assertIn("Đã đặt lại mật khẩu", response.get_data(as_text=True))
        self.assertTrue(db.session.get(User, self.student_id).check_password("new-student-password"))
        self.assertFalse(db.session.get(User, self.student_id).check_password("student-password"))

    def test_user_can_change_their_own_password(self):
        self.login("svtest", "student-password")
        response = self.client.post(
            "/account/password",
            data={
                "current_password": "student-password",
                "new_password": "student-new-password",
                "confirmation": "student-new-password",
            },
            follow_redirects=True,
        )
        self.assertIn("Đã đổi mật khẩu", response.get_data(as_text=True))
        self.assertTrue(db.session.get(User, self.student_id).check_password("student-new-password"))

        self.client.post("/logout")
        self.login("gvtest", "teacher-password")
        response = self.client.post(
            "/account/password",
            data={
                "current_password": "teacher-password",
                "new_password": "teacher-new-password",
                "confirmation": "teacher-new-password",
            },
            follow_redirects=True,
        )
        self.assertIn("Đã đổi mật khẩu", response.get_data(as_text=True))
        self.assertTrue(db.session.get(User, self.teacher.id).check_password("teacher-new-password"))

    def test_new_student_uses_the_default_password(self):
        self.login("gvtest", "teacher-password")
        response = self.client.post(
            f"/classes/{self.classroom.id}/students",
            data={"username": "svnew", "full_name": "Sinh viên mới"},
            follow_redirects=True,
        )
        self.assertIn("mật khẩu mặc định sv123456", response.get_data(as_text=True))
        student = User.query.filter_by(username="svnew").one()
        self.assertTrue(student.check_password("sv123456"))

    def test_student_cannot_reset_a_classmate_password(self):
        membership = ClassStudent.query.filter_by(class_id=self.classroom.id, student_id=self.student_id).one()
        self.login("svtest", "student-password")
        response = self.client.post(
            f"/classes/{self.classroom.id}/students/{membership.id}/password",
            data={"password": "not-authorized-password"},
        )
        self.assertEqual(response.status_code, 403)
        self.assertTrue(db.session.get(User, self.student_id).check_password("student-password"))

    def test_main_pages_render_for_each_role(self):
        self.login("gvtest", "teacher-password")
        teacher_pages = [
            "/dashboard",
            "/classes",
            f"/classes/{self.classroom.id}",
            f"/classes/{self.classroom.id}/students",
            f"/classes/{self.classroom.id}/sessions",
            f"/sessions/{self.session_id}",
            f"/sessions/{self.session_id}/results",
        ]
        for path in teacher_pages:
            self.assertEqual(self.client.get(path).status_code, 200, path)

        self.client.post("/logout")
        self.login("svtest", "student-password")
        for path in ("/dashboard", "/scan", "/history"):
            self.assertEqual(self.client.get(path).status_code, 200, path)
        scan_page = self.client.get("/scan").get_data(as_text=True)
        self.assertIn('id="start-camera"', scan_page)
        self.assertIn('id="stop-camera"', scan_page)
        self.assertIn('id="qr-file"', scan_page)
        self.assertNotIn('id="choose-qr-image"', scan_page)

    def test_starting_session_snapshots_current_roster(self):
        self.login("gvtest", "teacher-password")
        response = self.client.post(
            f"/classes/{self.classroom.id}/sessions",
            data={"minutes": "10", "roster_source": "class"},
        )
        self.assertEqual(response.status_code, 302)
        created = (
            AttendanceSession.query.filter(AttendanceSession.id != self.session_id)
            .order_by(AttendanceSession.created_at.desc())
            .first()
        )
        self.assertIsNotNone(created)
        roster = SessionStudent.query.filter_by(session_id=created.id).all()
        self.assertEqual([(item.student_code, item.full_name) for item in roster], [("svtest", "Sinh viên")])

    def test_uploaded_roster_creates_default_account_and_limits_check_in(self):
        workbook = Workbook()
        sheet = workbook.active
        sheet.append(["Mã sinh viên", "Họ và tên"])
        sheet.append(["svtest", "Sinh viên"])
        sheet.append(["svupload", "Sinh viên từ tệp"])
        uploaded_file = io.BytesIO()
        workbook.save(uploaded_file)
        uploaded_file.seek(0)

        self.login("gvtest", "teacher-password")
        response = self.client.post(
            f"/classes/{self.classroom.id}/sessions",
            data={
                "minutes": "10",
                "qr_mode": "share",
                "roster_source": "upload",
                "roster_file": (uploaded_file, "danh-sach.xlsx"),
            },
        )
        self.assertEqual(response.status_code, 302)
        created = (
            AttendanceSession.query.filter(AttendanceSession.id != self.session_id)
            .order_by(AttendanceSession.created_at.desc())
            .first()
        )
        self.assertEqual(
            [(item.student_code, item.full_name) for item in created.roster],
            [("svtest", "Sinh viên"), ("svupload", "Sinh viên từ tệp")],
        )
        uploaded_student = User.query.filter_by(username="svupload").one()
        self.assertTrue(uploaded_student.check_password("sv123456"))

        self.client.post("/logout")
        self.login("svupload", "sv123456")
        response = self.client.post(
            "/attendance/check",
            data={"qr": json.dumps(create_qr_data(created))},
            follow_redirects=True,
        )
        self.assertIn("Điểm danh thành công", response.get_data(as_text=True))

    def test_dynamic_qr_expires_independently_of_session(self):
        self.login("gvtest", "teacher-password")
        self.client.post(
            f"/classes/{self.classroom.id}/sessions",
            data={"minutes": "10", "qr_mode": "dynamic", "roster_source": "class"},
        )
        created = (
            AttendanceSession.query.filter(AttendanceSession.id != self.session_id)
            .order_by(AttendanceSession.created_at.desc())
            .first()
        )
        policy = SessionQrPolicy.query.filter_by(session_id=created.id).one()
        self.assertEqual(policy.qr_mode, "dynamic")
        self.assertIsNotNone(policy.qr_nonce)
        self.assertEqual(self.client.get(f"/sessions/{created.id}/qr-image").status_code, 200)

        dynamic_payload = json.dumps(current_qr_data(created))
        self.client.post("/logout")
        self.login("svtest", "student-password")
        response = self.client.post("/attendance/check", data={"qr": dynamic_payload}, follow_redirects=True)
        self.assertIn("Điểm danh thành công", response.get_data(as_text=True))

        policy.nonce_expires_at = utc_now() - timedelta(seconds=1)
        db.session.commit()
        response = self.client.post("/attendance/check", data={"qr": dynamic_payload}, follow_redirects=True)
        self.assertIn("QR động đã được làm mới", response.get_data(as_text=True))

    def test_neon_postgres_url_uses_psycopg_driver(self):
        self.assertEqual(
            normalize_database_url("postgresql://user:pass@host/database?sslmode=require"),
            "postgresql+psycopg://user:pass@host/database?sslmode=require",
        )

    def test_mysql_url_uses_pymysql_and_utf8mb4(self):
        self.assertEqual(
            build_mysql_url("127.0.0.1", "3306", "root", "p@ss word", "qr_attendance"),
            "mysql+pymysql://root:p%40ss+word@127.0.0.1:3306/qr_attendance?charset=utf8mb4",
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
