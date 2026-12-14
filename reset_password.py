"""For the site admin: set a new password for an owner. Run: python reset_password.py"""
from getpass import getpass

import db

db.init()
username = input("Owner username: ")
password = getpass("New password (hidden while typing): ")
if password != getpass("Type it again: "):
    raise SystemExit("The two passwords do not match. Nothing changed.")
try:
    db.set_password(username, password)
except db.BookingError as error:
    raise SystemExit(str(error))
print("Password changed. Restart the site to sign out anyone already logged in.")
