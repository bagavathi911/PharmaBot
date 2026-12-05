# 💊 PharmaBot — RAG-Powered Pharmaceutical AI Assistant

A full-stack AI chatbot that reads pharmaceutical documents, retrieves relevant passages using local text embeddings, and uses **Groq LLM** to answer questions with source references — all through a Flask web interface.

> ⚠️ **Security note:** an earlier version of this repo had a live Groq API key hardcoded in `app.py`. It has been removed and the app now reads the key only from `.env` (see Quick Start below). If you ever pushed that commit to a remote (GitHub, etc.), **revoke that key at [console.groq.com](https://console.groq.com/keys) and generate a new one** — a key committed to git history is compromised even after being deleted from the latest commit, unless you also purge it from history.

---

## 🧠 Architecture Overview

```
┌─────────────────────────────────────────────────────────┐
│                      FRONTEND                           │
│   HTML + CSS + JS  →  Drop PDFs, Ask Questions          │
└──────────────────────────┬──────────────────────────────┘
                           │ HTTP (REST API)
┌──────────────────────────▼──────────────────────────────┐
│                    FLASK BACKEND                        │
│                                                         │
│  ┌──────────────┐    ┌──────────────┐                   │
│  │  PDF Parser  │    │  Chat Route  │                   │
│  │  (PyPDF2)    │    │  /api/chat   │                   │
│  └──────┬───────┘    └──────┬───────┘                   │
│         │                  │                            │
│  ┌──────▼───────┐    ┌──────▼───────┐                   │
│  │  Chunker     │    │  Retriever   │                   │
│  │  (500 words) │    │  Cosine match│                   │
│  └──────┬───────┘    └──────┬───────┘                   │
│         │                  │                            │
│  ┌──────▼──────────────────▼───────┐                    │
│  │  Token-hash embeddings          │                    │
│  │  Chunks persisted on disk       │                    │
│  └─────────────────────────────────┘                    │
│                   │                                     │
│  ┌────────────────▼────────────────┐                    │
│  │        Groq LLM API             │                    │
│  │      (Groq: gpt-oss-20b)        │                    │
│  └─────────────────────────────────┘                    │
└─────────────────────────────────────────────────────────┘
```

---

## 🚀 Quick Start

### 1. Clone / Download

```bash
git clone <your-repo>
cd pharma-rag
```

### 2. Create Virtual Environment

**Windows PowerShell:**
```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

**macOS / Linux:**
```bash
python3.11 -m venv .venv
./.venv/bin/python -m pip install -r requirements.txt
```

### 3. Install Dependencies

Use the environment-specific install command above. It ensures the compatible
Groq/httpx versions in `requirements.txt` are installed into the same Python
environment that runs the app.

### 4. Set Up Environment

Copy `.env.example` to `.env` and fill in your Groq API key:

```bash
cp .env.example .env
# then edit .env and set GROQ_API_KEY=gsk_...
```

**Never put the key directly in `app.py`.** The key is read from the environment via `python-dotenv`, and `.env` is already excluded in `.gitignore` so it won't get committed to git.

### 5. Run the App

**Windows PowerShell:**
```powershell
.\.venv\Scripts\python.exe app.py
```

**macOS / Linux:**
```bash
./.venv/bin/python app.py
```

Open **http://localhost:5000** in your browser.

Supported uploads: PDF, DOCX, PPTX, XLS, XLSX, TXT.

---

## 🔑 Getting a Free Groq API Key

1. Go to [console.groq.com](https://console.groq.com)
2. Sign up (free)
3. Navigate to **API Keys** → **Create API Key**
4. Copy the key (starts with `gsk_...`)
5. Copy the key into your `.env` file as `GROQ_API_KEY=gsk_...` (see step 4 above). Do not paste it into `app.py` or commit it to git.

---

## 📁 Project Structure

```
pharma-rag/
├── app.py                  # Flask application + RAG pipeline
├── requirements.txt        # Python dependencies
├── .env.example            # Environment variables template
├── render.yaml             # Render web service + persistent disk
├── README.md               # This file
│
├── static/
│   ├── index.html          # Main UI
│   ├── css/
│   │   └── style.css       # All styles
│   └── js/
│       └── main.js         # Frontend logic
│
├── uploads/                # Uploaded PDFs (auto-created)
└── vector_store/           # Persisted document chunks (auto-created)
    └── chunks.pkl
```

---

## 🔌 API Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET`  | `/` | Serve main UI |
| `POST` | `/api/upload` | Upload & index supported documents |
| `POST` | `/api/chat` | Ask a question (RAG + Groq) |
| `GET`  | `/api/documents` | List loaded documents |
| `POST` | `/api/clear` | Clear all documents & index |

### POST `/api/chat` — Request Body
```json
{
  "question": "What are the contraindications for aspirin?"
}
```

> The Groq API key lives only in your local `.env` file (loaded server-side via `python-dotenv`) and is never sent to or read from the browser.

### POST `/api/chat` — Response
```json
{
  "answer": "Based on the documents, aspirin is contraindicated in...",
  "sources": ["aspirin_monograph.pdf (p.3)", "drug_interactions.pdf (p.12)"],
  "chunks_used": 5
}
```

---

## ⚙️ RAG Pipeline Details

### PDF Processing
- **Extraction**: PyPDF2 extracts text page by page
- **Chunking**: 500-word chunks with 100-word overlap to preserve context

### Embeddings
- Deterministic token-hash embeddings (384 dimensions)
- No separate model download or embedding API is required

### Retrieval and persistence
- Deterministic token-hash embeddings and cosine similarity when optional ML packages are not installed
- If `sentence-transformers` and `faiss-cpu` are installed, the app uses the MiniLM model and FAISS instead
- Document chunks are persisted to disk and reloaded after restarts

### Retrieval
- Top-5 most relevant chunks per query
- L2 distance scoring

### LLM
- **Model**: `llama-3.3-70b-versatile` via Groq API (preferred for multi-document reasoning)
- **Fallback**: `mistral-saba-24b`
- **Temperature**: 0.3 (factual, consistent)
- **System prompt**: Pharmaceutical expert, always cites sources

Note: Groq occasionally decommissions models. If you get a deprecation error, set the `GROQ_MODEL` environment variable to a supported model and restart the app. For current recommendations see: https://console.groq.com/docs/deprecations

You can provide multiple candidate models (comma-separated) to allow the server to try fallbacks automatically. Example (PowerShell):

```powershell
$env:GROQ_MODEL = "llama-3.3-70b-versatile,mistral-saba-24b"
```

Or (macOS / Linux):

```bash
export GROQ_MODEL="llama-3.3-70b-versatile,mistral-saba-24b"
```

---

## 🛠️ Configuration

Edit `app.py` to customize:

```python
# Chunk size (words)
chunk_text(text, chunk_size=500, overlap=100)

# Number of retrieved chunks
retrieve_chunks(query, top_k=5)

# Groq model
# To change the model(s) used by the server, set the `GROQ_MODEL` environment
# variable (in your .env file, or exported in your shell). You can pass a
# comma-separated list — the app tries each one in order and automatically
# falls back to the next if a model is unavailable/decommissioned.
#
# Default (set in app.py if GROQ_MODEL is unset):
#   GROQ_MODEL=openai/gpt-oss-20b,openai/gpt-oss-120b
#
# e.g. on Windows PowerShell:
# ```powershell
# $env:GROQ_MODEL = "openai/gpt-oss-120b"
# ```
# or on macOS / Linux:
# ```bash
# export GROQ_MODEL="openai/gpt-oss-120b"
# ```
# If you see a decommissioned/not-found model error, check the current list
# of supported models and their replacements at
# https://console.groq.com/docs/deprecations and update GROQ_MODEL accordingly.

# Max tokens in response
max_tokens=1024
```

---

## 🔧 Troubleshooting

| Issue | Fix |
|-------|-----|
| `No space left on device` | Increase the Render persistent disk size or remove stored documents |
| `ModuleNotFoundError` | Run `pip install -r requirements.txt` in venv |
| `GROQ_API_KEY is not set` error on chat | Copy `.env.example` to `.env` and add your key, then restart the app |
| `Groq API error` / `invalid_api_key` | Check your API key; ensure it starts with `gsk_` and hasn't been revoked |
| `model_decommissioned` / `does not exist` | Groq retired that model ID — set `GROQ_MODEL` to a current one (see https://console.groq.com/docs/deprecations) |
| PDF has no text (scanned) | Use OCR tool first (e.g. Adobe Acrobat, Tesseract) |
| Uploaded documents disappear after redeploy | Confirm the Render persistent disk is mounted at `/var/data` and the storage paths point inside it |

---

## 📦 Dependencies

| Package | Purpose |
|---------|---------|
| `flask` | Web framework |
| `PyPDF2` | PDF text extraction |
| `groq` | Groq LLM API client |
| `python-dotenv` | Environment variables |
| `werkzeug` | File upload utilities |
| `numpy` | Array operations |
| `openpyxl`, `xlrd` | Excel document extraction |
| `gunicorn` | Production WSGI server |

---

## 🚀 Deployment Tips

### Deploy the whole app to Render

The included `render.yaml` defines one Python web service that serves the
frontend and API from the same origin, plus a persistent disk for uploaded
documents and saved document chunks. The deployment requirements intentionally
omit the optional ML packages, so Render uses the lightweight token-hash
retrieval path without downloading a model.

1. Push the project to a Git provider and create a new Render Blueprint from
   the repository.
2. Set `GROQ_API_KEY` when Render prompts for the secret. Never commit `.env`
   or paste the key into source files.
3. Deploy the Blueprint. It installs `requirements.txt`, starts Flask with
   Gunicorn, and mounts persistent storage at `/var/data`.
4. Open the Render service URL. Upload documents through the page; the files
   and index data are stored on the persistent disk.

The Blueprint uses a paid Standard web service and a 2 GB persistent disk.
Check Render's current pricing and resource limits before deploying.

### Run locally with Gunicorn (Linux)

```bash
pip install -r requirements.txt
gunicorn --workers 1 --threads 2 --timeout 120 app:app
```

---

## ⚠️ Disclaimer

PharmaBot is for informational purposes only. Always verify pharmaceutical information with a licensed pharmacist or healthcare professional.
