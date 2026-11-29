# Supabase (Postgres) setup

The backend uses SQLite by default. To store everything in Supabase instead, only `DATABASE_URL` changes - no code changes.

1. **Create a project** at supabase.com and note the database password.
2. **Copy the connection string**: Project Settings -> Database -> Connection string -> **Transaction pooler** (port **6543**).
   It looks like `postgresql://postgres.<project-ref>:<password>@aws-0-<region>.pooler.supabase.com:6543/postgres`.
   If the password has special characters (`@ : / #`), URL-encode them.
3. **Put it in `backend/.env`**:
   ```
   DATABASE_URL=postgresql://postgres.<project-ref>:<password>@aws-0-<region>.pooler.supabase.com:6543/postgres
   ```
   The backend rewrites it to the `psycopg` v3 driver and turns off prepared statements for the pooler automatically.
4. **Install the driver and start**:
   ```
   pip install -r requirements.txt
   uvicorn app.main:app --reload --port 8000
   ```
   Tables are created on first start. Seed demo data with `AUTO_SEED=true` once, or use the simulation endpoints.
5. **Lock the tables**: run `docs/supabase_rls.sql` in the Supabase SQL editor. It enables row-level security with no
   policies, so only the backend (which connects as the database owner) can touch the data; the public API keys cannot.

Notes
- Keep `DATABASE_URL` and any service keys in `.env` only. Never put them in the Bolt frontend or commit them.
- Direct connection (port 5432) also works if your network supports IPv6; the pooler (6543) is the safer default.
- The test-suite always uses in-memory SQLite and never touches Supabase.
