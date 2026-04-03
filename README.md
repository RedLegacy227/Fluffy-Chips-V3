# Fluffy Chips V3

## Python virtual environment

### Create the environment

Windows (PowerShell):

```powershell
py -3 -m venv .venv
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

Windows (cmd.exe):

```bat
py -3 -m venv .venv
.\.venv\Scripts\activate.bat
```

macOS/Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
```

### Install dependencies (reproducible)

```bash
python -m pip install -r requirements.txt
```

## Scripts

### collect_next_games.py

Required environment variables:

```bash
FOOTYSTATS_WEBHOOK_TOKEN=...
PG_HOST=localhost
PG_PORT=5432
PG_DB=Fornicador
PG_USER=postgres
PG_PASS=...
PG_SCHEMA=public
PG_TABLE=next_games
```

Run:

```bash
python collect_next_games.py
```

### collect_season_games.py

Required environment variables:

```bash
FOOTYSTATS_WEBHOOK_TOKEN=...
PG_HOST=localhost
PG_PORT=5432
PG_DB=Fornicador
PG_USER=postgres
PG_PASS=...
PG_SCHEMA=public
PG_TABLE=Football_data
```

Optional environment variables:

```bash
FOOTYSTATS_BASE_URL=https://webhook.datafootball.com.br/webhook
FOOTYSTATS_LEAGUES_ENDPOINT=leagues
FOOTYSTATS_MATCHES_ENDPOINT=matches
PAGE_SIZE=200
SLEEP_S=2.0
JOIN_KEY=id
SEASONS=auto
LEAGUE=
PG_SSLMODE=require
LOG_LEVEL=INFO
```

Run:

```bash
python collect_season_games.py
```

### Verify you are using the local environment

```bash
python -c "import sys; print(sys.executable); print(sys.prefix)"
pip -V
```

### Deactivate

```bash
deactivate
```
