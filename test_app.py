"""Run: python -m unittest -v"""
import os
import tempfile
import unittest
from datetime import date, timedelta

os.environ["SIGNUP_CODE"] = "test-only-code"

from fastapi.testclient import TestClient

import app as web
import db

PASSWORD = "test-only-password"


class SeatTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        os.environ["SEATS_DB"] = os.path.join(self.folder.name, "test.db")
        db.init()
        web.ATTEMPTS.clear()
        owner = db.add_owner("owner_one", PASSWORD)
        with db.write() as con:  # slot 1 is 09:00-13:00 at 30, slot 2 is 13:00-17:00 at 25
            space = db.add_space(con, owner, "Sample Tuition Room", "Sample area", 6)
            db.add_slot(con, space, "09:00", "13:00", 30)
            db.add_slot(con, space, "13:00", "17:00", 25)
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
                client.post("/login", data={"username": "owner_one",
                                            "password": "wrong"}).status_code, 401)
            dashboard = client.post(
                "/login", data={"username": "owner_one", "password": PASSWORD})
            self.assertIn("&lt;b&gt;Test", dashboard.text)
            after = client.post("/owner/booking/1/confirm")
            self.assertIn("Fees not paid (1)", after.text)
            self.assertIn("Ending within 7 days (1)", after.text)
            self.assertIn("Fees not paid (0)",
                          client.post("/owner/booking/1/paid").text)
            self.assertIn("5 seats free", client.get("/space/1?slot=1&days=2").text)

    def test_owner_cannot_see_or_change_another_owners_data(self):
        booking = self.ask()
        with TestClient(web.app) as client:
            page = client.post("/signup", data={
                "code": "test-only-code", "username": "owner_two",
                "password": PASSWORD})
            self.assertNotIn("Test Student", page.text)
            for url in (f"/owner/booking/{booking}/confirm",
                        f"/owner/booking/{booking}/cancel", "/owner/slot/1/toggle"):
                self.assertEqual(client.post(url).status_code, 400, url)
            self.assertEqual(client.post("/owner/slot", data={
                "space": 1, "start": "18:00", "end": "19:00",
                "price": 10}).status_code, 400)
        with db.connect() as con:
            self.assertEqual(
                con.execute("SELECT status FROM bookings").fetchone()[0], "pending")

    def test_password_reset_replaces_the_old_password(self):
        db.set_password("owner_one", "another-test-password")
        self.assertIsNone(db.check_owner("owner_one", PASSWORD))
        self.assertTrue(db.check_owner("owner_one", "another-test-password"))
        with self.assertRaises(db.BookingError):
            db.set_password("nobody", "another-test-password")

    def test_signup_needs_the_code(self):
        with TestClient(web.app) as client:
            answer = client.post("/signup", data={
                "code": "guess", "username": "stranger", "password": PASSWORD})
            self.assertEqual(answer.status_code, 400)
        self.assertIsNone(db.check_owner("stranger", PASSWORD))

    def test_repeated_logins_and_requests_are_limited(self):
        with TestClient(web.app) as client:
            wrong = {"username": "owner_one", "password": "wrong"}
            codes = [client.post("/login", data=wrong).status_code for _ in range(6)]
        self.assertEqual(codes, [401] * 5 + [429])
        for seat in (1, 2, 3):
            self.ask(seat=seat)
        with self.assertRaises(db.BookingError):
            self.ask(seat=4)


if __name__ == "__main__":
    unittest.main()
