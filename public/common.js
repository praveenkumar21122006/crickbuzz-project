/* Krikbuzz Live - shared auth + API helpers for home & leaderboard pages */
(() => {
  'use strict';

  const LS_TOKEN = 'krikbuzz_token';
  const LS_USER = 'krikbuzz_user';

  let token = localStorage.getItem(LS_TOKEN) || '';
  let user = null;
  try { user = JSON.parse(localStorage.getItem(LS_USER) || 'null'); } catch { user = null; }

  let modal = null;
  let modalMode = 'login';

  function escapeHtml(s) {
    return String(s ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function getToken() { return token; }
  function getUser() { return user; }

  async function api(path, opts = {}) {
    const headers = Object.assign({ 'Content-Type': 'application/json' }, opts.headers || {});
    if (token) headers['Authorization'] = 'Bearer ' + token;
    const res = await fetch(path, Object.assign({}, opts, { headers }));
    const text = await res.text();
    let data = null;
    try { data = text ? JSON.parse(text) : null; } catch { data = { raw: text }; }
    if (!res.ok) {
      const err = new Error((data && data.error) || `Request failed (${res.status})`);
      err.status = res.status;
      err.data = data;
      throw err;
    }
    return data;
  }

  function emitAuth() {
    document.dispatchEvent(new CustomEvent('kb:auth', { detail: { user, token } }));
  }

  function setAuth(t, u) {
    token = t || '';
    user = u || null;
    if (token) localStorage.setItem(LS_TOKEN, token); else localStorage.removeItem(LS_TOKEN);
    if (user) localStorage.setItem(LS_USER, JSON.stringify(user)); else localStorage.removeItem(LS_USER);
    renderAuthChips();
    emitAuth();
  }

  function logout() {
    setAuth('', null);
  }

  function renderAuthChips() {
    document.querySelectorAll('[data-auth-chip]').forEach(el => {
      if (user) {
        el.innerHTML = `
          <a class="user-name" href="/profile.html" title="Open your fan profile">${escapeHtml(user.name)}</a>
          <span class="user-role">${escapeHtml(user.role)}</span>
          <button class="btn btn-ghost small" type="button" data-logout>Log out</button>`;
      } else {
        el.innerHTML = `<button class="btn btn-ghost" type="button" data-auth-open="login">Sign in</button>`;
      }
    });
  }

  // Sync every match-aware link on the page (nav, footer, CTAs) to the match in the URL.
  function applyMatchLinks(matchId) {
    if (!matchId) return;
    document.querySelectorAll('a[data-match-link]').forEach(a => {
      const base = a.dataset.matchLink;
      if (!base) return;
      a.setAttribute('href', base + '?match=' + encodeURIComponent(matchId) + (a.dataset.matchHash || ''));
    });
  }

  // ---------- auth modal ----------
  function ensureModal() {
    if (modal) return modal;
    modal = document.createElement('div');
    modal.className = 'modal-overlay hidden';
    modal.id = 'kbAuthModal';
    modal.setAttribute('role', 'dialog');
    modal.setAttribute('aria-modal', 'true');
    modal.setAttribute('aria-labelledby', 'kbAuthTitle');
    modal.innerHTML = `
      <div class="modal">
        <div class="modal-head">
          <div>
            <p class="eyebrow">Fan account</p>
            <h2 class="modal-title" id="kbAuthTitle">Sign in to play along</h2>
          </div>
          <button class="icon-btn" type="button" data-kb-close aria-label="Close">✕</button>
        </div>
        <div class="auth-tabs">
          <button class="auth-tab active" data-auth-mode="login" type="button">Sign in</button>
          <button class="auth-tab" data-auth-mode="signup" type="button">Create account</button>
        </div>
        <form class="auth-form" novalidate>
          <div class="field" data-name-field style="display:none">
            <label for="kbAuthName">Name</label>
            <input id="kbAuthName" class="input" type="text" autocomplete="name" placeholder="Your name" />
          </div>
          <div class="field">
            <label for="kbAuthEmail">Email</label>
            <input id="kbAuthEmail" class="input" type="email" autocomplete="email" placeholder="you@example.com" required />
          </div>
          <div class="field">
            <label for="kbAuthPassword">Password</label>
            <input id="kbAuthPassword" class="input" type="password" autocomplete="current-password" placeholder="At least 6 characters" required />
          </div>
          <p class="form-error" data-kb-error aria-live="polite"></p>
          <button class="btn btn-primary btn-full" type="submit" data-kb-submit>Sign in</button>
        </form>
        <p class="auth-hint">Admin demo: <code>admin@krikbuzz.com</code> / <code>admin123</code></p>
      </div>`;
    document.body.appendChild(modal);

    modal.addEventListener('click', (e) => {
      if (e.target === modal) closeModal();
    });
    modal.querySelector('[data-kb-close]').addEventListener('click', closeModal);
    modal.querySelectorAll('[data-auth-mode]').forEach(btn => {
      btn.addEventListener('click', () => applyMode(btn.dataset.authMode));
    });
    modal.querySelector('form').addEventListener('submit', async (e) => {
      e.preventDefault();
      const errEl = modal.querySelector('[data-kb-error]');
      errEl.textContent = '';
      const email = modal.querySelector('#kbAuthEmail').value.trim();
      const password = modal.querySelector('#kbAuthPassword').value;
      const name = modal.querySelector('#kbAuthName').value.trim();
      const submit = modal.querySelector('[data-kb-submit]');
      submit.disabled = true;
      try {
        const path = modalMode === 'signup' ? '/api/auth/signup' : '/api/auth/login';
        const payload = modalMode === 'signup' ? { email, password, name } : { email, password };
        const data = await api(path, { method: 'POST', body: JSON.stringify(payload) });
        setAuth(data.token, data.user);
        closeModal();
      } catch (err) {
        errEl.textContent = err.message || 'Authentication failed.';
      } finally {
        submit.disabled = false;
      }
    });
    return modal;
  }

  function applyMode(mode) {
    modalMode = mode === 'signup' ? 'signup' : 'login';
    if (!modal) return;
    modal.querySelectorAll('[data-auth-mode]').forEach(b => b.classList.toggle('active', b.dataset.authMode === modalMode));
    modal.querySelector('[data-name-field]').style.display = modalMode === 'signup' ? '' : 'none';
    modal.querySelector('#kbAuthTitle').textContent = modalMode === 'signup' ? 'Create your fan account' : 'Sign in to play along';
    modal.querySelector('[data-kb-submit]').textContent = modalMode === 'signup' ? 'Create account' : 'Sign in';
    modal.querySelector('#kbAuthPassword').autocomplete = modalMode === 'signup' ? 'new-password' : 'current-password';
  }

  function openModal(mode) {
    ensureModal();
    applyMode(mode || 'login');
    modal.querySelector('[data-kb-error]').textContent = '';
    modal.classList.remove('hidden');
    setTimeout(() => {
      const target = modalMode === 'signup' ? modal.querySelector('#kbAuthName') : modal.querySelector('#kbAuthEmail');
      if (target) target.focus();
    }, 40);
  }

  function closeModal() {
    if (modal) modal.classList.add('hidden');
  }

  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') closeModal();
  });

  document.addEventListener('click', (e) => {
    const openBtn = e.target.closest('[data-auth-open]');
    if (openBtn) {
      e.preventDefault();
      openModal(openBtn.dataset.authOpen || 'login');
      return;
    }
    const outBtn = e.target.closest('[data-logout]');
    if (outBtn) {
      e.preventDefault();
      logout();
    }
  });

  // Render chips immediately, then validate a stored token silently.
  applyMatchLinks(new URLSearchParams(location.search).get('match') || '');
  renderAuthChips();
  if (token) {
    api('/api/auth/me')
      .then(d => {
        if (d && d.user) { user = d.user; localStorage.setItem(LS_USER, JSON.stringify(user)); renderAuthChips(); emitAuth(); }
      })
      .catch(() => { setAuth('', null); });
  }

  window.KB = { api, getUser, getToken, setAuth, logout, openAuth: openModal, closeAuth: closeModal, escapeHtml, applyMatchLinks };
})();
