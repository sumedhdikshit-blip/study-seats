"""Web pages for students and the owner. Run: python -m uvicorn app:app"""
import os
import secrets
from contextlib import asynccontextmanager
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

import db

PASSWORD = os.environ.get("OWNER_PASSWORD") or secrets.token_urlsafe(8)
SESSIONS = set()
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")


@asynccontextmanager
async def lifespan(app):
    db.init()
    db.seed()
    if not os.environ.get("OWNER_PASSWORD"):
        print(f"\nOwner password for this run: {PASSWORD}\n", flush=True)
    yield


app = FastAPI(lifespan=lifespan)


def page(request, name, status=200, **context):
    return templates.TemplateResponse(request, name, context, status_code=status)


def go(url):
    return RedirectResponse(url, status_code=303)


def is_owner(request):
    return request.cookies.get("session") in SESSIONS


@app.exception_handler(db.BookingError)
def booking_error(request: Request, error: db.BookingError):
    return page(request, "message.html", 400, title="Not done", text=str(error))


@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    with db.connect() as con:
        spaces = con.execute("SELECT * FROM spaces ORDER BY name").fetchall()
    return page(request, "home.html", spaces=spaces)


@app.get("/space/{space_id}", response_class=HTMLResponse)
def space(request: Request, space_id: int, slot: int = 0,
          start: str = "", days: int = 1):
    start = start or date.today().isoformat()
    with db.connect() as con:
        room = con.execute("SELECT * FROM spaces WHERE id=?", (space_id,)).fetchone()
        if not room:
            return page(request, "message.html", 404, title="Not found",
                        text="That space does not exist.")
        slots = con.execute(
            "SELECT * FROM slots WHERE space_id=? AND active=1 ORDER BY start_time",
            (space_id,)).fetchall()
        chosen = next((s for s in slots if s["id"] == slot), None)
        free = []
        if chosen:
            first, last = db.period(start, days)
            taken = db.taken_seats(con, chosen, first, last)
            free = [n for n in range(1, room["seats"] + 1) if n not in taken]
    return page(request, "space.html", room=room, slots=slots, chosen=chosen,
                free=free, start=start, days=days, max_days=db.MAX_DAYS,
                today=date.today().isoformat())


@app.post("/request")
def request_seat(request: Request, slot: int = Form(), seat: int = Form(),
                 name: str = Form(""), phone: str = Form(""),
                 start: str = Form(), days: int = Form()):
    db.request_seat(slot, seat, name, phone, start, days)
    return page(request, "message.html", title="Request sent",
                text="Your seat is not booked until the owner confirms it.")


@app.get("/login", response_class=HTMLResponse)
def login_form(request: Request):
    return page(request, "login.html", wrong=False)


@app.post("/login")
def login(request: Request, password: str = Form("")):
    if not secrets.compare_digest(password.encode(), PASSWORD.encode()):
        return page(request, "login.html", 401, wrong=True)
    token = secrets.token_urlsafe(32)
    SESSIONS.add(token)
    response = go("/owner")
    response.set_cookie("session", token, httponly=True, samesite="strict",
                        secure=request.url.scheme == "https")
    return response


@app.post("/logout")
def logout(request: Request):
    SESSIONS.discard(request.cookies.get("session"))
    return go("/")


def whatsapp(phone, text):
    return f"https://wa.me/91{phone}?text={quote(text)}"


@app.get("/owner", response_class=HTMLResponse)
def owner(request: Request):
    if not is_owner(request):
        return go("/login")
    today = date.today().isoformat()
    soon = (date.today() + timedelta(days=7)).isoformat()
    with db.connect() as con:
        spaces = con.execute("SELECT * FROM spaces ORDER BY name").fetchall()
        slots = con.execute(
            "SELECT slots.*, spaces.name AS space_name FROM slots "
            "JOIN spaces ON spaces.id=slots.space_id ORDER BY spaces.name, start_time"
        ).fetchall()
        rows = con.execute(
            "SELECT b.*, s.start_time, s.end_time, spaces.name AS space_name "
            "FROM bookings b JOIN slots s ON s.id=b.slot_id "
            "JOIN spaces ON spaces.id=s.space_id "
            "WHERE b.status != 'cancelled' ORDER BY b.start_date, b.id").fetchall()

    pending = [r for r in rows if r["status"] == "pending" and r["end_date"] >= today]
    confirmed = [r for r in rows if r["status"] == "confirmed"]
    unpaid = [r for r in confirmed if not r["paid"]]
    # A booking is due for renewal only if the same student has no later one.
    ending = [r for r in confirmed
              if today <= r["end_date"] <= soon and not any(
                  o["phone"] == r["phone"] and o["slot_id"] == r["slot_id"]
                  and o["end_date"] > r["end_date"] for o in confirmed)]

    links = {}
    for r in unpaid:
        links["pay", r["id"]] = whatsapp(
            r["phone"], f"Hi {r['name']}, Rs {r['amount']} is pending for seat "
                        f"{r['seat']} at {r['space_name']}.")
    for r in ending:
        links["renew", r["id"]] = whatsapp(
            r["phone"], f"Hi {r['name']}, your seat {r['seat']} at {r['space_name']} "
                        f"ends on {r['end_date']}. Do you want to renew?")
    return page(request, "owner.html", spaces=spaces, slots=slots, pending=pending,
                confirmed=[r for r in confirmed if r["end_date"] >= today],
                unpaid=unpaid, ending=ending, links=links)


@app.post("/owner/space")
def new_space(request: Request, name: str = Form(""), area: str = Form(""),
              seats: int = Form()):
    if not is_owner(request):
        return go("/login")
    with db.write() as con:
        db.add_space(con, name, area, seats)
    return go("/owner")


@app.post("/owner/slot")
def new_slot(request: Request, space: int = Form(), start: str = Form(),
             end: str = Form(), price: int = Form()):
    if not is_owner(request):
        return go("/login")
    with db.write() as con:
        db.add_slot(con, space, start, end, price)
    return go("/owner")


@app.post("/owner/slot/{slot_id}/toggle")
def toggle_slot(request: Request, slot_id: int):
    if not is_owner(request):
        return go("/login")
    with db.write() as con:
        con.execute("UPDATE slots SET active = 1 - active WHERE id=?", (slot_id,))
    return go("/owner")


@app.post("/owner/booking/{booking_id}/{action}")
def booking_action(request: Request, booking_id: int, action: str):
    if not is_owner(request):
        return go("/login")
    if action == "confirm":
        db.confirm(booking_id)
    elif action == "renew":
        db.renew(booking_id)
    elif action in ("paid", "cancel"):
        change = "paid=1" if action == "paid" else "status='cancelled'"
        with db.write() as con:
            con.execute(f"UPDATE bookings SET {change} WHERE id=?", (booking_id,))
    else:
        raise db.BookingError("Unknown action.")
    return go("/owner")
