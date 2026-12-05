// ── State ────────────────────────────────────────────
let pendingFiles = [];
let isLoading = false;

// ── DOM refs ─────────────────────────────────────────
const sidebar       = document.getElementById('sidebar');
const sidebarToggle = document.getElementById('sidebarToggle');
const mobileMenuBtn = document.getElementById('mobileMenuBtn');
const dropZone      = document.getElementById('dropZone');
const browseBtn     = document.getElementById('browseBtn');
const fileInput     = document.getElementById('fileInput');
const uploadBtn     = document.getElementById('uploadBtn');
const uploadProgress= document.getElementById('uploadProgress');
const progressBar   = document.getElementById('progressBar');
const progressLabel = document.getElementById('progressLabel');
const docList       = document.getElementById('docList');
const statsChunks   = document.getElementById('statsChunks');
const clearBtn      = document.getElementById('clearBtn');
const messagesWrap  = document.getElementById('messagesWrap');
const messagesList  = document.getElementById('messagesList');
const welcomeScreen = document.getElementById('welcomeScreen');
const queryInput    = document.getElementById('queryInput');
const sendBtn       = document.getElementById('sendBtn');

// ── Sidebar ───────────────────────────────────────────
sidebarToggle?.addEventListener('click', () => {
  sidebar.classList.toggle('collapsed');
});

mobileMenuBtn?.addEventListener('click', () => {
  sidebar.classList.toggle('open');
  ensureOverlay();
});

function ensureOverlay() {
  let overlay = document.querySelector('.overlay');
  if (sidebar.classList.contains('open')) {
    if (!overlay) {
      overlay = document.createElement('div');
      overlay.className = 'overlay';
      overlay.style.display = 'block';
      document.body.appendChild(overlay);
      overlay.addEventListener('click', () => {
        sidebar.classList.remove('open');
        overlay.remove();
      });
    }
  } else {
    overlay?.remove();
  }
}

// ── Drag & Drop ───────────────────────────────────────
dropZone.addEventListener('dragover', e => {
  e.preventDefault();
  dropZone.classList.add('drag-over');
});
dropZone.addEventListener('dragleave', () => dropZone.classList.remove('drag-over'));
const ALLOWED_EXTENSIONS = ['pdf', 'docx', 'pptx', 'xls', 'xlsx', 'txt'];
function isAllowedFile(file) {
  const ext = file.name.split('.').pop().toLowerCase();
  return ALLOWED_EXTENSIONS.includes(ext);
}

dropZone.addEventListener('drop', e => {
  e.preventDefault();
  dropZone.classList.remove('drag-over');
  // Bug fix: this used to only accept file.type === 'application/pdf', which
  // silently dropped every DOCX/PPTX/XLS/XLSX/TXT file dragged onto the zone
  // even though the UI advertises support for all of them (and the browse
  // button's file picker already accepts them). Filter by extension instead.
  handleFiles(Array.from(e.dataTransfer.files).filter(isAllowedFile));
});
dropZone.addEventListener('click', () => fileInput.click());
browseBtn.addEventListener('click', e => { e.stopPropagation(); fileInput.click(); });
fileInput.addEventListener('change', () => handleFiles(Array.from(fileInput.files)));

function handleFiles(files) {
  if (!files.length) return;
  pendingFiles = files;
  uploadBtn.classList.remove('hidden');
  const names = files.map(f => f.name).join(', ');
  progressLabel.textContent = `${files.length} file(s) ready: ${names.length > 50 ? names.slice(0,50)+'…' : names}`;
  uploadProgress.classList.remove('hidden');
  progressBar.style.width = '0%';
}

// ── Upload ────────────────────────────────────────────
uploadBtn.addEventListener('click', uploadFiles);

async function uploadFiles() {
  if (!pendingFiles.length) return;

  uploadBtn.disabled = true;
  progressBar.style.width = '20%';
  progressLabel.textContent = 'Uploading & extracting text…';

  const formData = new FormData();
  pendingFiles.forEach(f => formData.append('files', f));

  try {
    progressBar.style.width = '50%';
    const res = await fetch('/api/upload', { method: 'POST', body: formData });
    const data = await res.json();

    progressBar.style.width = '90%';
    progressLabel.textContent = 'Saving document index…';

    await sleep(400);
    progressBar.style.width = '100%';
    progressLabel.textContent = `Done! ${data.total_chunks} chunks indexed.`;

    const errors = data.results.filter(r => r.status === 'error');
    const ok     = data.results.filter(r => r.status === 'success');
    if (ok.length) {
      setTimeout(() => {
        uploadProgress.classList.add('hidden');
        uploadBtn.classList.add('hidden');
        pendingFiles = [];
        fileInput.value = '';
        uploadBtn.disabled = false;
      }, 1800);
      refreshDocList();
    }
    if (errors.length) {
      progressLabel.textContent = `Errors: ${errors.map(e => e.filename).join(', ')}`;
      uploadBtn.disabled = false;
    }
  } catch (err) {
    progressLabel.textContent = 'Upload failed: ' + err.message;
    uploadBtn.disabled = false;
  }
}

// ── Document list ─────────────────────────────────────
async function refreshDocList() {
  const res  = await fetch('/api/documents');
  const data = await res.json();

  statsChunks.textContent = `${data.total_chunks} chunks indexed`;

  if (!data.documents.length) {
    docList.innerHTML = '<div class="empty-docs"><p>No documents loaded</p></div>';
    return;
  }

  docList.innerHTML = data.documents.map(doc => `
    <div class="doc-item">
      <div class="doc-item-icon">
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none">
          <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"
            stroke="currentColor" stroke-width="1.8"/>
          <polyline points="14 2 14 8 20 8" stroke="currentColor" stroke-width="1.8"/>
        </svg>
      </div>
      <div class="doc-item-info">
        <div class="doc-item-name" title="${doc.name}">${doc.name}</div>
        <div class="doc-item-meta">${doc.pages} pages · ${doc.chunks} chunks</div>
      </div>
    </div>
  `).join('');
}

// ── Clear documents ───────────────────────────────────
clearBtn.addEventListener('click', async () => {
  if (!confirm('Clear all loaded documents and the search index?')) return;
  await fetch('/api/clear', { method: 'POST' });
  docList.innerHTML = '<div class="empty-docs"><p>No documents loaded</p></div>';
  statsChunks.textContent = '0 chunks indexed';
});

// ── Chat ──────────────────────────────────────────────
queryInput.addEventListener('keydown', e => {
  if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); sendMessage(); }
});
queryInput.addEventListener('input', () => {
  queryInput.style.height = 'auto';
  queryInput.style.height = Math.min(queryInput.scrollHeight, 140) + 'px';
});
sendBtn.addEventListener('click', sendMessage);

function setQuery(btn) {
  queryInput.value = btn.textContent;
  queryInput.focus();
}

async function sendMessage() {
  const question = queryInput.value.trim();
  if (!question || isLoading) return;

  isLoading = true;
  sendBtn.disabled = true;
  welcomeScreen.classList.add('hidden');

  // User message
  appendMessage('user', question);
  queryInput.value = '';
  queryInput.style.height = 'auto';

  // Typing indicator
  const typingId = appendTyping();
  scrollBottom();

  try {
    const res = await fetch('/api/chat', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ question })
    });
    const data = await res.json();
    removeTyping(typingId);

    if (!res.ok) {
      appendMessage('bot', data.error || 'An error occurred.', [], true);
    } else {
      appendMessage('bot', data.answer, data.sources || []);
    }
  } catch (err) {
    removeTyping(typingId);
    appendMessage('bot', 'Network error: ' + err.message, [], true);
  }

  isLoading = false;
  sendBtn.disabled = false;
  scrollBottom();
}

function appendMessage(role, text, sources = [], isError = false) {
  const div = document.createElement('div');
  div.className = `message ${role}`;

  const avatarText = role === 'user' ? 'U' : `
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none">
      <path d="M12 2L2 7l10 5 10-5-10-5zM2 17l10 5 10-5M2 12l10 5 10-5"
        stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>
    </svg>`;

  const sourcesHtml = sources.length
    ? `<div class="msg-sources">${sources.map(s =>
        `<span class="source-tag">📄 ${s}</span>`
      ).join('')}</div>`
    : '';

  div.innerHTML = `
    <div class="msg-avatar">${avatarText}</div>
    <div class="msg-bubble">
      <div class="msg-content ${isError ? 'msg-error' : ''}">${formatText(text)}</div>
      ${sourcesHtml}
    </div>
  `;
  messagesList.appendChild(div);
}

function formatText(text) {
  // Convert markdown-ish to HTML safely
  return text
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/\*\*(.*?)\*\*/g, '<strong>$1</strong>')
    .replace(/\*(.*?)\*/g, '<em>$1</em>')
    .replace(/^• (.+)$/gm, '<li>$1</li>')
    .replace(/^- (.+)$/gm, '<li>$1</li>')
    .replace(/(<li>.*<\/li>)/s, '<ul>$1</ul>')
    .replace(/\n\n/g, '</p><p>')
    .replace(/\n/g, '<br>')
    .replace(/^(.+)$/, '<p>$1</p>');
}

function appendTyping() {
  const id = 'typing-' + Date.now();
  const div = document.createElement('div');
  div.className = 'message bot';
  div.id = id;
  div.innerHTML = `
    <div class="msg-avatar">
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none">
        <path d="M12 2L2 7l10 5 10-5-10-5zM2 17l10 5 10-5M2 12l10 5 10-5"
          stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>
      </svg>
    </div>
    <div class="msg-bubble">
      <div class="msg-content">
        <div class="typing-indicator">
          <div class="typing-dot"></div>
          <div class="typing-dot"></div>
          <div class="typing-dot"></div>
        </div>
      </div>
    </div>`;
  messagesList.appendChild(div);
  return id;
}

function removeTyping(id) {
  document.getElementById(id)?.remove();
}

function scrollBottom() {
  setTimeout(() => {
    messagesWrap.scrollTo({ top: messagesWrap.scrollHeight, behavior: 'smooth' });
  }, 50);
}

// ── Toast ─────────────────────────────────────────────
function showToast(msg, type = 'info') {
  const t = document.createElement('div');
  t.style.cssText = `
    position:fixed; bottom:24px; left:50%; transform:translateX(-50%);
    background:${type === 'error' ? 'var(--danger)' : 'var(--accent)'};
    color:white; padding:10px 20px; border-radius:8px;
    font-size:.85rem; z-index:999; animation:fade-up .3s ease;
    box-shadow:0 4px 20px rgba(0,0,0,.4);
  `;
  t.textContent = msg;
  document.body.appendChild(t);
  setTimeout(() => t.remove(), 3500);
}

// ── Helpers ───────────────────────────────────────────
const sleep = ms => new Promise(r => setTimeout(r, ms));

// ── Init ──────────────────────────────────────────────
refreshDocList();
