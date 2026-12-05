import os
import pickle
import re
import hashlib
import zipfile
import xml.etree.ElementTree as ET
import numpy as np
from flask import Flask, request, jsonify, send_from_directory
from werkzeug.utils import secure_filename
from dotenv import load_dotenv
import PyPDF2
from groq import Groq
from openpyxl import load_workbook

try:
    import faiss
except (ImportError, OSError):
    faiss = None

try:
    from sentence_transformers import SentenceTransformer
except (ImportError, OSError):
    SentenceTransformer = None

# Load .env from the SAME FOLDER as this file, not from whatever directory the
# process happened to be launched from. load_dotenv() with no arguments only
# searches upward from the current working directory, which on Windows in
# particular can differ from where app.py lives (e.g. launched via a shortcut,
# a different shell tab, IDE "run" button, etc.) and silently find nothing.
# encoding='utf-8-sig' also strips a UTF-8 BOM, which Notepad adds by default
# when you "Save As" a .env file on Windows — a BOM on the first line makes
# python-dotenv fail to parse that line, so GROQ_API_KEY=... on line 1 of the
# file gets silently dropped even though the file "looks" correct.
_ENV_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), '.env')
load_dotenv(dotenv_path=_ENV_PATH, encoding='utf-8-sig')

app = Flask(__name__, static_url_path='')

# ── Config ──────────────────────────────────────────────────────────────
# Resolve paths relative to this file's directory unless the host provides
# persistent storage paths through the environment.
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
UPLOAD_FOLDER = os.getenv('UPLOAD_FOLDER', os.path.join(BASE_DIR, 'uploads'))
VECTOR_STORE_PATH = os.getenv('VECTOR_STORE_PATH', os.path.join(BASE_DIR, 'vector_store'))
ALLOWED_EXTENSIONS = {'pdf', 'docx', 'pptx', 'txt', 'xls', 'xlsx'}
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER
app.config['MAX_CONTENT_LENGTH'] = 50 * 1024 * 1024  # 50MB max

# Groq API key: read ONLY from the environment (via .env or real env var).
# Never hardcode API keys in source code — a committed key is a leaked key,
# even in a private repo, since it lives forever in git history.
GROQ_API_KEY = os.getenv('GROQ_API_KEY', '').strip().strip('"').strip("'") or None

# `llama-3.1-8b-instant` and `llama-3.3-70b-versatile` were both shut down by
# Groq on 2026-08-16 (see https://console.groq.com/docs/deprecations). Any
# request to those model IDs now fails outright, which breaks /api/chat.
# Default to their official replacements, with a secondary fallback in case
# a given account doesn't yet have access to the primary one. Override with
# the GROQ_MODEL env var (comma-separated candidates) if you need something else.
GROQ_MODEL = os.getenv('GROQ_MODEL', 'openai/gpt-oss-20b,openai/gpt-oss-120b')

# Allow a comma-separated list of candidate models for automatic fallback.
GROQ_MODEL_CANDIDATES = [m.strip() for m in GROQ_MODEL.split(',') if m.strip()]

os.makedirs(UPLOAD_FOLDER, exist_ok=True)
os.makedirs(VECTOR_STORE_PATH, exist_ok=True)

# Initialize models
EMBED_DIM = 384
embedder = None

if SentenceTransformer is not None:
    try:
        print("Loading embedding model...")
        embedder = SentenceTransformer('all-MiniLM-L6-v2')
        print("Embedding model loaded.")
    except (ImportError, OSError, RuntimeError) as e:
        print(f"Embedding model unavailable; using local hash embeddings: {e}")
else:
    print("SentenceTransformers unavailable; using local hash embeddings.")

# Groq client is created once at startup (if a key is present) and reused,
# rather than re-instantiated on every single chat request.
groq_client = Groq(api_key=GROQ_API_KEY) if GROQ_API_KEY else None

# Print a clear, masked confirmation at startup so a missing/misconfigured
# key is obvious immediately in the console instead of only surfacing as a
# 500 error the first time someone sends a chat message.
if GROQ_API_KEY:
    _masked = GROQ_API_KEY[:6] + "…" + GROQ_API_KEY[-4:] if len(GROQ_API_KEY) > 10 else "***"
    print(f"GROQ_API_KEY loaded ({_masked}) from {_ENV_PATH if os.path.exists(_ENV_PATH) else 'environment'}")
else:
    print(
        f"WARNING: GROQ_API_KEY is not set. Looked for a .env file at: {_ENV_PATH} "
        f"({'found but key missing/blank' if os.path.exists(_ENV_PATH) else 'file not found'}). "
        "Chat requests will fail until this is fixed."
    )

# In-memory store
chunks_store = []       # list of {text, source, page}
faiss_index = None


def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS


def chunk_text(text, chunk_size=500, overlap=100):
    """Split text into overlapping chunks."""
    words = text.split()
    chunks = []
    start = 0
    while start < len(words):
        end = start + chunk_size
        chunk = " ".join(words[start:end])
        chunks.append(chunk)
        start += chunk_size - overlap
    return chunks


def extract_text_from_pdf(filepath):
    """Extract text with page numbers from a PDF."""
    pages = []
    with open(filepath, 'rb') as f:
        reader = PyPDF2.PdfReader(f)
        for i, page in enumerate(reader.pages):
            text = page.extract_text() or ""
            if text.strip():
                pages.append({"page": i + 1, "text": text})
    return pages


def extract_text_from_docx(filepath):
    """Extract text from a DOCX file."""
    paragraphs = []
    with zipfile.ZipFile(filepath) as archive:
        with archive.open("word/document.xml") as document_xml:
            root = ET.fromstring(document_xml.read())
    namespace = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    for paragraph_node in root.findall(".//w:p", namespace):
        text = "".join(
            node.text or ""
            for node in paragraph_node.findall(".//w:t", namespace)
        ).strip()
        if text:
            paragraphs.append(text)
    if not paragraphs:
        return []
    return [{"page": i + 1, "text": text} for i, text in enumerate(paragraphs)]


def extract_text_from_pptx(filepath):
    """Extract text from a PPTX file."""
    slides = []
    with zipfile.ZipFile(filepath) as archive:
        slide_files = sorted(
            (name for name in archive.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", name)),
            key=lambda name: int(re.search(r"(\d+)", name).group(1))
        )
        for index, slide_name in enumerate(slide_files, start=1):
            root = ET.fromstring(archive.read(slide_name))
            namespace = {"a": "http://schemas.openxmlformats.org/drawingml/2006/main"}
            text = "\n".join(
                node.text.strip()
                for node in root.findall(".//a:t", namespace)
                if node.text and node.text.strip()
            )
            if text:
                slides.append({"page": index, "text": text})
    return slides


def extract_text_from_excel(filepath):
    """Extract text from an Excel file."""
    ext = os.path.splitext(filepath)[1].lower()
    pages = []
    page_number = 1
    if ext == '.xlsx':
        workbook = load_workbook(filepath, read_only=True, data_only=True)
        for sheet in workbook.worksheets:
            for row in sheet.iter_rows(values_only=True):
                row_text = " ".join(str(cell).strip() for cell in row if cell is not None and str(cell).strip())
                if row_text:
                    pages.append({"page": page_number, "text": f"Sheet: {sheet.title}\n{row_text}"})
                    page_number += 1
        workbook.close()
    else:
        import xlrd
        workbook = xlrd.open_workbook(filepath)
        for sheet in workbook.sheets():
            for row_number in range(sheet.nrows):
                row = sheet.row_values(row_number)
                row_text = " ".join(str(cell).strip() for cell in row if str(cell).strip())
                if row_text:
                    pages.append({"page": page_number, "text": f"Sheet: {sheet.name}\n{row_text}"})
                    page_number += 1
    return pages


def extract_text_from_txt(filepath):
    """Extract text from a plain text file."""
    with open(filepath, 'r', encoding='utf-8', errors='ignore') as f:
        text = f.read()
    return [{"page": 1, "text": text}] if text.strip() else []


def extract_text_from_file(filepath):
    """Route file extraction by extension."""
    ext = os.path.splitext(filepath)[1].lower()
    if ext == '.pdf':
        return extract_text_from_pdf(filepath)
    if ext == '.docx':
        return extract_text_from_docx(filepath)
    if ext == '.pptx':
        return extract_text_from_pptx(filepath)
    if ext in {'.xls', '.xlsx'}:
        return extract_text_from_excel(filepath)
    if ext == '.txt':
        return extract_text_from_txt(filepath)
    return []


def build_faiss_index(embeddings):
    """Build a flat L2 FAISS index."""
    if faiss is None:
        return None
    dim = embeddings.shape[1]
    index = faiss.IndexFlatL2(dim)
    index.add(embeddings.astype(np.float32))
    return index


def encode_text(text):
    """Create a deterministic local embedding when SentenceTransformers is unavailable."""
    if embedder is not None:
        return np.array(embedder.encode([text], show_progress_bar=False), dtype=np.float32)

    vector = np.zeros(EMBED_DIM, dtype=np.float32)
    tokens = re.findall(r"[a-z0-9]+", text.lower())
    for token in tokens:
        digest = hashlib.sha256(token.encode("utf-8")).digest()
        bucket = int.from_bytes(digest[:4], "little") % EMBED_DIM
        vector[bucket] += 1.0
    norm = np.linalg.norm(vector)
    return (vector / norm).reshape(1, -1) if norm else vector.reshape(1, -1)


def save_store():
    """Persist index and chunks to disk."""
    if faiss is not None and faiss_index is not None:
        faiss.write_index(faiss_index, os.path.join(VECTOR_STORE_PATH, 'index.faiss'))
    with open(os.path.join(VECTOR_STORE_PATH, 'chunks.pkl'), 'wb') as f:
        pickle.dump(chunks_store, f)


def load_store():
    """Load persisted index and chunks."""
    global faiss_index, chunks_store
    idx_path = os.path.join(VECTOR_STORE_PATH, 'index.faiss')
    chunks_path = os.path.join(VECTOR_STORE_PATH, 'chunks.pkl')
    if faiss is not None and os.path.exists(idx_path) and os.path.exists(chunks_path):
        faiss_index = faiss.read_index(idx_path)
    if os.path.exists(chunks_path):
        with open(chunks_path, 'rb') as f:
            chunks_store = pickle.load(f)
        print(f"Loaded {len(chunks_store)} chunks from disk.")


def retrieve_chunks(query, top_k=8):
    """Retrieve most relevant chunks for a query.

    For broad questions, include at least one chunk from each source when possible.
    """
    if len(chunks_store) == 0:
        return []
    q_embed = encode_text(query).astype(np.float32)

    if faiss_index is None:
        vectors = np.vstack([encode_text(c['text']) for c in chunks_store]).astype(np.float32)
        q_vec = q_embed[0]
        norms = np.linalg.norm(vectors, axis=1) * np.linalg.norm(q_vec)
        similarities = np.divide(
            vectors @ q_vec,
            norms,
            out=np.zeros_like(norms),
            where=norms != 0
        )
        indices = np.argsort(-similarities)[:min(len(chunks_store), top_k * 3)]
        distances = 1.0 - similarities[indices]
        indices = indices.reshape(1, -1)
        distances = distances.reshape(1, -1)
    else:
        top_n = min(len(chunks_store), max(top_k * 3, top_k + 10))
        distances, indices = faiss_index.search(q_embed, top_n)

    results = []
    seen_sources = set()
    fallback = []
    for dist, idx in zip(distances[0], indices[0]):
        if idx >= len(chunks_store):
            continue
        chunk = chunks_store[idx].copy()
        chunk['score'] = float(dist)
        fallback.append(chunk)
        if chunk['source'] not in seen_sources:
            results.append(chunk)
            seen_sources.add(chunk['source'])
        if len(results) >= top_k:
            break

    if len(results) < top_k:
        for chunk in fallback:
            if len(results) >= top_k:
                break
            if chunk not in results:
                results.append(chunk)

    return results


def ask_groq(question, context_chunks):
    """Send question + context to Groq LLM."""
    if groq_client is None:
        raise RuntimeError(
            "GROQ_API_KEY is not set. Create a .env file (see .env.example) "
            "with GROQ_API_KEY=gsk_... or export it as an environment variable, "
            "then restart the app."
        )

    context_text = ""
    for i, c in enumerate(context_chunks):
        context_text += f"\n[Source: {c['source']}, Page {c['page']}]\n{c['text']}\n"

    system_prompt = """You are PharmaBot, an expert pharmaceutical AI assistant. 
Answer questions accurately using ONLY the provided document context.
Always cite your sources (document name and page number).
If multiple documents are relevant, compare them and include each drug or product mentioned.
If the context doesn't contain enough information, say so clearly.
Format your response with clear paragraphs. Use bullet points for lists of items.
End with a 'Sources:' section listing which documents and pages you referenced."""

    user_prompt = f"""Based on the following pharmaceutical document excerpts, answer this question:

Question: {question}

Context:
{context_text}

Please provide a thorough, accurate answer with source citations."""

    last_err = None
    for model in GROQ_MODEL_CANDIDATES:
        try:
            response = groq_client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt}
                ],
                temperature=0.3,
                max_tokens=1024
            )
            return response.choices[0].message.content
        except Exception as e:
            err = str(e)
            last_err = err
            # If the model is unavailable (retired, decommissioned, or not
            # found on this account), try the next candidate instead of
            # failing the whole request outright.
            unavailable_markers = (
                'model_decommissioned', 'decommissioned', 'model_not_found',
                'does not exist', 'has been deprecated', 'not found'
            )
            if any(marker in err.lower() for marker in unavailable_markers):
                continue
            # For other errors (auth, rate limit, bad request, etc.), raise immediately.
            raise

    # If we reach here, all candidates failed with decommission or no successful response.
    raise RuntimeError(
        f"All GROQ model candidates failed: {GROQ_MODEL_CANDIDATES}. Last error: {last_err}. "
        "Set the environment variable GROQ_MODEL to a supported model (see https://console.groq.com/docs/deprecations)."
    )


# Load existing store on startup
load_store()


# ── Routes ──────────────────────────────────────────────────────────────

@app.route('/')
def index():
    return send_from_directory(app.static_folder, 'index.html')


@app.route('/api/upload', methods=['POST'])
def upload_documents():
    global faiss_index

    if 'files' not in request.files:
        return jsonify({'error': 'No files provided'}), 400

    files = request.files.getlist('files')
    if not files:
        return jsonify({'error': 'No files selected'}), 400

    results = []
    new_chunks = []

    for file in files:
        if file and allowed_file(file.filename):
            filename = secure_filename(file.filename)
            filepath = os.path.join(app.config['UPLOAD_FOLDER'], filename)
            file.save(filepath)

            try:
                pages = extract_text_from_file(filepath)
                if not pages:
                    raise ValueError('No text could be extracted from this file.')

                total_chunks = 0
                for page_data in pages:
                    page_chunks = chunk_text(page_data['text'])
                    for chunk in page_chunks:
                        if len(chunk.strip()) > 50:
                            new_chunks.append({
                                'text': chunk,
                                'source': filename,
                                'page': page_data['page']
                            })
                            total_chunks += 1

                results.append({
                    'filename': filename,
                    'pages': len(pages),
                    'chunks': total_chunks,
                    'status': 'success'
                })
            except Exception as e:
                results.append({'filename': filename, 'status': 'error', 'error': str(e)})
        else:
            results.append({'filename': file.filename, 'status': 'error', 'error': 'Invalid file type'})

    if new_chunks:
        texts = [c['text'] for c in new_chunks]
        print(f"Embedding {len(texts)} new chunks...")
        chunks_store.extend(new_chunks)

        if embedder is not None and faiss is not None:
            new_embeds = np.array([encode_text(text)[0] for text in texts], dtype=np.float32)
            if faiss_index is None:
                faiss_index = build_faiss_index(new_embeds)
            elif faiss_index is not None:
                faiss_index.add(new_embeds)

        save_store()

    return jsonify({
        'results': results,
        'total_chunks': len(chunks_store),
        'total_documents': len(set(c['source'] for c in chunks_store))
    })


@app.route('/api/chat', methods=['POST'])
def chat():
    data = request.get_json(silent=True) or {}
    question = (data.get('question') or '').strip()

    if not question:
        return jsonify({'error': 'Question is required'}), 400
    if len(chunks_store) == 0:
        return jsonify({'error': 'No documents loaded. Please upload documents first.'}), 400

    try:
        chunks = retrieve_chunks(question, top_k=8)
        answer = ask_groq(question, chunks)

        sources = list({f"{c['source']} (p.{c['page']})" for c in chunks})

        return jsonify({
            'answer': answer,
            'sources': sources,
            'chunks_used': len(chunks)
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/documents', methods=['GET'])
def list_documents():
    if not chunks_store:
        return jsonify({'documents': [], 'total_chunks': 0})
    docs = {}
    for c in chunks_store:
        src = c['source']
        if src not in docs:
            docs[src] = {'name': src, 'chunks': 0, 'pages': set()}
        docs[src]['chunks'] += 1
        docs[src]['pages'].add(c['page'])
    doc_list = [{'name': v['name'], 'chunks': v['chunks'], 'pages': len(v['pages'])} for v in docs.values()]
    return jsonify({'documents': doc_list, 'total_chunks': len(chunks_store)})


@app.route('/api/clear', methods=['POST'])
def clear_documents():
    global faiss_index, chunks_store
    chunks_store = []
    faiss_index = None
    for f in ['index.faiss', 'chunks.pkl']:
        p = os.path.join(VECTOR_STORE_PATH, f)
        if os.path.exists(p):
            os.remove(p)
    return jsonify({'message': 'All documents cleared successfully'})


if __name__ == '__main__':
    app.run(debug=True, host='0.0.0.0', port=5000)
