"""Database and booking rules. All money is in whole rupees."""
import hashlib
import os
import re
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import date, timedelta

MAX_DAYS = 90
MAX_PENDING = 3  # unanswered requests per phone number


class BookingError(Exception):
    """A booking rule was broken. The message is safe to show to users."""


@contextmanager
def connect():
    con = sqlite3.connect(os.environ.get("SEATS_DB", "seats.db"), timeout=10,
                          isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    try:
        yield con
    finally:
        con.close()


@contextmanager
def write():
    """One writer at a time, so two confirmations cannot both pass the check."""
    with connect() as con:
        con.execute("BEGIN IMMEDIATE")
        try:
            yield con
        except BaseException:
            con.execute("ROLLBACK")
            raise
        con.execute("COMMIT")


def init():
    with connect() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS owners(
            id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE,
            salt BLOB NOT NULL, password_hash BLOB NOT NULL);
        CREATE TABLE IF NOT EXISTS spaces(
            id INTEGER PRIMARY KEY, owner_id INTEGER NOT NULL REFERENCES owners(id),
            name TEXT NOT NULL, area TEXT NOT NULL,
            seats INTEGER NOT NULL CHECK(seats BETWEEN 1 AND 200));
        CREATE TABLE IF NOT EXISTS slots(
            id INTEGER PRIMARY KEY, space_id INTEGER NOT NULL REFERENCES spaces(id),
            start_time TEXT NOT NULL, end_time TEXT NOT NULL,
            price INTEGER NOT NULL CHECK(price >= 0),
            active INTEGER NOT NULL DEFAULT 1);
        CREATE TABLE IF NOT EXISTS bookings(
            id INTEGER PRIMARY KEY, slot_id INTEGER NOT NULL REFERENCES slots(id),
            seat INTEGER NOT NULL, name TEXT NOT NULL, phone TEXT NOT NULL,
            start_date TEXT NOT NULL, end_date TEXT NOT NULL,
            amount INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK(status IN ('pending','confirmed','cancelled')),
            paid INTEGER NOT NULL DEFAULT 0);
        """)
        columns = [r["name"] for r in con.execute("PRAGMA table_info(spaces)")]
        if "owner_id" not in columns:
            raise RuntimeError("This database is from the first version. "
                               "Move seats.db aside and start again.")


def _hash(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)


def add_owner(username, password):
    username = username.strip().lower()
    if not re.fullmatch(r"[a-z0-9_]{3,30}", username):
        raise BookingError("Username: 3 to 30 letters, numbers or _.")
    if not 8 <= len(password) <= 128:
        raise BookingError("Password: 8 to 128 characters.")
    salt = secrets.token_bytes(16)
    with write() as con:
        if con.execute("SELECT 1 FROM owners WHERE username=?", (username,)).fetchone():
            raise BookingError("That username is taken.")
        return con.execute(
            "INSERT INTO owners(username,salt,password_hash) VALUES(?,?,?)",
            (username, salt, _hash(password, salt))).lastrowid


def set_password(username, password):
    if not 8 <= len(password) <= 128:
        raise BookingError("Password: 8 to 128 characters.")
    salt = secrets.token_bytes(16)
    with write() as con:
        changed = con.execute(
            "UPDATE owners SET salt=?, password_hash=? WHERE username=?",
            (salt, _hash(password, salt), username.strip().lower())).rowcount
    if not changed:
        raise BookingError("No owner has that username.")


def check_owner(username, password):
    """Return the owner's id, or None if the username or password is wrong."""
    with connect() as con:
        row = con.execute("SELECT * FROM owners WHERE username=?",
                          (username.strip().lower(),)).fetchone()
    # Hash even for an unknown username, so both cases take about as long.
    found = _hash(password[:128], row["salt"] if row else bytes(16))
    if row and secrets.compare_digest(found, row["password_hash"]):
        return row["id"]
    return None


def require_space(con, owner_id, space_id):
    if not con.execute("SELECT 1 FROM spaces WHERE id=? AND owner_id=?",
                       (space_id, owner_id)).fetchone():
        raise BookingError("That space is not yours.")


def require_slot(con, owner_id, slot_id):
    if not con.execute(
            "SELECT 1 FROM slots s JOIN spaces p ON p.id=s.space_id "
            "WHERE s.id=? AND p.owner_id=?", (slot_id, owner_id)).fetchone():
        raise BookingError("That time slot is not yours.")


def require_booking(con, owner_id, booking_id):
    if not con.execute(
            "SELECT 1 FROM bookings b JOIN slots s ON s.id=b.slot_id "
            "JOIN spaces p ON p.id=s.space_id WHERE b.id=? AND p.owner_id=?",
            (booking_id, owner_id)).fetchone():
        raise BookingError("That booking is not yours.")


def add_space(con, owner_id, name, area, seats):
    if not name.strip() or not area.strip():
        raise BookingError("Enter a name and an area.")
    if not 1 <= seats <= 200:
        raise BookingError("Seats must be from 1 to 200.")
    return con.execute(
        "INSERT INTO spaces(owner_id,name,area,seats) VALUES(?,?,?,?)",
        (owner_id, name.strip()[:60], area.strip()[:60], seats)).lastrowid


def add_slot(con, space_id, start, end, price):
    if not (_is_time(start) and _is_time(end) and start < end):
        raise BookingError("End time must be after start time.")
    if not 0 <= price <= 10000:
        raise BookingError("Price per day must be from 0 to 10000.")
    if not con.execute("SELECT 1 FROM spaces WHERE id=?", (space_id,)).fetchone():
        raise BookingError("That space does not exist.")
    con.execute("INSERT INTO slots(space_id,start_time,end_time,price) VALUES(?,?,?,?)",
                (space_id, start, end, price))


def _is_time(text):
    return (len(text) == 5 and text[2] == ":" and (text[:2] + text[3:]).isdigit()
            and int(text[:2]) < 24 and int(text[3:]) < 60)


def get_slot(con, slot_id):
    return con.execute(
        "SELECT slots.*, spaces.name AS space_name, spaces.seats FROM slots "
        "JOIN spaces ON spaces.id = slots.space_id WHERE slots.id=?",
        (slot_id,)).fetchone()


def period(start_date, days):
    """Return (first day, last day) as ISO strings. Both days are included."""
    try:
        first = date.fromisoformat(start_date)
    except ValueError:
        raise BookingError("Choose a valid start date.")
    if not 1 <= days <= MAX_DAYS:
        raise BookingError(f"Book from 1 to {MAX_DAYS} days.")
    if not date.today() <= first <= date.today() + timedelta(days=365):
        raise BookingError("Start date must be from today to one year ahead.")
    return first.isoformat(), (first + timedelta(days=days - 1)).isoformat()


def taken_seats(con, slot, first, last):
    """Seats with a confirmed booking that shares both a date and a time."""
    rows = con.execute(
        "SELECT DISTINCT b.seat FROM bookings b JOIN slots s ON s.id = b.slot_id "
        "WHERE b.status='confirmed' AND s.space_id=? "
        "AND b.start_date <= ? AND b.end_date >= ? "
        "AND s.start_time < ? AND s.end_time > ?",
        (slot["space_id"], last, first, slot["end_time"], slot["start_time"]))
    return {r["seat"] for r in rows}


def request_seat(slot_id, seat, name, phone, start_date, days):
    name = name.strip()[:60]
    phone = phone.strip()
    if not name:
        raise BookingError("Enter your name.")
    if not (len(phone) == 10 and phone.isascii() and phone.isdigit()):
        raise BookingError("Enter a 10-digit phone number.")
    first, last = period(start_date, days)
    with write() as con:
        waiting = con.execute(
            "SELECT COUNT(*) FROM bookings WHERE phone=? AND status='pending' "
            "AND end_date >= ?", (phone, date.today().isoformat())).fetchone()[0]
        if waiting >= MAX_PENDING:
            raise BookingError("You already have requests waiting for the owner.")
        slot = get_slot(con, slot_id)
        if not slot or not slot["active"]:
            raise BookingError("That time slot is closed.")
        if not 1 <= seat <= slot["seats"]:
            raise BookingError("That seat does not exist.")
        if seat in taken_seats(con, slot, first, last):
            raise BookingError("That seat is already booked. Pick another.")
        return con.execute(
            "INSERT INTO bookings(slot_id,seat,name,phone,start_date,end_date,amount) "
            "VALUES(?,?,?,?,?,?,?)",
            (slot_id, seat, name, phone, first, last, slot["price"] * days)).lastrowid


def confirm(booking_id):
    with write() as con:
        b = con.execute("SELECT * FROM bookings WHERE id=? AND status='pending'",
                        (booking_id,)).fetchone()
        if not b:
            raise BookingError("That request is no longer waiting.")
        slot = get_slot(con, b["slot_id"])
        if b["seat"] in taken_seats(con, slot, b["start_date"], b["end_date"]):
            raise BookingError("Cannot confirm: that seat is already booked.")
        con.execute("UPDATE bookings SET status='confirmed' WHERE id=?", (booking_id,))


def renew(booking_id):
    """Book the same seat again for the same number of days, at today's price."""
    with write() as con:
        b = con.execute("SELECT * FROM bookings WHERE id=? AND status='confirmed'",
                        (booking_id,)).fetchone()
        if not b:
            raise BookingError("Only a confirmed booking can be renewed.")
        slot = get_slot(con, b["slot_id"])
        if not slot["active"]:
            raise BookingError("That time slot is closed.")
        old_first = date.fromisoformat(b["start_date"])
        old_last = date.fromisoformat(b["end_date"])
        days = (old_last - old_first).days + 1
        first = max(old_last + timedelta(days=1), date.today())
        last = first + timedelta(days=days - 1)
        if b["seat"] in taken_seats(con, slot, first.isoformat(), last.isoformat()):
            raise BookingError("Cannot renew: that seat is booked for the next period.")
        con.execute(
            "INSERT INTO bookings(slot_id,seat,name,phone,start_date,end_date,amount,status) "
            "VALUES(?,?,?,?,?,?,?,'confirmed')",
            (b["slot_id"], b["seat"], b["name"], b["phone"], first.isoformat(),
             last.isoformat(), slot["price"] * days))
