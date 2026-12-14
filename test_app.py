"""Run: python -m unittest -v"""
import os
import tempfile
import unittest
from datetime import date, timedelta

os.environ["OWNER_PASSWORD"] = "test-only-password"

from fastapi.testclient import TestClient

import app as web
import db


class SeatTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        os.environ["SEATS_DB"] = os.path.join(self.folder.name, "test.db")
        db.init()
        db.seed()  # slot 1 is 09:00-13:00 at 30, slot 2 is 13:00-17:00 at 25
        self.today = date.today().isoformat()

    def tearDown(self):
        self.folder.cleanup()

    def ask(self, slot=1, seat=1, days=5, phone="0000000000"):
        return db.request_seat(slot, seat, "Test Student", phone, self.today, days)

    def test_second_confirmation_of_same_seat_is_blocked(self):
        first, second = self.ask(), self.ask()
        db.confirm(first)
        with self.assertRaises(db.BookingError):
            db.confirm(second)
        with self.assertRaises(db.BookingError):
            self.ask()

    def test_same_seat_is_free_at_a_different_time(self):
        db.confirm(self.ask(slot=1))
        db.confirm(self.ask(slot=2))

    def test_overlapping_slots_block_each_other(self):
        with db.write() as con:
            db.add_slot(con, 1, "11:00", "15:00", 30)
        db.confirm(self.ask(slot=1))
        with self.assertRaises(db.BookingError):
            self.ask(slot=3)

    def test_renew_starts_after_the_old_booking_and_only_once(self):
        booking = self.ask(days=5)
        db.confirm(booking)
        db.renew(booking)
        with db.connect() as con:
            new = con.execute("SELECT * FROM bookings ORDER BY id DESC").fetchone()
        self.assertEqual(new["start_date"],
                         (date.today() + timedelta(days=5)).isoformat())
        self.assertEqual(new["amount"], 150)
        with self.assertRaises(db.BookingError):
            db.renew(booking)

    def test_bad_input_is_rejected(self):
        for bad in ({"phone": "123"}, {"days": 0}, {"seat": 99}, {"slot": 99}):
            with self.subTest(bad), self.assertRaises(db.BookingError):
                self.ask(**bad)

    def test_pages_from_request_to_paid(self):
        with TestClient(web.app) as client:
            self.assertIn("Sample Tuition Room", client.get("/").text)
            self.assertIn("6 seats free", client.get("/space/1?slot=1&days=2").text)
            sent = client.post("/request", data={
                "slot": 1, "seat": 2, "name": "<b>Test</b>", "phone": "0000000000",
                "start": self.today, "days": 2})
            self.assertIn("Request sent", sent.text)
            blocked = client.post("/owner/booking/1/confirm", follow_redirects=False)
            self.assertEqual(blocked.headers["location"], "/login")
            self.assertEqual(
                client.post("/login", data={"password": "wrong"}).status_code, 401)
            dashboard = client.post("/login", data={"password": web.PASSWORD})
            self.assertIn("&lt;b&gt;Test", dashboard.text)
            after = client.post("/owner/booking/1/confirm")
            self.assertIn("Fees not paid (1)", after.text)
            self.assertIn("Ending within 7 days (1)", after.text)
            self.assertIn("Fees not paid (0)",
                          client.post("/owner/booking/1/paid").text)
            self.assertIn("5 seats free", client.get("/space/1?slot=1&days=2").text)


if __name__ == "__main__":
    unittest.main()
