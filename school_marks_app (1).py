"""
MULLA ASGHAR JAFARI ENGLISH SCHOOL, META
Student Marks Entry App

Run:  python school_marks_app.py
Needs: Python 3.8+ (Tkinter and SQLite come with Python). Optional: "pip install pillow" for student photos.
Data is saved in a file called school_marks.db next to this program.
Back up that one file to back up everything.
"""

import csv
import datetime
import io
import json
import hashlib
import hmac
import os
import re
import smtplib
import sqlite3
import sys
import ssl
import textwrap
import tkinter as tk
import urllib.parse
import webbrowser
from email.message import EmailMessage
from email.utils import formataddr
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

try:                                   # Pillow = optional, only needed for student photos
    from PIL import Image, ImageOps
except Exception:                      # not installed: photo feature falls back to JPG-only
    Image = ImageOps = None

# ----------------------------------------------------------------------
# SETTINGS - change these to suit your school
# ----------------------------------------------------------------------
SCHOOL_NAME = "MULLA ASGHAR JAFARI ENGLISH SCHOOL, META"

CLASSES = ["Nursery"] + [f"Standard {n}" for n in range(1, 13)]   # Nursery, Std 1 to 12 (one division each)

# Starting list of subjects. You can add / rename / delete / reorder subjects inside the app
# (admin: tab "7. Subjects"), so you normally do NOT need to edit this list.
SUBJECTS_DEFAULT = [
    "English",
    "Gujarati",
    "Hindi",
    "Mathematics",
    "Science",
    "Social Science",
    "Computer",
    "Islamic Studies",
]
SUBJECTS = list(SUBJECTS_DEFAULT)      # live list, loaded from the database at start-up
SUBJECT_CLASSES = {}                   # {subject: [classes that take it]}; a subject not listed = ALL classes


def subjects_for(cls):
    """Subjects that this class actually studies (in the admin's order)."""
    return [s for s in SUBJECTS if s not in SUBJECT_CLASSES or cls in SUBJECT_CLASSES[s]]

# Starting list of exams. You can add / rename / delete / reorder exams inside the app
# (admin: tab "6. Exams"), so you normally do NOT need to edit this line.
EXAMS_DEFAULT = ["Unit Test 1", "Term 1", "Unit Test 2", "Annual"]
EXAMS = list(EXAMS_DEFAULT)        # live list, loaded from the database at start-up

MAX_MARKS = 100        # DEFAULT maximum marks per subject (can be changed in the Enter Marks tab)
PASS_PERCENT = 33      # CBSE pass mark in each subject (percent of that subject's maximum)

# CBSE 9-point grading scale: (minimum percent, grade, grade point)
GRADE_SCALE = [
    (91, "A1", 10),
    (81, "A2", 9),
    (71, "B1", 8),
    (61, "B2", 7),
    (51, "C1", 6),
    (41, "C2", 5),
    (33, "D", 4),
    (21, "E1", 0),     # E1 / E2 = needs improvement (fail)
    (0,  "E2", 0),
]

# ---- HPC (Holistic Progress Card) settings ----
HPC_TERMS = ["Term 1", "Term 2"]
HPC_LEVELS = ["Beginner", "Progressive", "Proficient"]   # as in CBSE Foundational Stage HPC guide
HPC_TEXT_LIMIT = 400        # max characters in each written remark (so it fits on the PDF)

# Domains for Nursery to Std 2 - taken from the CBSE Foundational Stage HPC guide
HPC_DOMAINS_FOUNDATIONAL = [
    "Physical Development",
    "Socio-Emotional and Ethical Development",
    "Cognitive Development",
    "Language and Literacy Development",
    "Aesthetic and Cultural Development",
    "Positive Learning Habits",
]
# Default areas for Std 3 and above - EDIT THIS LIST to match your school's HPC
HPC_DOMAINS_OTHER = [
    "Language and Communication",
    "Mathematical Thinking",
    "Science and Social Understanding",
    "Arts and Creativity",
    "Health and Physical Wellbeing",
    "Values and Responsible Behaviour",
    "Learning Habits and Teamwork",
]

# Keep the database next to the program (.exe) so data is never lost.
# (When built into an .exe, __file__ points to a temporary folder, so use the .exe's own folder.)
BASE_DIR = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
DB_FILE = BASE_DIR / "school_marks.db"
# ----------------------------------------------------------------------


class Database:
    def __init__(self, path):
        self.conn = sqlite3.connect(path)
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS students (
                id    INTEGER PRIMARY KEY AUTOINCREMENT,
                class TEXT NOT NULL,
                roll  INTEGER NOT NULL,
                name  TEXT NOT NULL,
                UNIQUE (class, roll)
            );
            CREATE TABLE IF NOT EXISTS marks (
                student_id INTEGER NOT NULL
                    REFERENCES students(id) ON DELETE CASCADE,
                exam    TEXT NOT NULL,
                subject TEXT NOT NULL,
                marks   TEXT NOT NULL,          -- a number, or 'AB' for absent
                PRIMARY KEY (student_id, exam, subject)
            );
            CREATE TABLE IF NOT EXISTS maxmarks (
                class     TEXT NOT NULL,
                exam      TEXT NOT NULL,
                subject   TEXT NOT NULL,
                max_marks REAL NOT NULL,
                PRIMARY KEY (class, exam, subject)
            );
            CREATE TABLE IF NOT EXISTS users (
                username  TEXT PRIMARY KEY,
                full_name TEXT NOT NULL DEFAULT '',
                role      TEXT NOT NULL,
                salt      TEXT NOT NULL,
                pw_hash   TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS assignments (
                username TEXT NOT NULL REFERENCES users(username) ON DELETE CASCADE,
                class    TEXT NOT NULL,
                subject  TEXT NOT NULL,
                PRIMARY KEY (username, class, subject)
            );
            CREATE TABLE IF NOT EXISTS settings (
                key   TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS hpc (
                student_id INTEGER NOT NULL
                    REFERENCES students(id) ON DELETE CASCADE,
                term  TEXT NOT NULL,
                field TEXT NOT NULL,
                value TEXT NOT NULL,
                PRIMARY KEY (student_id, term, field)
            );
            """
        )
        cols = [r[1] for r in self.conn.execute("PRAGMA table_info(students)")]
        if "phone" not in cols:   # older database: add parent mobile column
            self.conn.execute("ALTER TABLE students ADD COLUMN phone TEXT DEFAULT ''")
        if "email" not in cols:   # older database: add parent email column
            self.conn.execute("ALTER TABLE students ADD COLUMN email TEXT DEFAULT ''")
        if "photo" not in cols:   # older database: add student photo column (JPEG bytes)
            self.conn.execute("ALTER TABLE students ADD COLUMN photo BLOB")
        self.conn.commit()

    # ---- settings (e.g. the school's Gmail address) ----
    def get_setting(self, key, default=""):
        r = self.conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return r[0] if r else default

    def load_signatures(self):
        """{'principal': jpeg, 'principal_name': text, 'teacher:<class>': jpeg, 'teacher_name:<class>': text}"""
        import base64
        out = {}
        for k, v in self.conn.execute("SELECT key, value FROM settings WHERE key LIKE 'sig:%'"):
            name = k[4:]
            if "name" in name.split(":")[0]:
                out[name] = v
            else:
                try:
                    out[name] = base64.b64decode(v)
                except Exception:
                    pass
        return out

    def set_signature(self, name, value):
        """value = JPEG bytes, text (for names) or None/'' to remove."""
        import base64
        key = "sig:" + name
        if not value:
            with self.conn:
                self.conn.execute("DELETE FROM settings WHERE key=?", (key,))
            return
        self.set_setting(key, value if isinstance(value, str) else base64.b64encode(value).decode("ascii"))

    def set_setting(self, key, value):
        with self.conn:
            self.conn.execute(
                """INSERT INTO settings (key, value) VALUES (?,?)
                   ON CONFLICT(key) DO UPDATE SET value=excluded.value""",
                (key, value))

    # ---- student photos ----
    def get_photo(self, sid):
        r = self.conn.execute("SELECT photo FROM students WHERE id=?", (sid,)).fetchone()
        return bytes(r[0]) if r and r[0] else None

    def set_photo(self, sid, data):
        """data = JPEG bytes, or None to remove the photo."""
        self.conn.execute("UPDATE students SET photo=? WHERE id=?",
                          (sqlite3.Binary(data) if data else None, sid))
        self.conn.commit()

    def photos(self, cls):
        rows = self.conn.execute(
            "SELECT id, photo FROM students WHERE class=? AND photo IS NOT NULL", (cls,)).fetchall()
        return {sid: bytes(p) for sid, p in rows}

    def photo_ids(self, cls):
        rows = self.conn.execute(
            "SELECT id FROM students WHERE class=? AND photo IS NOT NULL", (cls,)).fetchall()
        return {r[0] for r in rows}

    # ---- students ----
    def emails(self, cls):
        rows = self.conn.execute(
            "SELECT id, COALESCE(email,'') FROM students WHERE class=?", (cls,)
        ).fetchall()
        return {sid: em for sid, em in rows}

    def set_email(self, sid, email):
        self.conn.execute("UPDATE students SET email=? WHERE id=?", (email, sid))
        self.conn.commit()

    def phones(self, cls):
        rows = self.conn.execute(
            "SELECT id, COALESCE(phone,'') FROM students WHERE class=?", (cls,)
        ).fetchall()
        return {sid: ph for sid, ph in rows}

    def students(self, cls):
        return self.conn.execute(
            "SELECT id, roll, name FROM students WHERE class=? ORDER BY roll",
            (cls,),
        ).fetchall()

    def next_roll(self, cls):
        r = self.conn.execute(
            "SELECT COALESCE(MAX(roll), 0) + 1 FROM students WHERE class=?",
            (cls,),
        ).fetchone()
        return r[0]

    def add_student(self, cls, roll, name, phone=""):
        self.conn.execute(
            "INSERT INTO students (class, roll, name, phone) VALUES (?,?,?,?)",
            (cls, roll, name, phone),
        )
        self.conn.commit()
        return self.conn.execute("SELECT last_insert_rowid()").fetchone()[0]

    def update_student(self, sid, roll, name, phone=""):
        self.conn.execute(
            "UPDATE students SET roll=?, name=?, phone=? WHERE id=?",
            (roll, name, phone, sid),
        )
        self.conn.commit()

    def delete_student(self, sid):
        self.conn.execute("DELETE FROM students WHERE id=?", (sid,))
        self.conn.commit()

    # ---- marks ----
    def get_marks(self, cls, exam):
        """Return {(student_id, subject): marks_text}"""
        rows = self.conn.execute(
            """SELECT m.student_id, m.subject, m.marks
               FROM marks m JOIN students s ON s.id = m.student_id
               WHERE s.class=? AND m.exam=?""",
            (cls, exam),
        ).fetchall()
        return {(sid, sub): val for sid, sub, val in rows}

    def save_marks(self, exam, entries):
        """entries: list of (student_id, subject, text). Blank text = delete."""
        with self.conn:
            for sid, sub, text in entries:
                if text == "":
                    self.conn.execute(
                        "DELETE FROM marks WHERE student_id=? AND exam=? AND subject=?",
                        (sid, exam, sub),
                    )
                else:
                    self.conn.execute(
                        """INSERT INTO marks (student_id, exam, subject, marks)
                           VALUES (?,?,?,?)
                           ON CONFLICT(student_id, exam, subject)
                           DO UPDATE SET marks=excluded.marks""",
                        (sid, exam, sub, text),
                    )

    # ---- exam names (editable by the admin) ----
    def get_exams(self):
        raw = self.get_setting("exams", "")
        names = [x.strip() for x in raw.split("\n") if x.strip()]
        return names or list(EXAMS_DEFAULT)

    def set_exams(self, names):
        self.set_setting("exams", "\n".join(names))

    def exam_mark_count(self, exam):
        return self.conn.execute("SELECT COUNT(*) FROM marks WHERE exam=?", (exam,)).fetchone()[0]

    def rename_exam(self, old, new):
        with self.conn:
            self.conn.execute("UPDATE marks SET exam=? WHERE exam=?", (new, old))
            self.conn.execute("UPDATE maxmarks SET exam=? WHERE exam=?", (new, old))

    def delete_exam_data(self, exam):
        with self.conn:
            self.conn.execute("DELETE FROM marks WHERE exam=?", (exam,))
            self.conn.execute("DELETE FROM maxmarks WHERE exam=?", (exam,))

    # ---- subject names (editable by the admin) ----
    def get_subjects(self):
        raw = self.get_setting("subjects", "")
        names = [x.strip() for x in raw.split("\n") if x.strip()]
        return names or list(SUBJECTS_DEFAULT)

    def set_subjects(self, names):
        self.set_setting("subjects", "\n".join(names))

    def get_subject_classes(self):
        try:
            d = json.loads(self.get_setting("subject_classes", "{}"))
            return {k: list(v) for k, v in d.items()}
        except (ValueError, AttributeError, TypeError):
            return {}

    def set_subject_classes(self, d):
        self.set_setting("subject_classes", json.dumps(d))

    def subject_mark_count(self, sub):
        return self.conn.execute("SELECT COUNT(*) FROM marks WHERE subject=?", (sub,)).fetchone()[0]

    def rename_subject(self, old, new):
        with self.conn:
            self.conn.execute("UPDATE marks SET subject=? WHERE subject=?", (new, old))
            self.conn.execute("UPDATE maxmarks SET subject=? WHERE subject=?", (new, old))
            self.conn.execute("UPDATE assignments SET subject=? WHERE subject=?", (new, old))

    def delete_subject_data(self, sub):
        with self.conn:
            self.conn.execute("DELETE FROM marks WHERE subject=?", (sub,))
            self.conn.execute("DELETE FROM maxmarks WHERE subject=?", (sub,))
            self.conn.execute("DELETE FROM assignments WHERE subject=?", (sub,))

    # ---- users / teacher login ----
    @staticmethod
    def _hash(password, salt_hex):
        return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                                   bytes.fromhex(salt_hex), 200_000).hex()

    def user_count(self):
        return self.conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]

    def admin_count(self):
        return self.conn.execute(
            "SELECT COUNT(*) FROM users WHERE role='admin'").fetchone()[0]

    def add_user(self, username, full_name, role, password):
        salt = os.urandom(16).hex()
        self.conn.execute(
            "INSERT INTO users (username, full_name, role, salt, pw_hash) VALUES (?,?,?,?,?)",
            (username.strip().lower(), full_name.strip(), role, salt, self._hash(password, salt)))
        self.conn.commit()

    def update_user(self, username, full_name, role):
        self.conn.execute("UPDATE users SET full_name=?, role=? WHERE username=?",
                          (full_name.strip(), role, username))
        self.conn.commit()

    def set_password(self, username, password):
        salt = os.urandom(16).hex()
        self.conn.execute("UPDATE users SET salt=?, pw_hash=? WHERE username=?",
                          (salt, self._hash(password, salt), username))
        self.conn.commit()

    def delete_user(self, username):
        self.conn.execute("DELETE FROM users WHERE username=?", (username,))
        self.conn.commit()

    def list_users(self):
        return self.conn.execute(
            "SELECT username, full_name, role FROM users ORDER BY role, username").fetchall()

    def check_login(self, username, password):
        """Return (role, full_name) if the login is right, else None."""
        r = self.conn.execute(
            "SELECT salt, pw_hash, role, full_name FROM users WHERE username=?",
            (username.strip().lower(),)).fetchone()
        if not r:
            return None
        if hmac.compare_digest(self._hash(password, r[0]), r[1]):
            return r[2], r[3]
        return None

    def get_assign(self, username):
        rows = self.conn.execute(
            "SELECT class, subject FROM assignments WHERE username=?", (username,)).fetchall()
        return {(c, sub) for c, sub in rows}

    def set_assign(self, username, pairs):
        with self.conn:
            self.conn.execute("DELETE FROM assignments WHERE username=?", (username,))
            for c, sub in pairs:
                self.conn.execute(
                    "INSERT INTO assignments (username, class, subject) VALUES (?,?,?)",
                    (username, c, sub))

    # ---- maximum marks (editable per class, exam and subject) ----
    def get_max(self, cls, exam):
        """{subject: maximum marks}; subjects never edited use MAX_MARKS."""
        rows = self.conn.execute(
            "SELECT subject, max_marks FROM maxmarks WHERE class=? AND exam=?",
            (cls, exam)).fetchall()
        saved = dict(rows)
        return {sub: float(saved.get(sub, MAX_MARKS)) for sub in SUBJECTS}

    def set_max(self, cls, exam, maxes):
        with self.conn:
            for sub, v in maxes.items():
                self.conn.execute(
                    """INSERT INTO maxmarks (class, exam, subject, max_marks)
                       VALUES (?,?,?,?)
                       ON CONFLICT(class, exam, subject)
                       DO UPDATE SET max_marks=excluded.max_marks""",
                    (cls, exam, sub, float(v)))

    # ---- HPC ----
    def student_marks(self, sid):
        """Return {(exam, subject): marks_text} for one student, all exams."""
        rows = self.conn.execute(
            "SELECT exam, subject, marks FROM marks WHERE student_id=?", (sid,)
        ).fetchall()
        return {(e, sub): v for e, sub, v in rows}

    def get_hpc(self, sid, term):
        rows = self.conn.execute(
            "SELECT field, value FROM hpc WHERE student_id=? AND term=?",
            (sid, term),
        ).fetchall()
        return {f: v for f, v in rows}

    def set_phone(self, sid, phone):
        self.conn.execute("UPDATE students SET phone=? WHERE id=?", (phone, sid))
        self.conn.commit()

    def clear_hpc(self, sid, term):
        with self.conn:
            self.conn.execute(
                "DELETE FROM hpc WHERE student_id=? AND term=?", (sid, term))

    def save_hpc(self, sid, term, data):
        with self.conn:
            for field, value in data.items():
                if value == "":
                    self.conn.execute(
                        "DELETE FROM hpc WHERE student_id=? AND term=? AND field=?",
                        (sid, term, field))
                else:
                    self.conn.execute(
                        """INSERT INTO hpc (student_id, term, field, value)
                           VALUES (?,?,?,?)
                           ON CONFLICT(student_id, term, field)
                           DO UPDATE SET value=excluded.value""",
                        (sid, term, field, value))


# ----------------------------------------------------------------------
# Minimal PDF writer (no extra library needed)
# ----------------------------------------------------------------------
def _esc(s):
    s = str(s).encode("cp1252", "replace").decode("cp1252")
    return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def jpeg_info(data):
    """(width, height, colour components) of a JPEG, or None if it is not a JPEG."""
    if not data or data[:2] != b"\xff\xd8":
        return None
    i, n = 2, len(data)
    while i + 9 < n:
        if data[i] != 0xFF:
            i += 1
            continue
        m = data[i + 1]
        if m == 0xFF:
            i += 1
            continue
        if m in (0xD8, 0x01) or 0xD0 <= m <= 0xD7:
            i += 2
            continue
        seg = int.from_bytes(data[i + 2:i + 4], "big")
        if m in (0xC0, 0xC1, 0xC2):        # start-of-frame
            h = int.from_bytes(data[i + 5:i + 7], "big")
            w = int.from_bytes(data[i + 7:i + 9], "big")
            return w, h, data[i + 9]
        i += 2 + seg
    return None


class PdfPage:
    """One A4 page. Coordinates in points, origin = bottom-left."""
    W, H = 595, 842

    def __init__(self):
        self.ops = []
        self.images = []        # (name, jpeg bytes, width px, height px, colour components)

    def image(self, jpeg, x, y, w, h):
        """Draw a JPEG inside the box x,y,w,h (keeps the picture's shape, centred)."""
        info = jpeg_info(jpeg)
        if not info or info[2] not in (1, 3):
            return False
        pw, ph, comps = info
        k = min(w / pw, h / ph)
        dw, dh = pw * k, ph * k
        name = f"Im{len(self.images) + 1}"
        self.images.append((name, jpeg, pw, ph, comps))
        self.ops.append(f"q {dw:.2f} 0 0 {dh:.2f} {x + (w - dw) / 2:.2f} {y + (h - dh) / 2:.2f} cm /{name} Do Q")
        return True

    def text(self, x, y, s, size=10, bold=False, align="l", color=(0, 0, 0)):
        s = str(s)
        w = len(s) * size * (0.58 if bold else 0.52)   # approximate width
        if align == "c":
            x -= w / 2
        elif align == "r":
            x -= w
        r, g, b = color
        self.ops.append(
            f"BT {r} {g} {b} rg /{'F2' if bold else 'F1'} {size} Tf "
            f"{x:.1f} {y:.1f} Td ({_esc(s)}) Tj ET")

    def line(self, x1, y1, x2, y2, width=0.7):
        self.ops.append(f"0 0 0 RG {width} w {x1} {y1} m {x2} {y2} l S")

    def rect(self, x, y, w, h, fill=None, width=0.6):
        if fill:
            r, g, b = fill
            self.ops.append(f"{r} {g} {b} rg {x} {y} {w} {h} re f")
        self.ops.append(f"0 0 0 RG {width} w {x} {y} {w} {h} re S")


def build_pdf(pages):
    """pages: list of PdfPage -> bytes of a PDF file."""
    objs = {}
    n_pages = len(pages)
    kids = []
    objs[3] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
    objs[4] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>"
    num = 5
    for pg in pages:
        content = "\n".join(pg.ops).encode("cp1252", "replace")
        page_no, content_no = num, num + 1
        num += 2
        xobjs = ""
        for name, jpeg, pw, ph, comps in pg.images:        # photos
            cs = "/DeviceGray" if comps == 1 else "/DeviceRGB"
            objs[num] = (f"<< /Type /XObject /Subtype /Image /Width {pw} /Height {ph} "
                         f"/ColorSpace {cs} /BitsPerComponent 8 /Filter /DCTDecode "
                         f"/Length {len(jpeg)} >>\nstream\n").encode() + jpeg + b"\nendstream"
            xobjs += f"/{name} {num} 0 R "
            num += 1
        kids.append(f"{page_no} 0 R")
        res = "/Font << /F1 3 0 R /F2 4 0 R >>" + (f" /XObject << {xobjs}>>" if xobjs else "")
        objs[page_no] = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {PdfPage.W} {PdfPage.H}] "
            f"/Resources << {res} >> "
            f"/Contents {content_no} 0 R >>").encode()
        objs[content_no] = (f"<< /Length {len(content)} >>\nstream\n").encode() + \
            content + b"\nendstream"
    objs[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objs[2] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {n_pages} >>".encode()

    out = bytearray(b"%PDF-1.4\n")
    offsets = {}
    for i in sorted(objs):
        offsets[i] = len(out)
        out += f"{i} 0 obj\n".encode() + objs[i] + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {num}\n0000000000 65535 f \n".encode()
    for i in range(1, num):
        out += f"{offsets[i]:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {num} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


SIGNATURES = {}        # live: principal / class-teacher signature pictures and names (see SignaturesTab)


def prepare_signature(path):
    """Signature picture file -> JPEG bytes (white background, trimmed, small). Raises ValueError."""
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        raise ValueError("Could not open this file.")
    if Image is not None:
        try:
            im = Image.open(io.BytesIO(data))
            im = ImageOps.exif_transpose(im)
            if im.mode in ("RGBA", "LA", "P"):
                im = im.convert("RGBA")
                bg = Image.new("RGB", im.size, "white")
                bg.paste(im, mask=im.split()[3])
                im = bg
            else:
                im = im.convert("RGB")
            from PIL import ImageChops
            diff = ImageChops.difference(im, Image.new("RGB", im.size, (255, 255, 255))).convert("L").point(
                lambda v: 255 if v > 40 else 0)
            box = diff.getbbox()
            if box:                                        # cut away the empty paper around the signature
                pad = 6
                im = im.crop((max(0, box[0] - pad), max(0, box[1] - pad),
                              min(im.width, box[2] + pad), min(im.height, box[3] + pad)))
            im.thumbnail((600, 220))
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=90)
            return buf.getvalue()
        except Exception:
            raise ValueError("This file is not a picture that can be read (use JPG or PNG).")
    info = jpeg_info(data)
    if not info or info[2] not in (1, 3):
        raise ValueError("Only JPG pictures can be used right now.\n"
                         "To use PNG and other pictures, install Pillow:  py -m pip install pillow")
    if len(data) > 1_000_000:
        raise ValueError("This picture is too big (over 1 MB). Use a smaller one.")
    return data


def draw_signature(pg, label, cx, line_y, label_y, jpeg_key, name_key):
    """Signature line + label; the picture (if any) sits on the line, the name (if any) under the label."""
    pic, nm = SIGNATURES.get(jpeg_key), SIGNATURES.get(name_key, "").strip()
    if pic:
        pg.image(pic, cx - 55, line_y + 2, 110, 36)
    pg.line(cx - 55, line_y, cx + 55, line_y, 0.8)
    pg.text(cx, label_y, label, 10, False, "c")
    if nm:
        pg.text(cx, label_y - 11, nm[:34], 8, False, "c", (0.25, 0.25, 0.25))


PHOTO_SIZE = (300, 400)        # stored photo = 3:4 portrait, 300 x 400 pixels


def prepare_photo(path):
    """Read a picture file and return JPEG bytes (3:4 passport style). Raises ValueError."""
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        raise ValueError("Could not open this file.")
    if Image is not None:
        try:
            im = Image.open(io.BytesIO(data))
            im = ImageOps.exif_transpose(im)
            if im.mode in ("RGBA", "LA", "P"):
                im = im.convert("RGBA")
                bg = Image.new("RGB", im.size, "white")
                bg.paste(im, mask=im.split()[3])
                im = bg
            else:
                im = im.convert("RGB")
            resample = getattr(getattr(Image, "Resampling", Image), "LANCZOS")
            im = ImageOps.fit(im, PHOTO_SIZE, resample, centering=(0.5, 0.3))   # keep the face area
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=85)
            return buf.getvalue()
        except Exception:
            raise ValueError("This file is not a picture that can be read (use JPG or PNG).")
    # Pillow missing: accept ordinary JPG files only
    info = jpeg_info(data)
    if not info or info[2] not in (1, 3):
        raise ValueError("Only JPG photos can be used right now.\n"
                         "To use PNG and other pictures, install Pillow:  py -m pip install pillow")
    if len(data) > 3_000_000:
        raise ValueError("This photo file is too big (over 3 MB). Use a smaller photo.")
    return data


def photo_for_tk(jpeg, w, h):
    """A tk image for the preview, or None if Pillow is not available."""
    if Image is None or not jpeg:
        return None
    try:
        import base64
        im = Image.open(io.BytesIO(jpeg)).convert("RGB")
        im.thumbnail((w, h))
        buf = io.BytesIO()
        im.save(buf, "PNG")
        return tk.PhotoImage(data=base64.b64encode(buf.getvalue()))
    except Exception:
        return None


def draw_photo_box(pg, jpeg, x, y, w=60, h=80):
    """Passport-size photo box (empty 'Photo' box if the student has no photo)."""
    pg.rect(x, y, w, h, (0.97, 0.97, 0.97) if not jpeg else None, 0.8)
    if jpeg:
        pg.image(jpeg, x + 1, y + 1, w - 2, h - 2)
        pg.rect(x, y, w, h, None, 0.8)
    else:
        pg.text(x + w / 2, y + h / 2 - 3, "Photo", 8, False, "c", (0.5, 0.5, 0.5))


def stage_of(cls):
    """NEP 5+3+3+4 stage for a class name."""
    m = re.search(r"\d+", cls)
    n = int(m.group()) if m else 0          # "Nursery" has no number
    if n <= 2:
        return "Foundational"
    if n <= 5:
        return "Preparatory"
    if n <= 8:
        return "Middle"
    return "Secondary"


def hpc_domains(cls):
    return HPC_DOMAINS_FOUNDATIONAL if stage_of(cls) == "Foundational" else HPC_DOMAINS_OTHER


def pg_wrap(pg, x, y, text, width, size=9, line_h=12, max_lines=99):
    chars = max(10, int(width / (size * 0.52)))
    lines = []
    for para in str(text).splitlines() or [""]:
        lines += textwrap.wrap(para, chars) or [""]
    for ln in lines[:max_lines]:
        pg.text(x, y, ln, size)
        y -= line_h
    return y


def pg_box(pg, x, y_top, w, h, title, text):
    pg.rect(x, y_top - h, w, h)
    pg.rect(x, y_top - 18, w, 18, (0.86, 0.91, 0.96))
    pg.text(x + 6, y_top - 13, title, 9, True)
    pg_wrap(pg, x + 6, y_top - 32, text or "-", w - 12, 9, 12, int((h - 36) / 12) + 1)


def make_hpc_pages(db, cls, term, sid, roll, name):
    """Build the HPC pages (list of PdfPage) for one student."""
    data = db.get_hpc(sid, term)
    marks = db.student_marks(sid)
    subs = subjects_for(cls)
    stage = stage_of(cls)
    blue, light = (0.12, 0.31, 0.47), (0.86, 0.91, 0.96)

    def header(pg, subtitle):
        pg.rect(25, 25, 545, 792, width=2)
        pg.rect(30, 30, 535, 782, width=0.5)
        pg.text(297, 785, SCHOOL_NAME, 16, True, "c", blue)
        pg.line(50, 772, 545, 772, 1.5)
        pg.text(297, 752, "HOLISTIC PROGRESS CARD", 14, True, "c")
        pg.text(297, 735, subtitle, 10, False, "c")

    # ---------------- page 1 ----------------
    p1 = PdfPage()
    header(p1, f"{stage} Stage  |  {cls}  |  {term}")
    draw_photo_box(p1, db.get_photo(sid), 485, 688)
    p1.text(55, 708, f"Name: {name}", 11, True)
    p1.text(55, 690, f"Class: {cls}", 10)
    p1.text(230, 690, f"Roll No.: {roll}", 10)
    present, total = data.get("att_present", ""), data.get("att_total", "")
    att = f"{present} / {total} days" if present and total else "-"
    p1.text(330, 690, f"Attendance: {att}", 10)

    y = 668
    if stage == "Foundational":
        about = (f"Height: {data.get('height') or '-'} cm     "
                 f"Weight: {data.get('weight') or '-'} kg     "
                 f"Favourites: {data.get('fav') or '-'}")
        p1.rect(50, y - 42, 495, 42)
        p1.text(56, y - 14, "All About Me", 9, True)
        pg_wrap(p1, 56, y - 29, about, 483, 9, 11, 1)
        y -= 62

    p1.text(55, y, "Learning progress by domain (teacher's assessment)", 10, True)
    y -= 8
    cols = [50, 260, 350, 440, 545]
    row_h = 26
    y -= row_h
    p1.rect(cols[0], y, cols[-1] - cols[0], row_h, light)
    p1.text(cols[0] + 8, y + 9, "Domain", 9, True)
    for i, lvl in enumerate(HPC_LEVELS):
        p1.text((cols[i + 1] + cols[i + 2]) / 2, y + 9, lvl, 9, True, "c")
    for d in hpc_domains(cls):
        y -= row_h
        p1.rect(cols[0], y, cols[-1] - cols[0], row_h)
        p1.text(cols[0] + 8, y + 9, d, 9)
        lvl = data.get("dom:" + d, "")
        if lvl in HPC_LEVELS:
            i = HPC_LEVELS.index(lvl)
            cx = (cols[i + 1] + cols[i + 2]) / 2
            p1.rect(cx - 7, y + 6, 14, 14, blue)
    top = y + row_h * (len(hpc_domains(cls)) + 1)
    for xi in cols[1:-1]:
        p1.line(xi, y, xi, top, 0.6)
    y -= 16
    p1.text(55, y, "Filled box shows the level reached: " + " / ".join(HPC_LEVELS), 8)
    y -= 22
    pg_box(p1, 50, y, 495, 150, "Teacher's profile of the learner", data.get("teacher", ""))

    draw_signature(p1, "Class Teacher", 120, 62, 49, f"teacher:{cls}", f"teacher_name:{cls}")
    draw_signature(p1, "Principal", 475, 62, 49, "principal", "principal_name")

    # ---------------- page 2 ----------------
    p2 = PdfPage()
    header(p2, f"Academic Performance and Reflections  |  {name}  |  {cls}  |  {term}")
    p2.text(55, 719, "Academic performance (marks and CBSE grade)", 10, True)
    exams = [e for e in EXAMS if any((e, sub) in marks for sub in subs)]
    maxes_by_exam = {e: db.get_max(cls, e) for e in exams}
    fs = 8 if len(exams) <= 4 else 6      # smaller text if there are many exams

    def fit(text, width):
        """Shorten text with '.' so it fits inside a column."""
        per = fs * 0.58
        return text if len(text) * per <= width - 4 else text[:max(1, int((width - 4) / per) - 1)] + "."
    rh, y = 20, 706
    x0, x1, xs = 50, 545, 185
    y -= rh
    if not exams:
        p2.text(55, y - 4, "No exam marks entered yet.", 9)
        y -= 14
    else:
        w = (x1 - xs) / len(exams)
        p2.rect(x0, y, x1 - x0, rh, light)
        p2.text(x0 + 8, y + 6, "Subject", 8, True)
        for i, e in enumerate(exams):
            p2.text(xs + w * i + w / 2, y + 6, fit(e, w), fs, True, "c")
        for sub in subs:
            y -= rh
            p2.rect(x0, y, x1 - x0, rh)
            p2.text(x0 + 8, y + 6, sub, 8)
            for i, e in enumerate(exams):
                t = marks.get((e, sub))
                if t is None:
                    shown = "-"
                elif t == "AB":
                    shown = "AB"
                else:
                    mx = maxes_by_exam[e][sub]
                    shown = f"{t}/{mx:g} ({grade_for(float(t), mx)[0]})"
                p2.text(xs + w * i + w / 2, y + 6, shown, fs, False, "c")
        y -= rh
        p2.rect(x0, y, x1 - x0, rh, (0.95, 0.95, 0.95))
        p2.text(x0 + 8, y + 6, "TOTAL", 8, True)
        for i, e in enumerate(exams):
            vals = [marks.get((e, sub)) for sub in subs]
            if any(v is None for v in vals):
                shown = "-"
            else:
                tot = sum(float(v) for v in vals if v != "AB")
                tm = sum(maxes_by_exam[e][sub] for sub in subs)
                shown = f"{tot:g}/{tm:g} ({tot / tm * 100:.1f}%)"
            if len(exams) > 4 and " (" in shown:       # two lines when columns are narrow
                a, b = shown.split(" ", 1)
                p2.text(xs + w * i + w / 2, y + 11, a, fs, True, "c")
                p2.text(xs + w * i + w / 2, y + 3, b, fs, True, "c")
            else:
                p2.text(xs + w * i + w / 2, y + 6, shown, fs, True, "c")
        top = y + rh * (len(subs) + 2)
        for i in range(len(exams)):
            p2.line(xs + w * i, y, xs + w * i, top, 0.6)
        p2.line(xs, y, xs, top, 0.6)
    y -= 14
    box_h = max(40, min(92, int((y - 70) / 4) - 8))      # four boxes; shrink if many subjects
    pg_box(p2, 50, y, 495, box_h, "Parent's feedback", data.get("parent", ""))
    y -= box_h + 8
    pg_box(p2, 50, y, 495, box_h, "Self-assessment (child's own words)", data.get("self", ""))
    y -= box_h + 8
    pg_box(p2, 50, y, 495, box_h, "Peer-assessment", data.get("peer", ""))
    y -= box_h + 8
    pg_box(p2, 50, y, 495, box_h, "My goals / what I want to improve", data.get("goal", ""))
    p2.line(65, 56, 175, 56, 0.8)
    p2.text(120, 44, "Parent", 10, False, "c")
    p2.line(420, 56, 530, 56, 0.8)
    p2.text(475, 44, "Principal", 10, False, "c")
    return [p1]          # page 2 (academic performance + reflections) removed on request


def draw_report_card(pg, cls, exam, r):
    """Draw one student's report card on a PdfPage."""
    blue, light = (0.12, 0.31, 0.47), (0.86, 0.91, 0.96)
    pg.rect(25, 25, 545, 792, width=2)
    pg.rect(30, 30, 535, 782, width=0.5)
    pg.text(297, 785, SCHOOL_NAME, 16, True, "c", blue)
    pg.line(50, 772, 545, 772, 1.5)
    pg.text(297, 750, "REPORT CARD", 14, True, "c")
    pg.text(297, 732, exam, 11, False, "c")

    draw_photo_box(pg, r.get("photo"), 485, 688)
    pg.text(55, 700, f"Name: {r['name']}", 11, True)
    pg.text(55, 682, f"Class: {cls}", 11)
    pg.text(300, 682, f"Roll No.: {r['roll']}", 11)

    # marks table
    x = [50, 270, 360, 440, 545]            # column edges
    heads = ["Subject", "Marks Obtained", "Maximum", "Grade"]
    row_h, y = 24, 655
    pg.rect(x[0], y, x[-1] - x[0], row_h, light)
    for i, h in enumerate(heads):
        pg.text((x[i] + x[i + 1]) / 2, y + 8, h, 10, True, "c")
    for sub, v, g, mx in zip(r["subs"], r["vals"], r["grades"], r["maxes"]):
        y -= row_h
        pg.rect(x[0], y, x[-1] - x[0], row_h)
        pg.text(x[0] + 8, y + 8, sub, 10)
        pg.text((x[1] + x[2]) / 2, y + 8, v or "-", 10, False, "c")
        pg.text((x[2] + x[3]) / 2, y + 8, f"{mx:g}", 10, False, "c")
        pg.text((x[3] + x[4]) / 2, y + 8, g or "-", 10, True, "c")
    y -= row_h
    pg.rect(x[0], y, x[-1] - x[0], row_h, (0.95, 0.95, 0.95))
    pg.text(x[0] + 8, y + 8, "TOTAL", 10, True)
    pg.text((x[1] + x[2]) / 2, y + 8, f"{r['total']:g}", 10, True, "c")
    pg.text((x[2] + x[3]) / 2, y + 8, f"{r['total_max']:g}", 10, True, "c")
    pg.text((x[3] + x[4]) / 2, y + 8, r["grade"] or "-", 10, True, "c")
    for xi in x[1:-1]:                      # vertical column lines
        pg.line(xi, y, xi, 655 + row_h, 0.6)

    # summary
    y -= 38
    cgpa = "-" if r["cgpa"] is None else f"{r['cgpa']:.1f}"
    rank = r["rank"] if r["rank"] != "" else "-"
    pg.text(55, y, f"Percentage: {r['percent']:.1f}%", 11, True)
    pg.text(210, y, f"CGPA: {cgpa}", 11, True)
    pg.text(320, y, f"Rank: {rank}", 11, True)
    col = (0.7, 0, 0.1) if r["result"] == "Fail" else (0.1, 0.5, 0.2)
    pg.text(430, y, f"Result: {r['result']}", 11, True, "l", col)

    # grading key
    y -= 40
    pg.text(55, y, "Grading scale (CBSE 9-point, % of marks):", 8, True)
    parts = []
    for i, (low, g, point) in enumerate(GRADE_SCALE):
        hi = 100 if i == 0 else GRADE_SCALE[i - 1][0] - 1
        parts.append(f"{g}: {low}-{hi}")
    pg.text(55, y - 12, "   ".join(parts), 8)

    # signatures
    draw_signature(pg, "Class Teacher", 120, 95, 82, f"teacher:{cls}", f"teacher_name:{cls}")
    draw_signature(pg, "Parent", 297, 95, 82, "", "")
    draw_signature(pg, "Principal", 475, 95, 82, "principal", "principal_name")


EMAIL_SESSION = {}     # Gmail address + app password, kept in memory only


def ask_email_login(root, db):
    """Return (gmail_address, app_password), asking the user if needed. None = cancelled."""
    if EMAIL_SESSION.get("pwd"):
        return EMAIL_SESSION["addr"], EMAIL_SESSION["pwd"]
    dlg = tk.Toplevel(root)
    dlg.title("Gmail login for sending")
    dlg.transient(root)
    dlg.resizable(False, False)
    frm = ttk.Frame(dlg, padding=14)
    frm.pack()
    ttk.Label(
        frm, justify="left",
        text=("Enter the school's Gmail address and a Gmail APP PASSWORD\n"
              "(16 letters - NOT your normal Gmail password).\n"
              "Create one at: myaccount.google.com/apppasswords\n"
              "(2-Step Verification must be ON for your Google account).\n"
              "The password is not saved; you will be asked again next time\n"
              "you open the program."),
    ).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 10))
    addr = tk.StringVar(value=db.get_setting("gmail", ""))
    pwd = tk.StringVar()
    ttk.Label(frm, text="Gmail address:").grid(row=1, column=0, sticky="w", pady=3)
    ttk.Entry(frm, textvariable=addr, width=32).grid(row=1, column=1)
    ttk.Label(frm, text="App password:").grid(row=2, column=0, sticky="w", pady=3)
    ttk.Entry(frm, textvariable=pwd, width=32, show="*").grid(row=2, column=1)
    result = []

    def ok():
        a, p = addr.get().strip(), pwd.get().replace(" ", "")
        if "@" not in a or len(p) < 8:
            messagebox.showerror("Missing", "Enter the Gmail address and the app password.", parent=dlg)
            return
        result.append((a, p))
        dlg.destroy()

    btns = ttk.Frame(frm)
    btns.grid(row=3, column=0, columnspan=2, pady=(12, 0))
    ttk.Button(btns, text="OK", command=ok).pack(side="left", padx=6)
    ttk.Button(btns, text="Cancel", command=dlg.destroy).pack(side="left", padx=6)
    dlg.grab_set()
    dlg.wait_window()
    if not result:
        return None
    a, p = result[0]
    db.set_setting("gmail", a)
    EMAIL_SESSION.update(addr=a, pwd=p)
    return a, p


def send_pdf_emails(addr, pwd, items, progress=None):
    """items: list of (to, subject, body, filename, pdf_bytes). Returns (sent, failed)."""
    sent, failed = 0, []
    with smtplib.SMTP_SSL("smtp.gmail.com", 465,
                          context=ssl.create_default_context(), timeout=40) as srv:
        srv.login(addr, pwd)               # may raise SMTPAuthenticationError
        for i, (to, subject, body, fname, data) in enumerate(items, 1):
            msg = EmailMessage()
            msg["From"] = formataddr((SCHOOL_NAME, addr))
            msg["To"] = to
            msg["Subject"] = subject
            msg.set_content(body)
            msg.add_attachment(data, maintype="application", subtype="pdf", filename=fname)
            try:
                srv.send_message(msg)
                sent += 1
            except (smtplib.SMTPException, OSError) as e:
                failed.append((to, str(e)))
            if progress:
                progress(i, len(items))
    return sent, failed


def email_batch(root, db, items):
    """Log in (if needed), send the emails, and show the result."""
    if not items:
        return
    login = ask_email_login(root, db)
    if not login:
        return
    old_title = root.title()

    def progress(i, n):
        root.title(f"Sending email {i} of {n} ...")
        root.update()

    try:
        sent, failed = send_pdf_emails(login[0], login[1], items, progress)
    except smtplib.SMTPAuthenticationError:
        EMAIL_SESSION.clear()
        messagebox.showerror(
            "Gmail login failed",
            "Gmail did not accept the address or app password.\n\n"
            "Use an APP PASSWORD (not the normal password) from "
            "myaccount.google.com/apppasswords, then try again.")
        return
    except (smtplib.SMTPException, OSError) as e:
        messagebox.showerror("Could not send", f"Email could not be sent:\n{e}\n\n"
                                               "Check the internet connection and try again.")
        return
    finally:
        root.title(old_title)
    text = f"{sent} email(s) sent."
    if failed:
        text += f"\n\n{len(failed)} failed:\n" + "\n".join(f"{t}: {e[:60]}" for t, e in failed[:8])
    messagebox.showinfo("Email result", text)


def valid_email(addr):
    return bool(re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", addr or ""))


class StudentPicker(tk.Toplevel):
    """Tick-box list of students. result = list of chosen ids, or None if cancelled."""

    def __init__(self, root, entries, title="Select students"):
        super().__init__(root)
        self.title(title)
        self.result = None
        self.vars = {}
        self.geometry("500x580")
        self.transient(root)
        ttk.Label(self, text="Tick the students, then click OK.", padding=8).pack(anchor="w")
        row = ttk.Frame(self, padding=(8, 0))
        row.pack(fill="x")
        ttk.Button(row, text="Select all", command=lambda: self.set_all(True)).pack(side="left")
        ttk.Button(row, text="Clear all", command=lambda: self.set_all(False)).pack(side="left", padx=6)
        box = ttk.Frame(self, padding=8)
        box.pack(fill="both", expand=True)
        canvas = tk.Canvas(box, highlightthickness=0)
        sb = ttk.Scrollbar(box, orient="vertical", command=canvas.yview)
        inner = ttk.Frame(canvas)
        canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        self.bind("<MouseWheel>", lambda e: canvas.yview_scroll(int(-e.delta / 120), "units"))
        for sid, label in entries:
            v = tk.BooleanVar(value=False)
            self.vars[sid] = v
            ttk.Checkbutton(inner, text=label, variable=v).pack(anchor="w", pady=1)
        bottom = ttk.Frame(self, padding=8)
        bottom.pack(fill="x")
        ttk.Button(bottom, text="OK", command=self.ok).pack(side="right")
        ttk.Button(bottom, text="Cancel", command=self.destroy).pack(side="right", padx=6)

    def set_all(self, value):
        for v in self.vars.values():
            v.set(value)

    def ok(self):
        self.result = [sid for sid, v in self.vars.items() if v.get()]
        self.destroy()


def pick_students(root, entries, title="Select students"):
    d = StudentPicker(root, entries, title)
    try:
        d.wait_visibility()
        d.grab_set()
    except tk.TclError:
        pass
    d.wait_window()
    return d.result


class WhatsAppQueue(tk.Toplevel):
    """Opens one parent's WhatsApp chat at a time. WhatsApp itself needs a human to press Send."""

    def __init__(self, root, items, note="", folder=None):
        super().__init__(root)
        self.title("Send on WhatsApp - one by one")
        self.items = items          # (label, phone, message text)
        self.i = 0
        self.transient(root)
        frm = ttk.Frame(self, padding=16)
        frm.pack(fill="both", expand=True)
        self.info = ttk.Label(frm, justify="left", wraplength=440, font=("Segoe UI", 10, "bold"))
        self.info.pack(anchor="w")
        self.btn = ttk.Button(frm, command=self.open_next)
        self.btn.pack(pady=10, anchor="w")
        ttk.Label(frm, justify="left", wraplength=440, text=(
            "1. Click the button: WhatsApp opens the chat of that parent.\n"
            "2. Press Send in WhatsApp (attach the PDF first if this is an HPC).\n"
            "3. Come back here and click the button again for the next parent.")).pack(anchor="w")
        if folder:
            ttk.Button(frm, text="Open the PDF folder",
                       command=lambda: open_file(str(folder))).pack(pady=(10, 0), anchor="w")
        if note:
            ttk.Label(frm, text=note, foreground="#b00020", wraplength=440).pack(pady=(10, 0), anchor="w")
        self.update_text()

    def update_text(self):
        n = len(self.items)
        if self.i >= n:
            self.info.config(text=f"All {n} chats opened.")
            self.btn.config(text="Close", command=self.destroy)
            return
        label, phone, _ = self.items[self.i]
        self.info.config(text=f"Next: {label}   ({phone})   [{self.i + 1} of {n}]")
        self.btn.config(text="Open WhatsApp chat")

    def open_next(self):
        label, phone, text = self.items[self.i]
        webbrowser.open(whatsapp_url(phone, text))
        self.i += 1
        self.update_text()


def whatsapp_url(phone, text):
    """wa.me link; 10-digit Indian numbers get the 91 country code."""
    phone = re.sub(r"\D", "", phone or "")
    if len(phone) == 10:
        phone = "91" + phone
    base = f"https://wa.me/{phone}" if phone else "https://wa.me/"
    return base + "?text=" + urllib.parse.quote(text)


def reveal_file(path):
    """Show the file inside its folder (selected, on Windows)."""
    try:
        import subprocess
        if os.name == "nt":
            subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
        else:
            open_file(str(Path(path).parent))
    except Exception:
        pass


def open_file(path):
    try:
        os.startfile(path)                    # Windows
    except AttributeError:
        webbrowser.open(Path(path).as_uri())  # other systems


def grade_for(marks, out_of=MAX_MARKS):
    """Return (grade, grade_point) for marks, using the CBSE 9-point scale."""
    pct = marks / out_of * 100
    for low, grade, point in GRADE_SCALE:
        if pct >= low:
            return grade, point
    return "E2", 0


def parse_marks(text, max_marks=MAX_MARKS):
    """Return ('', None) blank, ('AB', None) absent, or (number text, float).
    Raises ValueError if invalid or above max_marks."""
    t = text.strip().upper()
    if t == "":
        return "", None
    if t in ("AB", "A"):
        return "AB", None
    v = float(t)  # may raise ValueError
    if not (0 <= v <= max_marks):          # also rejects nan / inf
        raise ValueError("out of range")
    return (str(int(v)) if v == int(v) else str(v)), v


# ----------------------------------------------------------------------
# GUI
# ----------------------------------------------------------------------
def sync_exam_combo(cb, var):
    """Refresh an exam drop-down after the exam list was edited."""
    cb["values"] = EXAMS
    if var.get() not in EXAMS:
        var.set(EXAMS[0])


def center_window(win):
    win.update_idletasks()
    w, h = win.winfo_reqwidth(), win.winfo_reqheight()
    x = (win.winfo_screenwidth() - w) // 2
    y = max(20, (win.winfo_screenheight() - h) // 3)
    win.geometry(f"+{x}+{y}")


class SetupDialog(tk.Toplevel):
    """First run only: create the Principal/Admin account."""

    def __init__(self, root, db):
        super().__init__(root)
        self.db = db
        self.created = False
        self.title("First-time setup")
        self.resizable(False, False)
        frm = ttk.Frame(self, padding=18)
        frm.pack()
        ttk.Label(frm, text=SCHOOL_NAME, font=("Segoe UI", 12, "bold")).grid(
            row=0, column=0, columnspan=2, pady=(0, 4))
        ttk.Label(frm, justify="left", text=(
            "First-time setup: create the Principal / Admin account.\n"
            "The Admin can add teachers and sees everything.\n"
            "Remember this password - there is no reset button.")).grid(
            row=1, column=0, columnspan=2, pady=(0, 10))
        self.name_var, self.user_var = tk.StringVar(), tk.StringVar(value="admin")
        self.pw_var, self.pw2_var = tk.StringVar(), tk.StringVar()
        for r, (label, var, show) in enumerate((
                ("Full name", self.name_var, ""), ("Username", self.user_var, ""),
                ("Password", self.pw_var, "*"), ("Repeat password", self.pw2_var, "*")), start=2):
            ttk.Label(frm, text=label).grid(row=r, column=0, sticky="w", pady=3)
            e = ttk.Entry(frm, textvariable=var, width=28, show=show)
            e.grid(row=r, column=1, padx=6)
            e.bind("<Return>", lambda ev: self.create())
        self.msg = ttk.Label(frm, text="", foreground="#b00020")
        self.msg.grid(row=6, column=0, columnspan=2)
        ttk.Button(frm, text="Create account", command=self.create).grid(
            row=7, column=0, columnspan=2, pady=(8, 0))
        center_window(self)
        self.attributes("-topmost", True)

    def create(self):
        user = self.user_var.get().strip().lower()
        if not re.fullmatch(r"[a-z0-9._-]{3,20}", user):
            self.msg.config(text="Username: 3-20 letters/numbers (no spaces).")
        elif len(self.pw_var.get()) < 4:
            self.msg.config(text="Password must be at least 4 characters.")
        elif self.pw_var.get() != self.pw2_var.get():
            self.msg.config(text="The two passwords do not match.")
        else:
            self.db.add_user(user, self.name_var.get(), "admin", self.pw_var.get())
            self.created = True
            self.destroy()


class LoginDialog(tk.Toplevel):
    def __init__(self, root, db):
        super().__init__(root)
        self.db = db
        self.result = None            # (username, role, full_name)
        self.title("Login")
        self.resizable(False, False)
        frm = ttk.Frame(self, padding=18)
        frm.pack()
        ttk.Label(frm, text=SCHOOL_NAME, font=("Segoe UI", 12, "bold")).grid(
            row=0, column=0, columnspan=2, pady=(0, 4))
        ttk.Label(frm, text="Please log in").grid(row=1, column=0, columnspan=2, pady=(0, 10))
        self.user_var, self.pw_var = tk.StringVar(), tk.StringVar()
        ttk.Label(frm, text="Username").grid(row=2, column=0, sticky="w", pady=3)
        ue = ttk.Entry(frm, textvariable=self.user_var, width=26)
        ue.grid(row=2, column=1, padx=6)
        ttk.Label(frm, text="Password").grid(row=3, column=0, sticky="w", pady=3)
        pe = ttk.Entry(frm, textvariable=self.pw_var, width=26, show="*")
        pe.grid(row=3, column=1, padx=6)
        for e in (ue, pe):
            e.bind("<Return>", lambda ev: self.try_login())
        self.msg = ttk.Label(frm, text="", foreground="#b00020")
        self.msg.grid(row=4, column=0, columnspan=2)
        ttk.Button(frm, text="Login", command=self.try_login).grid(
            row=5, column=0, columnspan=2, pady=(8, 0))
        center_window(self)
        self.attributes("-topmost", True)
        ue.focus_set()

    def try_login(self):
        u = self.user_var.get().strip().lower()
        res = self.db.check_login(u, self.pw_var.get())
        if res:
            self.result = (u, res[0], res[1])
            self.destroy()
        else:
            self.msg.config(text="Wrong username or password.")
            self.pw_var.set("")


def ask_login(root, db):
    """First-run admin setup (if there are no users), then login. None = cancelled."""
    if db.user_count() == 0:
        d = SetupDialog(root, db)
        d.wait_window()
        if not d.created:
            return None
    d = LoginDialog(root, db)
    d.wait_window()
    return d.result


class App(tk.Tk):
    def __init__(self, login=True, user=None):
        super().__init__()
        self.db = Database(DB_FILE)
        EXAMS[:] = self.db.get_exams()
        SUBJECTS[:] = self.db.get_subjects()
        SUBJECT_CLASSES.clear()
        SUBJECT_CLASSES.update(self.db.get_subject_classes())
        SIGNATURES.clear()
        SIGNATURES.update(self.db.load_signatures())
        self.user = user or ("admin", "admin", "Administrator")   # (username, role, full name)
        if login:
            self.withdraw()
            who = ask_login(self, self.db)
            if who is None:
                self.destroy()
                raise SystemExit(0)
            self.user = who
        username, role, fullname = self.user
        self.title(f"{SCHOOL_NAME} - Marks Entry")
        self.geometry("1150x700")
        self.minsize(900, 500)
        self.deiconify()
        try:
            self.state("zoomed")          # start maximised on Windows
        except tk.TclError:
            pass

        header = tk.Frame(self, bg="#1f4e79")
        header.pack(fill="x")
        tk.Label(
            header, text=SCHOOL_NAME, bg="#1f4e79", fg="white",
            font=("Segoe UI", 16, "bold"), pady=6,
        ).pack()
        tk.Label(
            header, text="Student Marks Entry System", bg="#1f4e79",
            fg="#d9e6f2", font=("Segoe UI", 10), pady=(0),
        ).pack()
        who_txt = ("Principal / Admin" if role == "admin" else "Teacher")
        tk.Label(
            header, text=f"Logged in: {fullname or username}  ({who_txt})   -   close the window to log out",
            bg="#1f4e79", fg="#ffd966", font=("Segoe UI", 9),
        ).pack(pady=(0, 6))

        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=8, pady=8)
        self.students_tab = self.results_tab = self.hpc_tab = self.teachers_tab = None
        self.exams_tab = None

        if role == "admin":
            self.students_tab = StudentsTab(nb, self.db)
            self.marks_tab = MarksTab(nb, self.db)
            self.results_tab = ResultsTab(nb, self.db)
            nb.add(self.students_tab, text="  1. Students  ")
            nb.add(self.marks_tab, text="  2. Enter Marks  ")
            self.hpc_tab = HPCTab(nb, self.db)
            nb.add(self.results_tab, text="  3. Results / Export  ")
            nb.add(self.hpc_tab, text="  4. HPC  ")
            self.teachers_tab = TeachersTab(nb, self.db, username)
            nb.add(self.teachers_tab, text="  5. Teachers  ")
            self.exams_tab = ExamsTab(nb, self.db)
            nb.add(self.exams_tab, text="  6. Exams  ")
            self.subjects_tab = SubjectsTab(nb, self.db)
            nb.add(self.subjects_tab, text="  7. Subjects  ")
            self.phone_tab = PhoneTab(nb, self.db)
            nb.add(self.phone_tab, text="  8. Phone  ")
            self.sig_tab = SignaturesTab(nb, self.db)
            nb.add(self.sig_tab, text="  9. Signatures  ")
        else:
            allowed = self.db.get_assign(username)
            self.marks_tab = MarksTab(nb, self.db, allowed=allowed)
            nb.add(self.marks_tab, text="  Enter Marks  ")

        def on_tab_change(_):
            tab = nb.nametowidget(nb.select())
            if hasattr(tab, "refresh"):
                tab.refresh()

        nb.bind("<<NotebookTabChanged>>", on_tab_change)


class StudentsTab(ttk.Frame):
    def __init__(self, parent, db):
        super().__init__(parent, padding=10)
        self.db = db
        self.selected_id = None

        top = ttk.Frame(self)
        top.pack(fill="x")
        ttk.Label(top, text="Class:").pack(side="left")
        self.cls_var = tk.StringVar(value=CLASSES[0])
        cb = ttk.Combobox(top, textvariable=self.cls_var, values=CLASSES,
                          state="readonly", width=14)
        cb.pack(side="left", padx=6)
        cb.bind("<<ComboboxSelected>>", lambda e: self.refresh())
        self.count_lbl = ttk.Label(top, text="")
        self.count_lbl.pack(side="left", padx=12)

        mid = ttk.Frame(self)
        mid.pack(fill="both", expand=True, pady=8)
        self.pending_photo = None          # photo chosen before the student is added
        photo_box = ttk.LabelFrame(mid, text="Student photo", padding=8)
        photo_box.pack(side="right", fill="y", padx=(10, 0))
        self.photo_lbl = tk.Label(photo_box, width=15, height=9, bg="#eeeeee", relief="solid", bd=1,
                                  text="No photo", fg="#777777", compound="center")
        self.photo_lbl.pack()
        self.photo_img = None              # keep a reference so Tk does not drop the picture
        ttk.Button(photo_box, text="Add / change photo...", command=self.choose_photo).pack(fill="x", pady=(8, 2))
        ttk.Button(photo_box, text="Remove photo", command=self.remove_photo).pack(fill="x", pady=2)
        ttk.Label(photo_box, foreground="#666666", wraplength=150, justify="left",
                  text="Click a student, then add the photo. JPG / PNG. "
                       "It is cut to passport size and printed on the report card and HPC."
                  ).pack(pady=(6, 0))

        self.tree = ttk.Treeview(mid, columns=("roll", "name", "phone", "email", "photo"),
                                 show="headings", height=16)
        self.tree.heading("photo", text="Photo")
        self.tree.column("photo", width=60, anchor="center")
        self.tree.heading("roll", text="Roll No.")
        self.tree.heading("name", text="Student Name")
        self.tree.heading("phone", text="Parent Mobile")
        self.tree.heading("email", text="Parent Email")
        self.tree.column("roll", width=80, anchor="center")
        self.tree.column("name", width=300)
        self.tree.column("phone", width=130, anchor="center")
        self.tree.column("email", width=240)
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self.on_select)

        form = ttk.Frame(self)
        form.pack(fill="x")
        ttk.Label(form, text="Roll No.:").grid(row=0, column=0, padx=4)
        self.roll_var = tk.StringVar()
        ttk.Entry(form, textvariable=self.roll_var, width=6).grid(row=0, column=1)
        ttk.Label(form, text="Name:").grid(row=0, column=2, padx=(12, 4))
        self.name_var = tk.StringVar()
        name_entry = ttk.Entry(form, textvariable=self.name_var, width=30)
        name_entry.grid(row=0, column=3)
        ttk.Label(form, text="Parent Mobile:").grid(row=0, column=4, padx=(12, 4))
        self.phone_var = tk.StringVar()
        phone_entry = ttk.Entry(form, textvariable=self.phone_var, width=14)
        phone_entry.grid(row=0, column=5)
        ttk.Label(form, text="Parent Email:").grid(row=0, column=6, padx=(12, 4))
        self.email_var = tk.StringVar()
        email_entry = ttk.Entry(form, textvariable=self.email_var, width=26)
        email_entry.grid(row=0, column=7)
        email_entry.bind("<Return>", lambda e: self.add())
        ttk.Button(form, text="Add", command=self.add).grid(row=1, column=3, pady=6, sticky="e")
        ttk.Button(form, text="Update selected", command=self.update).grid(row=1, column=4, columnspan=2, pady=6)
        ttk.Button(form, text="Delete selected", command=self.delete).grid(row=1, column=6, padx=2, pady=6)
        ttk.Button(form, text="Clear", command=self.clear_form).grid(row=1, column=7, padx=2, pady=6)

        self.refresh()

    def refresh(self):
        self.tree.delete(*self.tree.get_children())
        rows = self.db.students(self.cls_var.get())
        phones = self.db.phones(self.cls_var.get())
        emails = self.db.emails(self.cls_var.get())
        have = self.db.photo_ids(self.cls_var.get())
        for sid, roll, name in rows:
            self.tree.insert("", "end", iid=str(sid),
                             values=(roll, name, phones.get(sid, ""), emails.get(sid, ""),
                                     "Yes" if sid in have else "-"))
        self.count_lbl.config(text=f"Total students: {len(rows)}")
        self.clear_form()

    def clear_form(self):
        self.selected_id = None
        self.pending_photo = None
        self.show_photo(None)
        self.roll_var.set(str(self.db.next_roll(self.cls_var.get())))
        self.name_var.set("")
        self.phone_var.set("")
        self.email_var.set("")
        self.tree.selection_remove(self.tree.selection())

    def on_select(self, _):
        sel = self.tree.selection()
        if not sel:
            return
        self.selected_id = int(sel[0])
        roll, name, phone, email, _p = self.tree.item(sel[0], "values")
        self.pending_photo = None
        self.show_photo(self.db.get_photo(self.selected_id))
        self.roll_var.set(roll)
        self.name_var.set(name)
        self.phone_var.set(phone)
        self.email_var.set(email)

    # ---- photo ----
    def show_photo(self, jpeg):
        img = photo_for_tk(jpeg, 105, 140) if jpeg else None
        self.photo_img = img
        if img is not None:
            self.photo_lbl.config(image=img, text="", width=105, height=140)
        else:
            msg = "No photo" if not jpeg else "Photo saved\n(preview needs\nPillow)"
            self.photo_lbl.config(image="", text=msg, width=15, height=9)

    def choose_photo(self):
        path = filedialog.askopenfilename(
            title="Choose the student's photo",
            filetypes=[("Pictures", "*.jpg *.jpeg *.png *.bmp *.gif *.webp"), ("All files", "*.*")])
        if not path:
            return
        try:
            jpeg = prepare_photo(path)
        except ValueError as e:
            messagebox.showerror("Photo", str(e))
            return
        if self.selected_id is None:
            self.pending_photo = jpeg          # saved when you click Add
            self.show_photo(jpeg)
            messagebox.showinfo("Photo", "Photo is ready. Fill in the name and click Add to save it with the student.")
        else:
            self.db.set_photo(self.selected_id, jpeg)
            self.show_photo(jpeg)
            self.tree.set(str(self.selected_id), "photo", "Yes")

    def remove_photo(self):
        if self.selected_id is None:
            self.pending_photo = None
            self.show_photo(None)
            return
        if self.db.get_photo(self.selected_id) is None:
            messagebox.showinfo("Photo", "This student has no photo.")
            return
        if messagebox.askyesno("Remove photo", "Remove this student's photo?"):
            self.db.set_photo(self.selected_id, None)
            self.show_photo(None)
            self.tree.set(str(self.selected_id), "photo", "-")

    def _read_form(self):
        try:
            roll = int(self.roll_var.get())
        except ValueError:
            messagebox.showerror("Invalid", "Roll number must be a number.")
            return None
        name = self.name_var.get().strip()
        if not name:
            messagebox.showerror("Invalid", "Please enter the student's name.")
            return None
        em = self.email_var.get().strip()
        if em and not valid_email(em):
            messagebox.showerror("Invalid", "The parent email address does not look right.")
            return None
        return roll, name, self.phone_var.get().strip()

    def add(self):
        data = self._read_form()
        if not data:
            return
        try:
            sid = self.db.add_student(self.cls_var.get(), *data)
            self.db.set_email(sid, self.email_var.get().strip())
            if self.pending_photo:
                self.db.set_photo(sid, self.pending_photo)
        except sqlite3.IntegrityError:
            messagebox.showerror("Duplicate", "This roll number already exists in this class.")
            return
        self.refresh()

    def update(self):
        if self.selected_id is None:
            messagebox.showinfo("Select", "Click a student in the list first.")
            return
        data = self._read_form()
        if not data:
            return
        try:
            self.db.update_student(self.selected_id, *data)
            self.db.set_email(self.selected_id, self.email_var.get().strip())
        except sqlite3.IntegrityError:
            messagebox.showerror("Duplicate", "This roll number already exists in this class.")
            return
        self.refresh()

    def delete(self):
        if self.selected_id is None:
            messagebox.showinfo("Select", "Click a student in the list first.")
            return
        if messagebox.askyesno(
            "Confirm delete",
            "Delete this student and ALL their marks? This cannot be undone.",
        ):
            self.db.delete_student(self.selected_id)
            self.refresh()


class MarksTab(ttk.Frame):
    def __init__(self, parent, db, allowed=None):
        super().__init__(parent, padding=10)
        self.db = db
        self.allowed = allowed          # None = everything; else {(class, subject), ...}
        self.cells = {}        # (student_id, subject) -> Entry
        self.max_cells = {}    # subject -> Entry (maximum marks)
        self.order = []        # student ids in row order
        self.subjects = list(SUBJECTS)
        if allowed is None:
            my_classes = list(CLASSES)
        else:
            my_classes = [c for c in CLASSES if any(a[0] == c for a in allowed)]

        top = ttk.Frame(self)
        top.pack(fill="x")
        ttk.Label(top, text="Class:").pack(side="left")
        self.cls_var = tk.StringVar(value=my_classes[0] if my_classes else "")
        cb1 = ttk.Combobox(top, textvariable=self.cls_var, values=my_classes,
                           state="readonly", width=14)
        cb1.pack(side="left", padx=6)
        ttk.Label(top, text="Exam:").pack(side="left", padx=(12, 0))
        self.exam_var = tk.StringVar(value=EXAMS[0])
        cb2 = ttk.Combobox(top, textvariable=self.exam_var, values=EXAMS,
                           state="readonly", width=16)
        cb2.pack(side="left", padx=6)
        self.exam_cb = cb2
        for cb in (cb1, cb2):
            cb.bind("<<ComboboxSelected>>", lambda e: self.load())
        ttk.Button(top, text="SAVE MARKS", command=self.save).pack(side="left", padx=16)
        ttk.Label(
            top,
            text="Type AB for absent.  Enter = next student, Tab = next subject.",
        ).pack(side="left", padx=8)

        top2 = ttk.Frame(self)
        top2.pack(fill="x", pady=(6, 0))
        ttk.Label(top2, text="MAXIMUM MARKS: change the yellow boxes (per subject), or set all subjects to:",
                  foreground="#1f4e79").pack(side="left")
        self.all_max_var = tk.StringVar(value=f"{MAX_MARKS:g}")
        ttk.Entry(top2, textvariable=self.all_max_var, width=6).pack(side="left", padx=4)
        ttk.Button(top2, text="Apply to all subjects", command=self.apply_all_max).pack(side="left")
        ttk.Label(top2, text="   then click SAVE MARKS.").pack(side="left")

        outer = ttk.Frame(self)
        outer.pack(fill="both", expand=True, pady=8)
        self.canvas = tk.Canvas(outer, highlightthickness=0)
        vs = ttk.Scrollbar(outer, orient="vertical", command=self.canvas.yview)
        hs = ttk.Scrollbar(outer, orient="horizontal", command=self.canvas.xview)
        self.canvas.configure(yscrollcommand=vs.set, xscrollcommand=hs.set)
        vs.pack(side="right", fill="y")
        hs.pack(side="bottom", fill="x")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.grid_frame = ttk.Frame(self.canvas)
        self.canvas.create_window((0, 0), window=self.grid_frame, anchor="nw")
        self.grid_frame.bind(
            "<Configure>",
            lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")),
        )
        self.canvas.bind_all(
            "<MouseWheel>",
            lambda e: self.canvas.yview_scroll(int(-e.delta / 120), "units"),
        )
        self.status = ttk.Label(self, text="")
        self.status.pack(anchor="w")
        self.load()

    def refresh(self):
        sync_exam_combo(self.exam_cb, self.exam_var)
        self.load()

    def apply_all_max(self):
        try:
            v = float(self.all_max_var.get().strip())
            if not (0 < v <= 1000):
                raise ValueError
        except ValueError:
            messagebox.showerror("Invalid", "Enter a maximum greater than 0, for example 100.")
            return
        for me in self.max_cells.values():
            me.delete(0, "end")
            me.insert(0, f"{v:g}")

    def visible_subjects(self, cls):
        mine = subjects_for(cls)
        if self.allowed is None:
            return mine
        return [s for s in mine if (cls, s) in self.allowed]

    def load(self):
        for w in self.grid_frame.winfo_children():
            w.destroy()
        self.cells.clear()
        self.max_cells = {}
        self.order = []
        cls, exam = self.cls_var.get(), self.exam_var.get()
        self.subjects = self.visible_subjects(cls)
        students = self.db.students(cls)
        saved = self.db.get_marks(cls, exam)

        ttk.Label(self.grid_frame, text="Roll", font=("Segoe UI", 9, "bold")).grid(row=0, column=0, padx=4, pady=2)
        ttk.Label(self.grid_frame, text="Student Name", font=("Segoe UI", 9, "bold")).grid(row=0, column=1, padx=4, sticky="w")
        for c, sub in enumerate(self.subjects, start=2):
            ttk.Label(self.grid_frame, text=sub, font=("Segoe UI", 9, "bold"),
                      wraplength=80, justify="center").grid(row=0, column=c, padx=2)

        maxes = self.db.get_max(cls, exam)
        ttk.Label(self.grid_frame, text="Max marks", font=("Segoe UI", 9, "bold"),
                  foreground="#1f4e79").grid(row=1, column=1, sticky="e", padx=4)
        for c, sub in enumerate(self.subjects, start=2):
            me = tk.Entry(self.grid_frame, width=8, justify="center", bg="#fff4c2",
                          relief="solid", bd=1)
            me.grid(row=1, column=c, padx=2, pady=(0, 8))
            me.insert(0, f"{maxes[sub]:g}")
            self.max_cells[sub] = me

        for r, (sid, roll, name) in enumerate(students, start=2):
            self.order.append(sid)
            ttk.Label(self.grid_frame, text=str(roll)).grid(row=r, column=0, padx=4)
            ttk.Label(self.grid_frame, text=name, width=28).grid(row=r, column=1, padx=4, sticky="w")
            for c, sub in enumerate(self.subjects, start=2):
                e = ttk.Entry(self.grid_frame, width=8, justify="center")
                e.grid(row=r, column=c, padx=2, pady=1)
                e.insert(0, saved.get((sid, sub), ""))
                e.bind("<Return>", lambda ev, s=sid, su=sub: self.focus_below(s, su))
                e.bind("<Down>", lambda ev, s=sid, su=sub: self.focus_below(s, su))
                e.bind("<Up>", lambda ev, s=sid, su=sub: self.focus_below(s, su, -1))
                self.cells[(sid, sub)] = e
        if not students:
            ttk.Label(self.grid_frame,
                      text="No students in this class yet. Add them in the Students tab.").grid(row=2, column=0, columnspan=10, pady=20)
        self.status.config(text=f"{cls} - {exam}: {len(students)} students")

    def focus_below(self, sid, sub, step=1):
        i = self.order.index(sid) + step
        if 0 <= i < len(self.order):
            e = self.cells[(self.order[i], sub)]
            e.focus_set()
            e.select_range(0, "end")
        return "break"

    def save(self):
        cls, exam = self.cls_var.get(), self.exam_var.get()
        maxes, bad_max = {}, 0
        for sub, me in self.max_cells.items():
            try:
                v = float(me.get().strip())
                if not (0 < v <= 1000):
                    raise ValueError
                maxes[sub] = v
                me.config(fg="black")
            except ValueError:
                bad_max += 1
                me.config(fg="red")
        if bad_max:
            messagebox.showerror(
                "Invalid maximum marks",
                f"{bad_max} maximum-marks box(es) are invalid (shown in red).\n"
                "Enter a number greater than 0, for example 100, 50 or 20.\n"
                "Nothing was saved.")
            return
        entries, errors = [], []
        for (sid, sub), e in self.cells.items():
            try:
                text, _ = parse_marks(e.get(), maxes[sub])
            except ValueError:
                errors.append((sid, sub))
                e.config(foreground="red")
                continue
            e.config(foreground="")
            entries.append((sid, sub, text))
        if errors:
            messagebox.showerror(
                "Invalid marks",
                f"{len(errors)} cell(s) have invalid marks (shown in red).\n"
                "Marks must be a number from 0 up to that subject's maximum "
                "(yellow box at the top), or AB.\n"
                "Nothing was saved.",
            )
            return
        self.db.set_max(cls, exam, maxes)
        self.db.save_marks(exam, entries)
        messagebox.showinfo("Saved", "Marks and maximum marks saved successfully.")


class ResultsTab(ttk.Frame):
    def __init__(self, parent, db):
        super().__init__(parent, padding=10)
        self.db = db
        self.rows = []

        top = ttk.Frame(self)
        top.pack(fill="x")
        ttk.Label(top, text="Class:").pack(side="left")
        self.cls_var = tk.StringVar(value=CLASSES[0])
        cb1 = ttk.Combobox(top, textvariable=self.cls_var, values=CLASSES,
                           state="readonly", width=14)
        cb1.pack(side="left", padx=6)
        ttk.Label(top, text="Exam:").pack(side="left", padx=(12, 0))
        self.exam_var = tk.StringVar(value=EXAMS[0])
        cb2 = ttk.Combobox(top, textvariable=self.exam_var, values=EXAMS,
                           state="readonly", width=16)
        cb2.pack(side="left", padx=6)
        self.exam_cb = cb2
        for cb in (cb1, cb2):
            cb.bind("<<ComboboxSelected>>", lambda e: self.refresh())
        ttk.Button(top, text="Export to CSV (Excel)", command=self.export).pack(side="left", padx=16)

        parent_bar = ttk.Frame(self)
        parent_bar.pack(fill="x", pady=(6, 0))
        ttk.Label(parent_bar, text="For ONE parent - select a student below.  Parent mobile:").pack(side="left")
        self.phone_var = tk.StringVar()
        ttk.Entry(parent_bar, textvariable=self.phone_var, width=14).pack(side="left", padx=4)
        ttk.Button(parent_bar, text="Send on WhatsApp", command=self.send_whatsapp).pack(side="left", padx=6)
        ttk.Button(parent_bar, text="Copy message", command=self.copy_message).pack(side="left", padx=2)
        ttk.Button(parent_bar, text="Report card PDF", command=self.save_report_card).pack(side="left", padx=2)
        ttk.Button(parent_bar, text="All students PDF (print)", command=self.save_all_pdf).pack(side="left", padx=12)

        email_bar = ttk.Frame(self)
        email_bar.pack(fill="x", pady=(4, 0))
        ttk.Label(email_bar, text="Parent email:").pack(side="left")
        self.email_var = tk.StringVar()
        ttk.Entry(email_bar, textvariable=self.email_var, width=30).pack(side="left", padx=4)
        ttk.Button(email_bar, text="Email report card to this parent",
                   command=self.email_one).pack(side="left", padx=6)

        bulk = ttk.LabelFrame(
            self, padding=6,
            text="Send to many parents - each parent gets ONLY their own child's result")
        bulk.pack(fill="x", pady=(6, 0))
        ttk.Button(bulk, text="Email: ALL parents (1 click)",
                   command=self.email_all).pack(side="left", padx=4)
        ttk.Button(bulk, text="Email: SELECTED parents...",
                   command=self.email_selected).pack(side="left", padx=4)
        ttk.Button(bulk, text="WhatsApp: ALL (one by one)",
                   command=self.whatsapp_all).pack(side="left", padx=(16, 4))
        ttk.Button(bulk, text="WhatsApp: SELECTED...",
                   command=self.whatsapp_selected).pack(side="left", padx=4)

        self.tree = ttk.Treeview(self, show="headings")
        self.col_subjects = None
        self.build_columns(subjects_for(self.cls_var.get()))
        hs = ttk.Scrollbar(self, orient="horizontal", command=self.tree.xview)
        self.tree.configure(xscrollcommand=hs.set)
        self.tree.pack(fill="both", expand=True, pady=8)
        hs.pack(fill="x")
        self.tree.bind("<<TreeviewSelect>>", self.on_pick)
        self.tree.tag_configure("fail", foreground="#b00020")
        self.tree.tag_configure("incomplete", foreground="#888888")
        self.info = ttk.Label(self, text="")
        self.info.pack(anchor="w", pady=4)
        self.refresh()

    def build_columns(self, subs):
        """(Re)build the table columns for this class's subjects."""
        if subs == self.col_subjects:
            return
        self.col_subjects = list(subs)
        cols = ["rank", "roll", "name"] + [f"s{i}" for i in range(len(subs))] + \
               ["total", "percent", "grade", "cgpa", "result"]
        self.tree["columns"] = cols
        heads = {"rank": "Rank", "roll": "Roll", "name": "Name",
                 "total": "Total", "percent": "%", "grade": "Grade",
                 "cgpa": "CGPA", "result": "Result"}
        for i, sub in enumerate(subs):
            heads[f"s{i}"] = sub
        for c in cols:
            self.tree.heading(c, text=heads[c])
            w = 220 if c == "name" else (50 if c in ("rank", "roll", "total", "percent", "grade", "cgpa") else 85)
            self.tree.column(c, width=w, anchor="w" if c == "name" else "center")

    def compute(self):
        cls, exam = self.cls_var.get(), self.exam_var.get()
        students = self.db.students(cls)
        saved = self.db.get_marks(cls, exam)
        maxes = self.db.get_max(cls, exam)
        photos = self.db.photos(cls)
        subs = subjects_for(cls)
        max_list = [maxes[sub] for sub in subs]
        total_max = sum(max_list)
        out = []
        for sid, roll, name in students:
            vals, grades, points = [], [], []
            total, fail, incomplete = 0.0, False, not subs
            for sub in subs:
                mx = maxes[sub]
                t = saved.get((sid, sub))
                if t is None:
                    vals.append("")
                    grades.append("")
                    incomplete = True
                elif t == "AB":
                    vals.append("AB")
                    grades.append("AB")
                    points.append(0)
                    fail = True
                else:
                    v = float(t)
                    vals.append(t)
                    g, gp = grade_for(v, mx)
                    grades.append(g)
                    points.append(gp)
                    total += v
                    if v < mx * PASS_PERCENT / 100:
                        fail = True
            percent = total / total_max * 100 if total_max else 0.0
            cgpa = sum(points) / len(subs) if not incomplete else None
            overall = grade_for(percent)[0] if not incomplete else ""
            if incomplete:
                result = "Incomplete"
            else:
                result = "Fail" if fail else "Pass"
            out.append({"id": sid, "roll": roll, "name": name, "vals": vals, "subs": subs,
                        "photo": photos.get(sid),
                        "grades": grades, "maxes": max_list, "total_max": total_max,
                        "total": total, "percent": percent,
                        "cgpa": cgpa, "grade": overall, "result": result})
        # rank (only students with complete marks); ties share a rank
        ranked = sorted((r for r in out if r["result"] != "Incomplete"),
                        key=lambda r: -r["total"])
        prev, rank = None, 0
        for i, r in enumerate(ranked, start=1):
            if r["total"] != prev:
                rank, prev = i, r["total"]
            r["rank"] = rank
        for r in out:
            r.setdefault("rank", "")
        return out

    @staticmethod
    def shown(r):
        """Marks with grade, e.g. '72 (B1)'."""
        return [f"{v} ({g})" if v and g and g != "AB" else v
                for v, g in zip(r["vals"], r["grades"])]

    def refresh(self):
        sync_exam_combo(self.exam_cb, self.exam_var)
        self.tree.delete(*self.tree.get_children())
        self.build_columns(subjects_for(self.cls_var.get()))
        self.rows = self.compute()
        passed = failed = inc = 0
        for r in self.rows:
            tag = {"Fail": "fail", "Incomplete": "incomplete"}.get(r["result"], "")
            self.tree.insert(
                "", "end", iid=str(r["id"]), tags=(tag,),
                values=[r["rank"], r["roll"], r["name"]] + self.shown(r) +
                       [f"{r['total']:g}", f"{r['percent']:.1f}", r["grade"],
                        "" if r["cgpa"] is None else f"{r['cgpa']:.1f}", r["result"]],
            )
            passed += r["result"] == "Pass"
            failed += r["result"] == "Fail"
            inc += r["result"] == "Incomplete"
        maxes = self.db.get_max(self.cls_var.get(), self.exam_var.get())
        tmax = sum(maxes[sub] for sub in subjects_for(self.cls_var.get()))
        self.info.config(
            text=f"Students: {len(self.rows)}   Pass: {passed}   Fail: {failed}   "
                 f"Incomplete: {inc}   (Pass mark: {PASS_PERCENT}% in every subject; "
                 f"total out of {tmax:g})\n"
                 "Maximum marks: " + " | ".join(f"{sub} {maxes[sub]:g}" for sub in subjects_for(self.cls_var.get())),
            justify="left",
        )

    def export(self):
        if not self.rows:
            messagebox.showinfo("Nothing to export", "No students in this class.")
            return
        cls, exam = self.cls_var.get(), self.exam_var.get()
        path = filedialog.asksaveasfilename(
            defaultextension=".csv",
            initialfile=f"{cls}_{exam}_results.csv".replace(" ", "_"),
            filetypes=[("CSV file", "*.csv")],
        )
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow([SCHOOL_NAME])
            w.writerow([f"{cls} - {exam}"])
            w.writerow(["Rank", "Roll", "Name"] + self.rows[0]["subs"] +
                       ["Total", "Percent", "Grade", "CGPA", "Result"])
            w.writerow(["", "", "Maximum marks"] + [f"{m:g}" for m in self.rows[0]["maxes"]] +
                       [f"{self.rows[0]['total_max']:g}"])
            for r in self.rows:
                w.writerow([r["rank"], r["roll"], r["name"]] + self.shown(r) +
                           [f"{r['total']:g}", f"{r['percent']:.1f}", r["grade"],
                            "" if r["cgpa"] is None else f"{r['cgpa']:.1f}", r["result"]])
        messagebox.showinfo("Exported", f"Saved to:\n{path}")

    # ---- single student / parent sharing ----
    def on_pick(self, _):
        sel = self.tree.selection()
        if sel:
            sid = int(sel[0])
            self.phone_var.set(self.db.phones(self.cls_var.get()).get(sid, ""))
            self.email_var.set(self.db.emails(self.cls_var.get()).get(sid, ""))

    def _report_item(self, r, to):
        cls, exam = self.cls_var.get(), self.exam_var.get()
        pg = PdfPage()
        draw_report_card(pg, cls, exam, r)
        fname = re.sub(r"[^A-Za-z0-9_-]+", "_", f"{r['name']}_{exam}_report_card") + ".pdf"
        subject = f"Report card - {r['name']} ({cls}, {exam})"
        body = (f"Dear Parent,\n\nPlease find attached the {exam} report card of "
                f"{r['name']} ({cls}).\n\nRegards,\n{SCHOOL_NAME}")
        return (to, subject, body, fname, build_pdf([pg]))

    def email_one(self):
        r = self.selected_row()
        if not r:
            return
        to = self.email_var.get().strip()
        if not valid_email(to):
            messagebox.showerror("Email", "Type a valid parent email address first.")
            return
        if r["result"] == "Incomplete":
            messagebox.showerror("Marks incomplete",
                                 "Some subject marks are missing for this student. "
                                 "Enter all marks before sending.")
            return
        self.db.set_email(r["id"], to)
        email_batch(self.winfo_toplevel(), self.db, [self._report_item(r, to)])

    def _choose_rows(self, title):
        cls = self.cls_var.get()
        emails, phones = self.db.emails(cls), self.db.phones(cls)
        entries = []
        for r in self.rows:
            em = "email" if valid_email(emails.get(r["id"], "")) else "no email"
            ph = "mobile" if len(re.sub(r"\D", "", phones.get(r["id"], ""))) >= 10 else "no mobile"
            tag = "   (marks incomplete)" if r["result"] == "Incomplete" else ""
            entries.append((r["id"], f"{r['roll']}. {r['name']}   [{em}, {ph}]{tag}"))
        ids = pick_students(self.winfo_toplevel(), entries, title)
        if ids is None:
            return None
        chosen = set(ids)
        return [r for r in self.rows if r["id"] in chosen]

    def email_group(self, rows):
        if not rows:
            messagebox.showinfo("Nobody selected", "No student to send to.")
            return
        emails = self.db.emails(self.cls_var.get())
        items, no_email, incomplete = [], 0, 0
        for r in rows:
            to = emails.get(r["id"], "")
            if r["result"] == "Incomplete":
                incomplete += 1
            elif not valid_email(to):
                no_email += 1
            else:
                items.append(self._report_item(r, to))
        if not items:
            messagebox.showinfo("Nothing to send",
                                "None of these students has both a saved parent email and complete marks.")
            return
        if not messagebox.askyesno(
            "Send report cards?",
            f"Send {len(items)} report cards (each parent gets only their own child's)?\n\n"
            f"Skipped: {no_email} without a valid email, {incomplete} with incomplete marks."):
            return
        email_batch(self.winfo_toplevel(), self.db, items)

    def email_all(self):
        self.email_group(self.rows)

    def email_selected(self):
        rows = self._choose_rows("Email report cards to SELECTED parents")
        if rows is not None:
            self.email_group(rows)

    def whatsapp_group(self, rows):
        if not rows:
            messagebox.showinfo("Nobody selected", "No student to send to.")
            return
        phones = self.db.phones(self.cls_var.get())
        items, skipped = [], 0
        for r in rows:
            ph = phones.get(r["id"], "")
            if r["result"] == "Incomplete" or len(re.sub(r"\D", "", ph)) < 10:
                skipped += 1
                continue
            items.append((r["name"], ph, self.message_text(r)))
        if not items:
            messagebox.showinfo("Nothing to send",
                                "None of these students has both a parent mobile number and complete marks.")
            return
        note = f"{skipped} student(s) skipped (no mobile number or marks incomplete)." if skipped else ""
        WhatsAppQueue(self.winfo_toplevel(), items, note=note)

    def whatsapp_all(self):
        self.whatsapp_group(self.rows)

    def whatsapp_selected(self):
        rows = self._choose_rows("WhatsApp to SELECTED parents")
        if rows is not None:
            self.whatsapp_group(rows)

    def selected_row(self):
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo("Select", "Click one student in the table first.")
            return None
        sid = int(sel[0])
        return next((r for r in self.rows if r["id"] == sid), None)

    def message_text(self, r):
        cls, exam = self.cls_var.get(), self.exam_var.get()
        lines = [SCHOOL_NAME, f"{exam} Result - {cls}", "",
                 f"Student: {r['name']} (Roll {r['roll']})", ""]
        for sub, v, g, mx in zip(r["subs"], r["vals"], r["grades"], r["maxes"]):
            gtxt = f"  Grade {g}" if g and g != "AB" else ""
            lines.append(f"{sub}: {v if v else '-'} / {mx:g}{gtxt}")
        lines += ["", f"Total: {r['total']:g} / {r['total_max']:g}",
                  f"Percentage: {r['percent']:.1f}%"]
        if r["cgpa"] is not None:
            lines.append(f"Overall Grade: {r['grade']}   CGPA: {r['cgpa']:.1f}")
        if r["rank"] != "":
            lines.append(f"Rank: {r['rank']}")
        lines.append(f"Result: {r['result']}")
        return "\n".join(lines)

    def copy_message(self):
        r = self.selected_row()
        if not r:
            return
        self.clipboard_clear()
        self.clipboard_append(self.message_text(r))
        messagebox.showinfo("Copied", "Message copied. Paste it in WhatsApp or Gmail.")

    def send_whatsapp(self):
        r = self.selected_row()
        if not r:
            return
        typed = self.phone_var.get().strip()
        if typed:
            self.db.set_phone(r["id"], typed)          # remember the number
        phone = re.sub(r"\D", "", self.db.phones(self.cls_var.get()).get(r["id"], ""))
        if len(phone) == 10:
            phone = "91" + phone          # India country code
        base = f"https://wa.me/{phone}" if phone else "https://wa.me/"
        webbrowser.open(base + "?text=" + urllib.parse.quote(self.message_text(r)))
        if not phone:
            messagebox.showinfo(
                "No mobile number",
                "No parent mobile saved for this student, so WhatsApp will ask "
                "you to choose a contact. Add the number in the Students tab "
                "to skip this step.")

    def save_report_card(self):
        r = self.selected_row()
        if not r:
            return
        cls, exam = self.cls_var.get(), self.exam_var.get()
        path = filedialog.asksaveasfilename(
            defaultextension=".pdf",
            initialfile=f"{r['name']}_{exam}_report_card.pdf".replace(" ", "_"),
            filetypes=[("PDF file", "*.pdf")],
        )
        if not path:
            return
        pg = PdfPage()
        draw_report_card(pg, cls, exam, r)
        with open(path, "wb") as f:
            f.write(build_pdf([pg]))
        open_file(path)
        messagebox.showinfo(
            "PDF saved",
            f"Report card saved:\n{path}\n\nYou can now attach this PDF in "
            "WhatsApp or Gmail.")

    def save_all_pdf(self):
        if not self.rows:
            messagebox.showinfo("Nothing to save", "No students in this class.")
            return
        cls, exam = self.cls_var.get(), self.exam_var.get()
        path = filedialog.asksaveasfilename(
            defaultextension=".pdf",
            initialfile=f"{cls}_{exam}_all_report_cards.pdf".replace(" ", "_"),
            filetypes=[("PDF file", "*.pdf")],
        )
        if not path:
            return
        pages = []
        for r in self.rows:
            pg = PdfPage()
            draw_report_card(pg, cls, exam, r)
            pages.append(pg)
        with open(path, "wb") as f:
            f.write(build_pdf(pages))
        open_file(path)
        messagebox.showinfo(
            "PDF saved",
            f"{len(pages)} report cards (one page per student) saved:\n{path}\n\n"
            "Use this for printing. To send to one parent, use "
            "'Report card PDF' for that student only.")

class HPCTab(ttk.Frame):
    TEXT_FIELDS = [
        ("teacher", "Teacher's profile of the learner"),
        ("parent", "Parent's feedback"),
        ("self", "Self-assessment (child's own words)"),
        ("peer", "Peer-assessment"),
        ("goal", "My goals / what I want to improve"),
    ]

    def __init__(self, parent, db):
        super().__init__(parent, padding=10)
        self.db = db
        self.students = []        # (id, roll, name)
        self.cur_key = None       # (student_id, term) currently shown in the form
        self.dom_vars = {}

        top = ttk.Frame(self)
        top.pack(fill="x")
        ttk.Label(top, text="Class:").pack(side="left")
        self.cls_var = tk.StringVar(value=CLASSES[0])
        cb = ttk.Combobox(top, textvariable=self.cls_var, values=CLASSES,
                          state="readonly", width=12)
        cb.pack(side="left", padx=4)
        cb.bind("<<ComboboxSelected>>", lambda e: self.on_class())
        ttk.Label(top, text="Student:").pack(side="left", padx=(10, 0))
        self.student_cb = ttk.Combobox(top, state="readonly", width=32)
        self.student_cb.pack(side="left", padx=4)
        self.student_cb.bind("<<ComboboxSelected>>", lambda e: self.on_student())
        ttk.Label(top, text="Term:").pack(side="left", padx=(10, 0))
        self.term_var = tk.StringVar(value=HPC_TERMS[0])
        tcb = ttk.Combobox(top, textvariable=self.term_var, values=HPC_TERMS,
                           state="readonly", width=8)
        tcb.pack(side="left", padx=4)
        tcb.bind("<<ComboboxSelected>>", lambda e: self.on_student())

        bar = ttk.Frame(self)
        bar.pack(fill="x", pady=(6, 0))
        ttk.Label(bar, text="Parent mobile:").pack(side="left")
        self.phone_var = tk.StringVar()
        ttk.Entry(bar, textvariable=self.phone_var, width=14).pack(side="left", padx=(4, 10))
        ttk.Button(bar, text="Save HPC", command=self.save).pack(side="left")
        ttk.Button(bar, text="HPC PDF (this student)", command=self.pdf_one).pack(side="left", padx=6)
        ttk.Button(bar, text="Send to parent (WhatsApp)", command=self.send_parent).pack(side="left")
        ttk.Button(bar, text="HPC PDF - whole class (print)", command=self.pdf_all).pack(side="left")
        self.stage_lbl = ttk.Label(bar, text="")
        self.stage_lbl.pack(side="left", padx=14)

        bar2 = ttk.Frame(self)
        bar2.pack(fill="x", pady=(4, 0))
        ttk.Label(bar2, text="Parent email:").pack(side="left")
        self.email_var = tk.StringVar()
        ttk.Entry(bar2, textvariable=self.email_var, width=30).pack(side="left", padx=4)
        ttk.Button(bar2, text="Email HPC to this parent", command=self.email_one).pack(side="left", padx=6)
        ttk.Button(bar2, text="Copy this HPC to whole class", command=self.copy_to_all).pack(side="left", padx=10)

        bulk = ttk.LabelFrame(
            self, padding=6,
            text="Send to many parents - each parent gets ONLY their own child's HPC")
        bulk.pack(fill="x", pady=(6, 0))
        ttk.Button(bulk, text="Email: ALL parents (1 click)",
                   command=self.email_all).pack(side="left", padx=4)
        ttk.Button(bulk, text="Email: SELECTED parents...",
                   command=self.email_selected).pack(side="left", padx=4)
        ttk.Button(bulk, text="WhatsApp: ALL (one by one)",
                   command=self.whatsapp_all).pack(side="left", padx=(16, 4))
        ttk.Button(bulk, text="WhatsApp: SELECTED...",
                   command=self.whatsapp_selected).pack(side="left", padx=4)

        body = ttk.Frame(self)
        body.pack(fill="both", expand=True, pady=8)
        left = ttk.Frame(body)
        left.pack(side="left", fill="y", padx=(0, 12))
        right = ttk.Frame(body)
        right.pack(side="left", fill="both", expand=True)

        self.domain_box = ttk.LabelFrame(left, text="Learning progress by domain", padding=8)
        self.domain_box.pack(fill="x")

        other = ttk.LabelFrame(left, text="Attendance and About Me", padding=8)
        other.pack(fill="x", pady=(8, 0))
        self.vars = {k: tk.StringVar() for k in
                     ("att_present", "att_total", "height", "weight", "fav")}
        rows = [("Days present", "att_present"), ("Total working days", "att_total"),
                ("Height (cm)", "height"), ("Weight (kg)", "weight"),
                ("Favourites", "fav")]
        for r, (label, key) in enumerate(rows):
            ttk.Label(other, text=label).grid(row=r, column=0, sticky="w", pady=2)
            ttk.Entry(other, textvariable=self.vars[key], width=18).grid(row=r, column=1, padx=6)
        ttk.Label(other, text="(Height, weight, favourites are printed\nfor Nursery to Std 2 only)",
                  foreground="#666666").grid(row=len(rows), column=0, columnspan=2, sticky="w", pady=(4, 0))

        self.texts = {}
        for key, label in self.TEXT_FIELDS:
            ttk.Label(right, text=f"{label}  (max {HPC_TEXT_LIMIT} characters)").pack(anchor="w")
            t = tk.Text(right, height=3, wrap="word", font=("Segoe UI", 10))
            t.pack(fill="x", pady=(0, 6))
            t.bind("<KeyRelease>", self.clip)
            self.texts[key] = t

        self.build_domains()
        self.load_students()

    # ---- helpers ----
    @staticmethod
    def clip(event):
        t = event.widget
        if len(t.get("1.0", "end-1c")) > HPC_TEXT_LIMIT:
            t.delete(f"1.0+{HPC_TEXT_LIMIT}c", "end")

    def build_domains(self):
        for w in self.domain_box.winfo_children():
            w.destroy()
        self.dom_vars = {}
        cls = self.cls_var.get()
        self.stage_lbl.config(text=f"Stage: {stage_of(cls)}")
        for r, d in enumerate(hpc_domains(cls)):
            ttk.Label(self.domain_box, text=d, wraplength=230, justify="left").grid(
                row=r, column=0, sticky="w", pady=3)
            v = tk.StringVar()
            ttk.Combobox(self.domain_box, textvariable=v, values=[""] + HPC_LEVELS,
                         state="readonly", width=12).grid(row=r, column=1, padx=6)
            self.dom_vars[d] = v

    def current_student(self):
        i = self.student_cb.current()
        return self.students[i] if 0 <= i < len(self.students) else None

    def collect(self):
        data = {"dom:" + d: v.get() for d, v in self.dom_vars.items()}
        for k, v in self.vars.items():
            data[k] = v.get().strip()
        for k, t in self.texts.items():
            data[k] = t.get("1.0", "end-1c").strip()
        return data

    def autosave(self):
        """Save what is on screen for the student/term it was loaded for."""
        if not self.cur_key:
            return
        sid, term = self.cur_key
        try:
            self.db.save_hpc(sid, term, self.collect())
            self.db.set_phone(sid, self.phone_var.get().strip())
            self.db.set_email(sid, self.email_var.get().strip())
        except sqlite3.IntegrityError:
            pass                      # student was deleted meanwhile

    def load_form(self):
        st = self.current_student()
        term = self.term_var.get()
        for v in self.dom_vars.values():
            v.set("")
        for v in self.vars.values():
            v.set("")
        for t in self.texts.values():
            t.delete("1.0", "end")
        self.phone_var.set("")
        self.email_var.set("")
        if not st:
            self.cur_key = None
            return
        self.phone_var.set(self.db.phones(self.cls_var.get()).get(st[0], ""))
        self.email_var.set(self.db.emails(self.cls_var.get()).get(st[0], ""))
        self.cur_key = (st[0], term)
        data = self.db.get_hpc(st[0], term)
        for d, v in self.dom_vars.items():
            v.set(data.get("dom:" + d, ""))
        for k, v in self.vars.items():
            v.set(data.get(k, ""))
        for k, t in self.texts.items():
            t.insert("1.0", data.get(k, ""))

    def load_students(self, keep_id=None):
        self.students = self.db.students(self.cls_var.get())
        self.student_cb["values"] = [f"{roll}. {name}" for _, roll, name in self.students]
        idx = 0
        if keep_id is not None:
            for i, st in enumerate(self.students):
                if st[0] == keep_id:
                    idx = i
        if self.students:
            self.student_cb.current(idx)
        else:
            self.student_cb.set("")
        self.load_form()

    # ---- events ----
    def refresh(self):
        self.autosave()
        st = self.current_student()
        self.load_students(st[0] if st else None)

    def on_class(self):
        self.autosave()
        self.build_domains()
        self.load_students()

    def on_student(self):
        self.autosave()
        self.load_form()

    def save(self):
        if not self.current_student():
            messagebox.showinfo("No student", "Add students in the Students tab first.")
            return
        self.autosave()
        messagebox.showinfo("Saved", "HPC details saved.")

    def copy_to_all(self):
        st = self.current_student()
        if not st:
            messagebox.showinfo("No student", "Select a student first.")
            return
        others = [x for x in self.students if x[0] != st[0]]
        if not others:
            messagebox.showinfo("Only one student", "There are no other students in this class.")
            return
        term = self.term_var.get()
        if not messagebox.askyesno(
            "Copy to whole class?",
            f"Copy ALL HPC details of {st[2]} (roll {st[1]}) for {term} to the other "
            f"{len(others)} students in {self.cls_var.get()}?\n\n"
            "Their existing HPC details for this term will be REPLACED. "
            "You can edit each student afterwards."):
            return
        self.autosave()
        data = self.db.get_hpc(st[0], term)
        for o in others:
            self.db.clear_hpc(o[0], term)
            self.db.save_hpc(o[0], term, data)
        messagebox.showinfo("Copied", f"HPC copied to {len(others)} students.")

    # ---- PDF ----
    def _pages_for(self, st):
        return make_hpc_pages(self.db, self.cls_var.get(), self.term_var.get(),
                              st[0], st[1], st[2])

    def pdf_one(self):
        st = self.current_student()
        if not st:
            messagebox.showinfo("No student", "Select a student first.")
            return
        self.autosave()
        cls, term = self.cls_var.get(), self.term_var.get()
        path = filedialog.asksaveasfilename(
            defaultextension=".pdf",
            initialfile=f"{st[2]}_{term}_HPC.pdf".replace(" ", "_"),
            filetypes=[("PDF file", "*.pdf")])
        if not path:
            return
        with open(path, "wb") as f:
            f.write(build_pdf(self._pages_for(st)))
        open_file(path)
        messagebox.showinfo("PDF saved", f"HPC saved:\n{path}\n\nYou can attach this PDF in WhatsApp or Gmail.")

    def _hpc_item(self, st, to):
        cls, term = self.cls_var.get(), self.term_var.get()
        fname = re.sub(r"[^A-Za-z0-9_-]+", "_", f"{st[2]}_{term}_HPC") + ".pdf"
        subject = f"Holistic Progress Card - {st[2]} ({cls}, {term})"
        body = (f"Dear Parent,\n\nPlease find attached the Holistic Progress Card of "
                f"{st[2]} ({cls}, {term}).\n\nRegards,\n{SCHOOL_NAME}")
        return (to, subject, body, fname, build_pdf(self._pages_for(st)))

    def email_one(self):
        st = self.current_student()
        if not st:
            messagebox.showinfo("No student", "Select a student first.")
            return
        to = self.email_var.get().strip()
        if not valid_email(to):
            messagebox.showerror("Email", "Type a valid parent email address first.")
            return
        self.autosave()
        email_batch(self.winfo_toplevel(), self.db, [self._hpc_item(st, to)])

    def _choose_students(self, title):
        cls = self.cls_var.get()
        emails, phones = self.db.emails(cls), self.db.phones(cls)
        entries = []
        for st in self.students:
            em = "email" if valid_email(emails.get(st[0], "")) else "no email"
            ph = "mobile" if len(re.sub(r"\D", "", phones.get(st[0], ""))) >= 10 else "no mobile"
            entries.append((st[0], f"{st[1]}. {st[2]}   [{em}, {ph}]"))
        ids = pick_students(self.winfo_toplevel(), entries, title)
        if ids is None:
            return None
        chosen = set(ids)
        return [st for st in self.students if st[0] in chosen]

    def email_group(self, students):
        if not students:
            messagebox.showinfo("Nobody selected", "No student to send to.")
            return
        self.autosave()
        emails = self.db.emails(self.cls_var.get())
        items = [self._hpc_item(st, emails[st[0]]) for st in students
                 if valid_email(emails.get(st[0], ""))]
        skipped = len(students) - len(items)
        if not items:
            messagebox.showinfo("Nothing to send", "None of these students has a saved parent email.")
            return
        if not messagebox.askyesno(
            "Send HPC?",
            f"Send {len(items)} HPC PDFs (each parent gets only their own child's)?\n\n"
            f"Skipped: {skipped} without a valid email."):
            return
        email_batch(self.winfo_toplevel(), self.db, items)

    def email_all(self):
        self.email_group(self.students)

    def email_selected(self):
        sts = self._choose_students("Email HPC to SELECTED parents")
        if sts is not None:
            self.email_group(sts)

    def whatsapp_group(self, students):
        if not students:
            messagebox.showinfo("Nobody selected", "No student to send to.")
            return
        self.autosave()
        cls, term = self.cls_var.get(), self.term_var.get()
        phones = self.db.phones(cls)
        folder = Path(DB_FILE).parent / "HPC_PDFs"
        folder.mkdir(exist_ok=True)
        items, skipped = [], 0
        for st in students:
            ph = phones.get(st[0], "")
            if len(re.sub(r"\D", "", ph)) < 10:
                skipped += 1
                continue
            fname = re.sub(r"[^A-Za-z0-9_-]+", "_", f"{cls}_{st[1]}_{st[2]}_{term}_HPC") + ".pdf"
            with open(folder / fname, "wb") as f:
                f.write(build_pdf(self._pages_for(st)))
            text = (f"Dear Parent, please find attached the Holistic Progress Card of "
                    f"{st[2]} ({cls}, {term}) from {SCHOOL_NAME}.")
            items.append((f"{st[2]}  -  attach: {fname}", ph, text))
        if not items:
            messagebox.showinfo("Nothing to send", "None of these students has a parent mobile number.")
            return
        note = f"{skipped} student(s) skipped (no mobile number)." if skipped else ""
        WhatsAppQueue(self.winfo_toplevel(), items, note=note, folder=folder)

    def whatsapp_all(self):
        self.whatsapp_group(self.students)

    def whatsapp_selected(self):
        sts = self._choose_students("WhatsApp HPC to SELECTED parents")
        if sts is not None:
            self.whatsapp_group(sts)

    def send_parent(self):
        st = self.current_student()
        if not st:
            messagebox.showinfo("No student", "Select a student first.")
            return
        self.autosave()
        cls, term = self.cls_var.get(), self.term_var.get()
        folder = Path(DB_FILE).parent / "HPC_PDFs"
        folder.mkdir(exist_ok=True)
        safe = re.sub(r"[^A-Za-z0-9_-]+", "_", f"{cls}_{st[1]}_{st[2]}_{term}_HPC")
        path = folder / (safe + ".pdf")
        with open(path, "wb") as f:
            f.write(build_pdf(self._pages_for(st)))
        phone = self.phone_var.get().strip()
        text = (f"Dear Parent, please find attached the Holistic Progress Card of "
                f"{st[2]} ({cls}, {term}) from {SCHOOL_NAME}.")
        webbrowser.open(whatsapp_url(phone, text))
        reveal_file(str(path))
        extra = "" if phone else ("\n\nNo parent mobile number was entered, so "
                                   "WhatsApp will ask you to choose the contact.")
        messagebox.showinfo(
            "Last step: attach the PDF",
            "WhatsApp has opened with the message, and the PDF is shown in its folder.\n\n"
            "In WhatsApp click the paperclip (attach) > Document and choose this PDF "
            "(or drag it into the chat), then press Send.\n\n"
            f"PDF: {path}" + extra)

    def pdf_all(self):
        if not self.students:
            messagebox.showinfo("Nothing to save", "No students in this class.")
            return
        self.autosave()
        cls, term = self.cls_var.get(), self.term_var.get()
        path = filedialog.asksaveasfilename(
            defaultextension=".pdf",
            initialfile=f"{cls}_{term}_all_HPC.pdf".replace(" ", "_"),
            filetypes=[("PDF file", "*.pdf")])
        if not path:
            return
        pages = []
        for st in self.students:
            pages += self._pages_for(st)
        with open(path, "wb") as f:
            f.write(build_pdf(pages))
        open_file(path)
        messagebox.showinfo(
            "PDF saved",
            f"HPC of {len(self.students)} students (2 pages each) saved:\n{path}\n\n"
            "This file has every student's details. Use it for printing, "
            "not for sending to one parent.")


class ExamsTab(ttk.Frame):
    """Admin only: add, rename, delete and reorder the exam names."""

    def __init__(self, parent, db):
        super().__init__(parent, padding=14)
        self.db = db
        ttk.Label(self, wraplength=700, justify="left", text=(
            "These are the exams that appear in Enter Marks, Results and HPC. "
            "Add as many as you need (for example Unit Test 3, Half Yearly, Prelims). "
            "The order here is the order shown in the HPC marks table.")).pack(anchor="w")
        body = ttk.Frame(self)
        body.pack(fill="x", pady=10)
        self.listbox = tk.Listbox(body, height=12, width=34, exportselection=False, font=("Segoe UI", 11))
        self.listbox.pack(side="left")
        self.listbox.bind("<<ListboxSelect>>", self.on_select)
        side = ttk.Frame(body)
        side.pack(side="left", padx=16, anchor="n")
        self.name_var = tk.StringVar()
        ttk.Label(side, text="Exam name").pack(anchor="w")
        e = ttk.Entry(side, textvariable=self.name_var, width=30)
        e.pack(anchor="w", pady=(0, 8))
        e.bind("<Return>", lambda ev: self.add())
        for text, cmd in (("Add new exam", self.add), ("Rename selected", self.rename),
                          ("Delete selected", self.delete), ("Move up", lambda: self.move(-1)),
                          ("Move down", lambda: self.move(1))):
            ttk.Button(side, text=text, command=cmd, width=22).pack(anchor="w", pady=2)
        self.refresh()

    def refresh(self):
        self.listbox.delete(0, "end")
        for x in EXAMS:
            self.listbox.insert("end", x)

    def selected(self):
        sel = self.listbox.curselection()
        return EXAMS[sel[0]] if sel else None

    def on_select(self, _):
        x = self.selected()
        if x:
            self.name_var.set(x)

    def _valid_name(self, name, ignore=None):
        if not name:
            messagebox.showerror("Exam name", "Type the exam name first.")
            return False
        if len(name) > 30:
            messagebox.showerror("Exam name", "Keep the name within 30 characters.")
            return False
        if any(x.lower() == name.lower() and x != ignore for x in EXAMS):
            messagebox.showerror("Exam name", "This exam already exists.")
            return False
        return True

    def _save(self, names, select=None):
        self.db.set_exams(names)
        EXAMS[:] = names
        self.refresh()
        if select in EXAMS:
            i = EXAMS.index(select)
            self.listbox.selection_set(i)
            self.listbox.see(i)

    def add(self):
        name = self.name_var.get().strip()
        if self._valid_name(name):
            self._save(EXAMS + [name], name)
            self.name_var.set("")

    def rename(self):
        old = self.selected()
        if not old:
            messagebox.showinfo("Select", "Click an exam in the list first.")
            return
        new = self.name_var.get().strip()
        if new == old or not self._valid_name(new, ignore=old):
            return
        self.db.rename_exam(old, new)          # marks and maximum marks follow the new name
        self._save([new if x == old else x for x in EXAMS], new)

    def delete(self):
        x = self.selected()
        if not x:
            messagebox.showinfo("Select", "Click an exam in the list first.")
            return
        if len(EXAMS) <= 1:
            messagebox.showerror("Keep one", "At least one exam must remain.")
            return
        n = self.db.exam_mark_count(x)
        warn = (f"\n\n{n} saved marks entries for '{x}' will be DELETED permanently."
                if n else "")
        if messagebox.askyesno("Delete exam", f"Delete the exam '{x}'?{warn}"):
            self.db.delete_exam_data(x)
            self._save([y for y in EXAMS if y != x])
            self.name_var.set("")

    def move(self, step):
        x = self.selected()
        if not x:
            return
        i = EXAMS.index(x)
        j = i + step
        if 0 <= j < len(EXAMS):
            names = list(EXAMS)
            names[i], names[j] = names[j], names[i]
            self._save(names, x)


# ----------------------------------------------------------------------
# Phone sync: setup file (desktop -> phone) and marks file (phone -> desktop)
# ----------------------------------------------------------------------
def build_phone_setup(db, username=None):
    """Dictionary for the phone page. username=None -> everything (admin);
    otherwise only that teacher's classes and subjects."""
    allowed = None
    label = "Admin"
    if username:
        allowed = db.get_assign(username)
        label = username
    classes = {}
    marks, maxes = {}, {}
    for cls in CLASSES:
        subs = [x for x in subjects_for(cls) if allowed is None or (cls, x) in allowed]
        if not subs:
            continue
        studs = db.students(cls)
        classes[cls] = {"subjects": subs, "students": [{"roll": r, "name": n} for _, r, n in studs]}
        roll_of = {sid: r for sid, r, _ in studs}
        maxes[cls], marks[cls] = {}, {}
        for exam in EXAMS:
            mx = db.get_max(cls, exam)
            maxes[cls][exam] = {x: mx[x] for x in subs}
            saved = db.get_marks(cls, exam)
            marks[cls][exam] = {}
            for (sid, sub), val in saved.items():
                if sub in subs and sid in roll_of:
                    marks[cls][exam].setdefault(sub, {})[str(roll_of[sid])] = val
    return {"type": "marks_setup", "version": 1, "school": SCHOOL_NAME, "teacher": label,
            "created": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "exams": list(EXAMS), "classes": classes, "max": maxes, "marks": marks}


def read_phone_marks(db, data, allowed=None):
    """Check a marks file from the phone.
    Returns (entries, maxes, problems, counts):
      entries = [(student_id, exam, subject, text)], maxes = {(cls, exam): {subject: max}}"""
    problems, entries, maxes, per_block = [], [], {}, []
    if not isinstance(data, dict) or data.get("type") != "marks_entry":
        raise ValueError("This is not a marks file made by the phone page.")
    for b in data.get("entries", []):
        try:
            cls, exam, sub = b["class"], b["exam"], b["subject"]
            mx = float(b["max"])
            cells = dict(b.get("marks", {}))
        except (KeyError, TypeError, ValueError):
            problems.append("A block in the file is damaged and was skipped.")
            continue
        where = f"{cls} / {exam} / {sub}"
        if cls not in CLASSES or exam not in EXAMS or sub not in subjects_for(cls):
            problems.append(f"{where}: class, exam or subject does not exist here - skipped.")
            continue
        if allowed is not None and (cls, sub) not in allowed:
            problems.append(f"{where}: not allowed for this teacher - skipped.")
            continue
        if not (0 < mx <= 1000):
            problems.append(f"{where}: maximum marks invalid - skipped.")
            continue
        by_roll = {r: sid for sid, r, _ in db.students(cls)}
        good = 0
        for roll, text in cells.items():
            try:
                sid = by_roll[int(roll)]
                t, _ = parse_marks(str(text), mx)
            except (KeyError, ValueError):
                problems.append(f"{where}: roll {roll} = '{text}' skipped (unknown roll or invalid marks).")
                continue
            if t == "":
                continue
            entries.append((sid, exam, sub, t))
            good += 1
        maxes.setdefault((cls, exam), {})[sub] = mx
        per_block.append((where, good))
    return entries, maxes, problems, per_block


class PhoneTab(ttk.Frame):
    """Admin only: send class lists to teachers' phones, and bring their marks back."""

    def __init__(self, parent, db):
        super().__init__(parent, padding=14)
        self.db = db
        a = ttk.LabelFrame(self, text="Step 1 - Make the setup file for a phone", padding=10)
        a.pack(fill="x")
        ttk.Label(a, wraplength=860, justify="left", text=(
            "The setup file holds class lists, subjects, exams and maximum marks (and marks already entered). "
            "Send it to the teacher's phone (WhatsApp / Drive / pen drive) and open it in the phone page. "
            "Choose a teacher to give only that teacher's classes and subjects.")).pack(anchor="w")
        row = ttk.Frame(a)
        row.pack(anchor="w", pady=(8, 0))
        ttk.Label(row, text="For:").pack(side="left")
        self.who = tk.StringVar(value="Everything (Admin)")
        self.cb = ttk.Combobox(row, textvariable=self.who, state="readonly", width=34)
        self.cb.pack(side="left", padx=6)
        ttk.Button(row, text="Save setup file...", command=self.export_setup).pack(side="left", padx=8)
        b = ttk.LabelFrame(self, text="Step 2 - Bring the marks back from a phone", padding=10)
        b.pack(fill="x", pady=(14, 0))
        ttk.Label(b, wraplength=860, justify="left", text=(
            "The teacher exports a marks file from the phone page and sends it to you. "
            "Choose it here: you see a summary first, and nothing is saved until you confirm. "
            "Blank boxes on the phone never erase marks already saved here.")).pack(anchor="w")
        ttk.Button(b, text="Import marks file from phone...", command=self.import_marks).pack(anchor="w", pady=(8, 0))
        self.refresh()

    def refresh(self):
        users = [f"{u}  ({n or '-'})" for u, n, r in self.db.list_users() if r != "admin"]
        self.cb["values"] = ["Everything (Admin)"] + users
        if self.who.get() not in self.cb["values"]:
            self.who.set("Everything (Admin)")

    def _user(self):
        v = self.who.get()
        return None if v.startswith("Everything") else v.split("  ")[0]

    def export_setup(self):
        user = self._user()
        data = build_phone_setup(self.db, user)
        if not data["classes"]:
            messagebox.showinfo("Nothing to send", "This teacher has no classes/subjects yet (Teachers tab).")
            return
        path = filedialog.asksaveasfilename(
            defaultextension=".json", initialfile=f"phone_setup_{user or 'admin'}.json",
            filetypes=[("Phone setup file", "*.json")])
        if not path:
            return
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        reveal_file(path)
        messagebox.showinfo("Saved", f"Setup file saved:\n{path}\n\nSend this file to the teacher's phone.")

    def import_marks(self):
        path = filedialog.askopenfilename(title="Marks file from phone",
                                          filetypes=[("Marks file", "*.json"), ("All files", "*.*")])
        if not path:
            return
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            entries, maxes, problems, blocks = read_phone_marks(self.db, data)
        except (OSError, ValueError) as e:
            messagebox.showerror("Cannot read file", str(e) or "This file could not be read.")
            return
        if not entries:
            messagebox.showinfo("Nothing to import", "The file has no valid marks.\n\n" + "\n".join(problems[:10]))
            return
        who = data.get("teacher", "?")
        txt = (f"From: {who}   (file made {data.get('created', '?')})\n"
               f"{len(entries)} marks entries:\n" +
               "\n".join(f"  {w}: {n}" for w, n in blocks[:15]) +
               (f"\n  ... and {len(blocks) - 15} more" if len(blocks) > 15 else ""))
        if problems:
            txt += f"\n\n{len(problems)} problem(s) (those cells are skipped):\n" + "\n".join(problems[:6])
        txt += "\n\nSave these marks now? Existing marks for the same boxes will be replaced."
        if not messagebox.askyesno("Import marks", txt):
            return
        for (cls, exam), m in maxes.items():
            self.db.set_max(cls, exam, m)
        by_exam = {}
        for sid, exam, sub, t in entries:
            by_exam.setdefault(exam, []).append((sid, sub, t))
        for exam, ents in by_exam.items():
            self.db.save_marks(exam, ents)
        messagebox.showinfo("Done", f"{len(entries)} marks saved.")


class SignaturesTab(ttk.Frame):
    """Admin only: Principal's signature (whole school) and each class teacher's signature + name."""

    def __init__(self, parent, db):
        super().__init__(parent, padding=14)
        self.db = db
        ttk.Label(self, wraplength=900, justify="left", text=(
            "Add the signature pictures (a clear photo or scan of the signature on white paper, JPG or PNG). "
            "They are printed above the 'Principal' and 'Class Teacher' lines on every report card and HPC. "
            "The name (optional) is printed under the line. Both are optional.")).pack(anchor="w")
        self.widgets = {}
        self.principal = self._block("Principal (same for the whole school)", "Principal's name",
                                     "principal", "principal_name")
        top = ttk.Frame(self)
        top.pack(fill="x", pady=(12, 0))
        self.cls_var = tk.StringVar(value=CLASSES[1])
        ttk.Label(top, text="Class teacher of:").pack(side="left")
        cb = ttk.Combobox(top, textvariable=self.cls_var, values=CLASSES, state="readonly", width=14)
        cb.pack(side="left", padx=6)
        cb.bind("<<ComboboxSelected>>", lambda e: self.show_all())
        self.teacher = self._block("Class teacher", "Class teacher's name", None, None)
        self.show_all()

    def _block(self, title, name_label, pic_key, name_key):
        box = ttk.LabelFrame(self, text=title, padding=10)
        box.pack(fill="x", pady=(8, 0))
        w = {"pic_key": pic_key, "name_key": name_key}
        w["img"] = tk.Label(box, bg="white", relief="solid", bd=1, width=34, height=5, text="No signature", fg="#777777")
        w["img"].pack(side="left")
        w["ref"] = None
        side = ttk.Frame(box)
        side.pack(side="left", padx=14)
        ttk.Label(side, text=name_label + " (optional)").pack(anchor="w")
        w["name"] = tk.StringVar()
        ttk.Entry(side, textvariable=w["name"], width=34).pack(anchor="w", pady=(0, 6))
        row = ttk.Frame(side)
        row.pack(anchor="w")
        ttk.Button(row, text="Save name", command=lambda: self.save_name(w)).pack(side="left", padx=(0, 6))
        ttk.Button(row, text="Add / change signature...", command=lambda: self.choose(w)).pack(side="left", padx=(0, 6))
        ttk.Button(row, text="Remove signature", command=lambda: self.remove(w)).pack(side="left")
        return w

    def _keys(self, w):
        if w["pic_key"]:
            return w["pic_key"], w["name_key"]
        c = self.cls_var.get()
        return f"teacher:{c}", f"teacher_name:{c}"

    def show(self, w):
        pk, nk = self._keys(w)
        w["name"].set(SIGNATURES.get(nk, ""))
        pic = SIGNATURES.get(pk)
        img = photo_for_tk(pic, 230, 80) if pic else None
        w["ref"] = img
        if img is not None:
            w["img"].config(image=img, text="", width=230, height=80)
        else:
            w["img"].config(image="", width=34, height=5,
                            text="No signature" if not pic else "Signature saved\n(preview needs Pillow)")

    def show_all(self):
        self.show(self.principal)
        self.show(self.teacher)

    def refresh(self):
        self.show_all()

    def save_name(self, w):
        pk, nk = self._keys(w)
        name = w["name"].get().strip()[:34]
        self.db.set_signature(nk, name)
        if name:
            SIGNATURES[nk] = name
        else:
            SIGNATURES.pop(nk, None)
        messagebox.showinfo("Saved", "Name saved." if name else "Name removed.")

    def choose(self, w):
        pk, nk = self._keys(w)
        path = filedialog.askopenfilename(
            title="Choose the signature picture",
            filetypes=[("Pictures", "*.jpg *.jpeg *.png *.bmp *.gif *.webp"), ("All files", "*.*")])
        if not path:
            return
        try:
            jpeg = prepare_signature(path)
        except ValueError as e:
            messagebox.showerror("Signature", str(e))
            return
        self.db.set_signature(pk, jpeg)
        SIGNATURES[pk] = jpeg
        self.show(w)

    def remove(self, w):
        pk, nk = self._keys(w)
        if pk not in SIGNATURES:
            messagebox.showinfo("Signature", "No signature is saved here.")
            return
        if messagebox.askyesno("Remove", "Remove this signature?"):
            self.db.set_signature(pk, None)
            SIGNATURES.pop(pk, None)
            self.show(w)


class SubjectsTab(ttk.Frame):
    """Admin only: add, rename, delete and reorder subjects, and choose which classes take each."""
    MAX_SUBJECTS = 15

    def __init__(self, parent, db):
        super().__init__(parent, padding=14)
        self.db = db
        ttk.Label(self, wraplength=900, justify="left", text=(
            "These are the subjects used in Enter Marks, Results, report cards, HPC and Teachers. "
            "Add / rename / delete / reorder them here. If a subject is taken only by some classes "
            "(for example Computer only from Standard 3), select it and tick those classes.")).pack(anchor="w")
        body = ttk.Frame(self)
        body.pack(fill="x", pady=10)
        self.listbox = tk.Listbox(body, height=14, width=30, exportselection=False, font=("Segoe UI", 11))
        self.listbox.pack(side="left", anchor="n")
        self.listbox.bind("<<ListboxSelect>>", self.on_select)
        side = ttk.Frame(body)
        side.pack(side="left", padx=16, anchor="n")
        self.name_var = tk.StringVar()
        ttk.Label(side, text="Subject name").pack(anchor="w")
        e = ttk.Entry(side, textvariable=self.name_var, width=30)
        e.pack(anchor="w", pady=(0, 8))
        e.bind("<Return>", lambda ev: self.add())
        for text, cmd in (("Add new subject", self.add), ("Rename selected", self.rename),
                          ("Delete selected", self.delete), ("Move up", lambda: self.move(-1)),
                          ("Move down", lambda: self.move(1))):
            ttk.Button(side, text=text, command=cmd, width=22).pack(anchor="w", pady=2)

        box = ttk.LabelFrame(body, text="Classes that take the selected subject", padding=8)
        box.pack(side="left", anchor="n", padx=16)
        self.class_vars = {}
        for i, c in enumerate(CLASSES):
            v = tk.BooleanVar(value=True)
            self.class_vars[c] = v
            ttk.Checkbutton(box, text=c, variable=v).grid(row=i % 7, column=i // 7, sticky="w", padx=6)
        row = ttk.Frame(box)
        row.grid(row=8, column=0, columnspan=2, pady=(8, 0), sticky="w")
        ttk.Button(row, text="All", width=6, command=lambda: self.tick_all(True)).pack(side="left", padx=2)
        ttk.Button(row, text="None", width=6, command=lambda: self.tick_all(False)).pack(side="left", padx=2)
        ttk.Button(row, text="Save classes", command=self.save_classes).pack(side="left", padx=8)
        self.refresh()

    def refresh(self):
        keep = self.selected()
        self.listbox.delete(0, "end")
        for x in SUBJECTS:
            limited = x in SUBJECT_CLASSES
            self.listbox.insert("end", x + ("   (some classes)" if limited else ""))
        if keep in SUBJECTS:
            self.listbox.selection_set(SUBJECTS.index(keep))
        self.on_select(None)

    def selected(self):
        sel = self.listbox.curselection()
        return SUBJECTS[sel[0]] if sel and sel[0] < len(SUBJECTS) else None

    def on_select(self, _):
        x = self.selected()
        if x:
            self.name_var.set(x)
            for c, v in self.class_vars.items():
                v.set(x not in SUBJECT_CLASSES or c in SUBJECT_CLASSES[x])

    def tick_all(self, value):
        for v in self.class_vars.values():
            v.set(value)

    def _valid_name(self, name, ignore=None):
        if not name:
            messagebox.showerror("Subject name", "Type the subject name first.")
            return False
        if len(name) > 25:
            messagebox.showerror("Subject name", "Keep the name within 25 characters.")
            return False
        if any(x.lower() == name.lower() and x != ignore for x in SUBJECTS):
            messagebox.showerror("Subject name", "This subject already exists.")
            return False
        return True

    def _save(self, names, select=None):
        self.db.set_subjects(names)
        SUBJECTS[:] = names
        self.refresh()
        if select in SUBJECTS:
            i = SUBJECTS.index(select)
            self.listbox.selection_clear(0, "end")
            self.listbox.selection_set(i)
            self.listbox.see(i)
            self.on_select(None)

    def _save_classes_map(self):
        self.db.set_subject_classes(SUBJECT_CLASSES)

    def add(self):
        name = self.name_var.get().strip()
        if not self._valid_name(name):
            return
        if len(SUBJECTS) >= self.MAX_SUBJECTS:
            messagebox.showerror("Too many", f"Up to {self.MAX_SUBJECTS} subjects fit on the report card.")
            return
        self._save(SUBJECTS + [name], name)

    def rename(self):
        old = self.selected()
        if not old:
            messagebox.showinfo("Select", "Click a subject in the list first.")
            return
        new = self.name_var.get().strip()
        if new == old or not self._valid_name(new, ignore=old):
            return
        self.db.rename_subject(old, new)     # marks, maximum marks and teacher assignments follow
        if old in SUBJECT_CLASSES:
            SUBJECT_CLASSES[new] = SUBJECT_CLASSES.pop(old)
            self._save_classes_map()
        self._save([new if x == old else x for x in SUBJECTS], new)

    def delete(self):
        x = self.selected()
        if not x:
            messagebox.showinfo("Select", "Click a subject in the list first.")
            return
        if len(SUBJECTS) <= 1:
            messagebox.showerror("Keep one", "At least one subject must remain.")
            return
        n = self.db.subject_mark_count(x)
        warn = (f"\n\n{n} saved marks entries for '{x}' will be DELETED permanently."
                if n else "")
        if messagebox.askyesno("Delete subject", f"Delete the subject '{x}'?{warn}"):
            self.db.delete_subject_data(x)
            if x in SUBJECT_CLASSES:
                del SUBJECT_CLASSES[x]
                self._save_classes_map()
            self._save([y for y in SUBJECTS if y != x])
            self.name_var.set("")

    def move(self, step):
        x = self.selected()
        if not x:
            return
        i = SUBJECTS.index(x)
        j = i + step
        if 0 <= j < len(SUBJECTS):
            names = list(SUBJECTS)
            names[i], names[j] = names[j], names[i]
            self._save(names, x)

    def save_classes(self):
        x = self.selected()
        if not x:
            messagebox.showinfo("Select", "Click a subject in the list first.")
            return
        chosen = [c for c in CLASSES if self.class_vars[c].get()]
        if not chosen:
            messagebox.showerror("Classes", "Tick at least one class (or delete the subject).")
            return
        if len(chosen) == len(CLASSES):
            SUBJECT_CLASSES.pop(x, None)
        else:
            SUBJECT_CLASSES[x] = chosen
        self._save_classes_map()
        self._save(list(SUBJECTS), x)
        messagebox.showinfo("Saved", f"'{x}' is now taken by {len(chosen)} class(es).\n"
                            "Marks already entered for other classes are kept but not counted.")


class TeachersTab(ttk.Frame):
    """Admin only: create teacher logins and choose their classes and subjects."""

    def __init__(self, parent, db, me):
        super().__init__(parent, padding=10)
        self.db = db
        self.me = me                    # username of the logged-in admin
        self.selected = None

        left = ttk.Frame(self)
        left.pack(side="left", fill="both", expand=True, padx=(0, 12))
        ttk.Label(left, wraplength=480, justify="left", text=(
            "Principal/Admin sees everything. A Teacher sees only Enter Marks, "
            "and only for the classes and subjects given on the right.")).pack(anchor="w")
        self.tree = ttk.Treeview(left, columns=("user", "name", "role"),
                                 show="headings", height=9)
        for c, t, w in (("user", "Username", 110), ("name", "Full name", 220), ("role", "Role", 80)):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w)
        self.tree.pack(fill="x", pady=6)
        self.tree.bind("<<TreeviewSelect>>", self.on_select)

        form = ttk.LabelFrame(left, text="Add / edit user", padding=8)
        form.pack(fill="x")
        self.user_var, self.name_var = tk.StringVar(), tk.StringVar()
        self.role_var, self.pw_var = tk.StringVar(value="teacher"), tk.StringVar()
        ttk.Label(form, text="Username").grid(row=0, column=0, sticky="w", pady=2)
        self.user_entry = ttk.Entry(form, textvariable=self.user_var, width=20)
        self.user_entry.grid(row=0, column=1, padx=6)
        ttk.Label(form, text="Full name").grid(row=1, column=0, sticky="w", pady=2)
        ttk.Entry(form, textvariable=self.name_var, width=28).grid(row=1, column=1, padx=6)
        ttk.Label(form, text="Role").grid(row=2, column=0, sticky="w", pady=2)
        ttk.Combobox(form, textvariable=self.role_var, values=["teacher", "admin"],
                     state="readonly", width=12).grid(row=2, column=1, padx=6, sticky="w")
        ttk.Label(form, text="Password").grid(row=3, column=0, sticky="w", pady=2)
        ttk.Entry(form, textvariable=self.pw_var, width=20, show="*").grid(row=3, column=1, padx=6, sticky="w")
        btns = ttk.Frame(form)
        btns.grid(row=4, column=0, columnspan=2, pady=(8, 0), sticky="w")
        ttk.Button(btns, text="Add user", command=self.add_user).pack(side="left", padx=2)
        ttk.Button(btns, text="Save name/role", command=self.save_user).pack(side="left", padx=2)
        ttk.Button(btns, text="Set password", command=self.set_password).pack(side="left", padx=2)
        ttk.Button(btns, text="Delete user", command=self.delete_user).pack(side="left", padx=2)
        ttk.Button(btns, text="Clear", command=self.clear).pack(side="left", padx=2)
        ttk.Label(form, foreground="#666666", wraplength=420, justify="left", text=(
            "Add: type username (letters/numbers), name and password (min 4). "
            "To change a password: click the user, type the new password, "
            "click Set password.")).grid(row=5, column=0, columnspan=2, pady=(6, 0), sticky="w")

        right = ttk.LabelFrame(self, text="Classes and subjects this teacher can enter marks for", padding=8)
        right.pack(side="left", fill="both", expand=True)
        self.assign_tree = ttk.Treeview(right, columns=("cls", "sub"), show="headings", height=10)
        self.assign_tree.heading("cls", text="Class")
        self.assign_tree.heading("sub", text="Subject")
        self.assign_tree.column("cls", width=110)
        self.assign_tree.column("sub", width=150)
        self.assign_tree.pack(fill="both", expand=True)
        ttk.Button(right, text="Remove selected rows", command=self.remove_assign).pack(anchor="w", pady=4)
        add = ttk.LabelFrame(right, text="Add", padding=6)
        add.pack(fill="x", pady=(6, 0))
        ttk.Label(add, text="Class").grid(row=0, column=0, sticky="w")
        self.cls_var = tk.StringVar(value=CLASSES[0])
        ttk.Combobox(add, textvariable=self.cls_var, values=["All classes"] + CLASSES,
                     state="readonly", width=14).grid(row=0, column=1, padx=6, sticky="w")
        self.sub_vars = {}
        self.checks = ttk.Frame(add)
        self.checks.grid(row=1, column=0, columnspan=2, sticky="w")
        self.build_subject_checks()
        ttk.Button(add, text="Add these subjects", command=self.add_assign).grid(
            row=2, column=0, columnspan=2, pady=(6, 0), sticky="w")
        self.note = ttk.Label(right, text="", foreground="#666666", wraplength=330, justify="left")
        self.note.pack(anchor="w", pady=(6, 0))
        self.refresh()

    # ---- helpers ----
    def build_subject_checks(self):
        ticked = {s for s, v in self.sub_vars.items() if v.get()}
        for w in self.checks.winfo_children():
            w.destroy()
        self.sub_vars = {}
        for i, sub in enumerate(SUBJECTS):
            v = tk.BooleanVar(value=sub in ticked)
            self.sub_vars[sub] = v
            ttk.Checkbutton(self.checks, text=sub, variable=v).grid(
                row=i // 2, column=i % 2, sticky="w", padx=4)

    def refresh(self):
        self.build_subject_checks()
        keep = self.selected
        self.tree.delete(*self.tree.get_children())
        for u, n, r in self.db.list_users():
            self.tree.insert("", "end", iid=u, values=(u, n, r))
        if keep and self.tree.exists(keep):
            self.tree.selection_set(keep)
        else:
            self.clear()

    def clear(self):
        self.selected = None
        self.user_var.set("")
        self.name_var.set("")
        self.pw_var.set("")
        self.role_var.set("teacher")
        self.user_entry.config(state="normal")
        self.tree.selection_remove(self.tree.selection())
        self.load_assign()

    def on_select(self, _):
        sel = self.tree.selection()
        if not sel:
            return
        self.selected = sel[0]
        u, n, r = self.tree.item(sel[0], "values")
        self.user_var.set(u)
        self.name_var.set(n)
        self.role_var.set(r)
        self.pw_var.set("")
        self.user_entry.config(state="disabled")
        self.load_assign()

    def load_assign(self):
        self.assign_tree.delete(*self.assign_tree.get_children())
        self.note.config(text="")
        if not self.selected:
            return
        if self.role_var.get() == "admin":
            self.note.config(text="Admin can enter marks for every class and subject; nothing to assign.")
            return
        pairs = sorted(self.db.get_assign(self.selected),
                       key=lambda p: (CLASSES.index(p[0]) if p[0] in CLASSES else 99,
                                      SUBJECTS.index(p[1]) if p[1] in SUBJECTS else 99))
        for c, sub in pairs:
            self.assign_tree.insert("", "end", iid=f"{c}|{sub}", values=(c, sub))
        if not pairs:
            self.note.config(text="No classes/subjects yet - this teacher cannot enter any marks.")

    # ---- user actions ----
    def add_user(self):
        u = self.user_var.get().strip().lower()
        if not re.fullmatch(r"[a-z0-9._-]{3,20}", u):
            messagebox.showerror("Username", "Username: 3-20 letters or numbers, no spaces.")
            return
        if len(self.pw_var.get()) < 4:
            messagebox.showerror("Password", "Password must be at least 4 characters.")
            return
        try:
            self.db.add_user(u, self.name_var.get(), self.role_var.get(), self.pw_var.get())
        except sqlite3.IntegrityError:
            messagebox.showerror("Exists", "This username already exists.")
            return
        self.selected = u
        self.refresh()
        messagebox.showinfo("Added", f"User '{u}' created. Now choose the classes and subjects on the right.")

    def _need_selected(self):
        if not self.selected:
            messagebox.showinfo("Select", "Click a user in the list first.")
            return False
        return True

    def save_user(self):
        if not self._need_selected():
            return
        old_role = self.tree.item(self.selected, "values")[2]
        new_role = self.role_var.get()
        if old_role == "admin" and new_role != "admin" and self.db.admin_count() <= 1:
            messagebox.showerror("Admin needed", "There must be at least one Principal/Admin.")
            return
        self.db.update_user(self.selected, self.name_var.get(), new_role)
        self.refresh()

    def set_password(self):
        if not self._need_selected():
            return
        if len(self.pw_var.get()) < 4:
            messagebox.showerror("Password", "Type the new password (at least 4 characters) first.")
            return
        self.db.set_password(self.selected, self.pw_var.get())
        self.pw_var.set("")
        messagebox.showinfo("Done", "Password changed.")

    def delete_user(self):
        if not self._need_selected():
            return
        role = self.tree.item(self.selected, "values")[2]
        if self.selected == self.me:
            messagebox.showerror("Not allowed", "You cannot delete the account you are logged in with.")
            return
        if role == "admin" and self.db.admin_count() <= 1:
            messagebox.showerror("Admin needed", "There must be at least one Principal/Admin.")
            return
        if messagebox.askyesno("Delete user", f"Delete user '{self.selected}'? Their marks stay saved."):
            self.db.delete_user(self.selected)
            self.selected = None
            self.refresh()

    # ---- assignments ----
    def add_assign(self):
        if not self._need_selected():
            return
        if self.role_var.get() == "admin":
            messagebox.showinfo("Admin", "Admin already has access to everything.")
            return
        subs = [s for s, v in self.sub_vars.items() if v.get()]
        if not subs:
            messagebox.showinfo("Subjects", "Tick at least one subject.")
            return
        classes = CLASSES if self.cls_var.get() == "All classes" else [self.cls_var.get()]
        pairs = self.db.get_assign(self.selected) | {(c, s) for c in classes for s in subs}
        self.db.set_assign(self.selected, pairs)
        self.load_assign()

    def remove_assign(self):
        if not self._need_selected():
            return
        pairs = self.db.get_assign(self.selected)
        for iid in self.assign_tree.selection():
            c, sub = iid.split("|", 1)
            pairs.discard((c, sub))
        self.db.set_assign(self.selected, pairs)
        self.load_assign()



if __name__ == "__main__":
    App().mainloop()
