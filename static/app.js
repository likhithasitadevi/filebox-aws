const maxBytes = Number(document.currentScript.dataset.max);
const csrf = document.querySelector('meta[name="csrf"]').content;
const drop = document.getElementById('drop');
const picker = document.getElementById('picker');
const bar = document.getElementById('bar');
const message = document.getElementById('message');
let busy = false;

function say(text) {
  message.textContent = text;
  message.className = 'note bad';
  message.hidden = false;
}

async function post(url, body) {
  const res = await fetch(url, {
    method: 'POST',
    headers: { 'X-CSRF-Token': csrf, 'Content-Type': 'application/json' },
    body: JSON.stringify(body || {})
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || 'Something went wrong. Reload and try again.');
  return data;
}

function send(target, file) {
  return new Promise((resolve, reject) => {
    const form = new FormData();
    Object.entries(target.fields).forEach(([k, v]) => form.append(k, v));
    form.append('file', file); // S3 needs the file to be the last field
    const xhr = new XMLHttpRequest();
    xhr.open('POST', target.url);
    if (target.url.startsWith('/')) xhr.setRequestHeader('X-CSRF-Token', csrf);
    xhr.upload.onprogress = e => { if (e.lengthComputable) bar.value = e.loaded / e.total * 100; };
    xhr.onload = () => xhr.status < 300 ? resolve() : reject(new Error('Upload failed.'));
    xhr.onerror = () => reject(new Error('Upload failed. Check your connection (and S3 CORS on AWS).'));
    xhr.send(form);
  });
}

async function upload(files) {
  if (busy || !files.length) return;
  busy = true;
  message.hidden = true;
  const failed = [];
  for (const file of files) {
    try {
      if (file.size > maxBytes) throw new Error('File is too large.');
      bar.hidden = false;
      bar.value = 0;
      const target = await post('/upload', { fileName: file.name, size: file.size });
      await send(target, file);
      await post(`/upload/${target.documentId}/complete`);
    } catch (err) {
      failed.push(`${file.name}: ${err.message}`);
    }
  }
  bar.hidden = true;
  busy = false;
  if (failed.length) say(failed.join(' | '));
  else location.reload();
}

picker.addEventListener('change', () => upload([...picker.files]));
['dragenter', 'dragover'].forEach(n => drop.addEventListener(n, e => { e.preventDefault(); drop.classList.add('over'); }));
['dragleave', 'drop'].forEach(n => drop.addEventListener(n, e => { e.preventDefault(); drop.classList.remove('over'); }));
drop.addEventListener('drop', e => upload([...e.dataTransfer.files]));

document.getElementById('search')?.addEventListener('input', e => {
  const q = e.target.value.toLowerCase();
  document.querySelectorAll('.files li').forEach(row => { row.hidden = !row.dataset.name.includes(q); });
});
document.querySelectorAll('form.delete').forEach(form => form.addEventListener('submit', e => {
  if (!confirm('Delete this file?')) e.preventDefault();
}));
