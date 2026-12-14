# Study Seats

Students request a seat in an empty space. The owner confirms it, tracks fees and sends renewal reminders.

## Run it

```powershell
pip install -r requirements.txt
```

```powershell
$env:OWNER_PASSWORD = "choose-your-own"
```

```powershell
python -m uvicorn app:app
```

Open http://127.0.0.1:8000. The owner page is `/owner`. If you set no password, one is printed when the app starts.

## Test it

```powershell
python -m unittest -v
```

## Before putting it online

- Data is in `seats.db`. Free hosts often erase local files, so move to a hosted Postgres database first.
- There is one owner password for all spaces. Separate owner accounts are needed before a second owner joins.
- There is no limit on login attempts or seat requests. Add one.
- Use a long owner password and HTTPS.
- Tell students what you store (name and phone) and delete it when it is no longer needed.
