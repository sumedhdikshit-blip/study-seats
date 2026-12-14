# Study Seats

Students request a seat in an empty space. The owner confirms it, tracks fees and sends renewal reminders.

## Run it

```powershell
pip install -r requirements.txt
```

```powershell
$env:SIGNUP_CODE = "choose-your-own"
```

```powershell
python -m uvicorn app:app
```

Open http://127.0.0.1:8000. Owners create an account at `/signup` using the signup code, then add their spaces. If you set no code, one is printed when the app starts.

If you ran the first version, move the old `seats.db` aside before starting.

## Test it

```powershell
python -m unittest -v
```

## Before putting it online

- Data is in `seats.db`. Free hosts often erase local files, so move to a hosted Postgres database first.
- Login sessions and request limits are kept in memory, so they reset on restart and need a single server process.
- Behind a host's proxy, run uvicorn with `--proxy-headers` and the proxy's address in `--forwarded-allow-ips`, or all visitors share one limit.
- Owners cannot reset their own password. The site admin runs `python reset_password.py`.
- Use a long signup code and HTTPS.
- Tell students what you store (name and phone) and delete it when it is no longer needed.
