# Annual Report Reader

Standalone Streamlit application for annual report extraction.

## What It Does

- upload a PDF annual report
- scan and classify pages
- profile the company and reporting structure
- build an extraction plan
- extract structured financial metrics
- export the extracted data to Excel
- persist scan results, extraction targets, and provisional extracted rows into Postgres / Supabase

## Secrets

Configure secrets in Streamlit settings or in your deployment platform.

Required:

- `OPENAI_API_KEY`

Optional but recommended:

- `SUPABASE_DB_URL`

Fallback names also supported:

- `DATABASE_URL`
- `FINANCIAL_DATABASE_URL`

Never commit secrets into this repository.

## Local Run

```bash
pip install -r requirements.txt
streamlit run app.py
```

## Streamlit Cloud

Set these secrets in the app settings:

```toml
OPENAI_API_KEY = "..."
SUPABASE_DB_URL = "postgresql://..."
```

## Database

The app auto-creates its schema from [schema.sql](schema.sql) on startup when a database URL is configured.

It stores:

- runs
- uploaded source artifacts
- scanned document pages
- extraction targets
- provisional extracted rows

## Repository Hygiene

- no `.env` file is included
- `.streamlit/secrets.toml` is gitignored
- no local project imports are used
- this folder is deployable on its own
