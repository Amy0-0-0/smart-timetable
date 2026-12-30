# Smart Timetable

Smart Timetable helps a university admin load timetable data, generate a draft
timetable, review and publish it, and let teachers and students see their own
timetables. An admin chatbot (Ollama + Llama 3.1 with tool calling) helps with
data checks, drafts and pasted course lists.

The app still works when Ollama is off. Only the chatbot is disabled then.

## What you need

- Python 3.11 or newer
- Node.js 18 or newer
- PostgreSQL (or SQLite for a quick local test)
- Ollama with the `llama3.1` model (for the admin chatbot)

## 1. Install the backend

```bash
python -m venv .venv
.venv/Scripts/activate        # Windows (PowerShell: .venv\Scripts\Activate.ps1)
# source .venv/bin/activate   # Linux / macOS
pip install -r requirements.txt
```

## 2. Set the database

The default database URL is
`postgresql+psycopg2://postgres:postgres@localhost:5432/timetable`.
Create a database named `timetable`, or set another URL:

```bash
export DATABASE_URL="sqlite:///./timetable.sqlite"   # or any SQLAlchemy URL
```

## 3. Install and start Ollama (optional, for the chatbot)

1. Install Ollama from https://ollama.com/download
2. Pull the model:

```bash
ollama pull llama3.1
```

3. Keep Ollama running. It listens on `http://127.0.0.1:11434` by default.

You can change these settings with environment variables:

- `OLLAMA_URL` (default `http://127.0.0.1:11434`)
- `OLLAMA_MODEL` (default `llama3.1`)
- `OLLAMA_TIMEOUT` in seconds (default `600`). A CPU-only machine can take several minutes per reply.

## 4. Run the backend

```bash
.venv/Scripts/python.exe -m uvicorn app.api:create_app --factory --port 8000
```

The API starts on `http://127.0.0.1:8000`. Sample accounts are created on
start: `admin` / `admin123`, teachers `ahmed`, `basma`, `karim`, `lina` /
`teacher123`, and students `student1`, `student2`, `omar`, `sara` /
`student123`.

You can also load the seed from the command line:

```bash
.venv/Scripts/python.exe -m app.cli load --seed seed.json
.venv/Scripts/python.exe -m app.cli generate
```

## 5. Run the web app

```bash
cd web
npm install
npm run dev
```

Open http://127.0.0.1:3000 and log in as `admin` / `admin123`.

## Admin chatbot

Open the "Admin assistant" card on the admin page. It can:

- Turn a pasted course list into a seed draft and show it for review. It loads
  the draft only after the admin presses **Load this seed**.
- Check missing data, generate a draft and show the timetable.
- Explain why generation failed.

It never assigns classes itself, never invents data, never runs SQL and never
publishes. It asks for any missing information. The solver makes all timetables.

Paste a course list in this format (one line per item):

```
Room: C101, 50, class
Room: L201, 40, lab
Cohort: CS-1, 30, Mon Tue Wed Thu Fri
Teacher: Dr. Ahmed
Course: Algorithms, CS-1, Dr. Ahmed, 2, 1
```

## Tests

Start Ollama only if you want to try the real model. The tests do not need it.

```bash
.venv/Scripts/python.exe -m pytest -q
```
