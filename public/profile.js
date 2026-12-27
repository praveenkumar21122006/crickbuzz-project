/* Krikbuzz Live - fan profile page */
(() => {
  'use strict';

  const KB = window.KB;
  const $ = (id) => document.getElementById(id);
  const esc = KB.escapeHtml;

  let loading = false;
  let lastData = null;
  let lastUpdated = 0;

  function initials(name) {
    const parts = String(name || 'Fan').trim().split(/\s+/).filter(Boolean);
    if (!parts.length) return 'KF';
    return parts.slice(0, 2).map(p => p[0].toUpperCase()).join('');
  }

  function fmtDate(iso) {
    if (!iso) return '';
    const d = new Date(iso);
    if (isNaN(d.getTime())) return '';
    return d.toLocaleDateString([], { day: 'numeric', month: 'short', year: 'numeric' });
  }

  function fmtDateTime(iso) {
    if (!iso) return '';
    const d = new Date(iso);
    if (isNaN(d.getTime())) return '';
    return `${d.toLocaleDateString([], { day: 'numeric', month: 'short' })}, ${d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}`;
  }

  function setHeroActions(visible) {
    ['refreshProfile', 'profilePlayLink'].forEach(id => {
      const el = $(id);
      if (el) el.classList.toggle('hidden', !visible);
    });
  }

  function showGate() {
    lastData = null;
    $('profileGate').classList.remove('hidden');
    $('profileContent').classList.add('hidden');
    $('profileError').textContent = '';
    $('profileHeroSub').textContent = 'Sign in to see your predictions, points and rank.';
    $('profileUpdated').textContent = '';
    setHeroActions(false);
  }

  function renderSkeleton() {
    $('profileGate').classList.add('hidden');
    $('profileContent').classList.remove('hidden');
    $('profileAvatar').textContent = '…';
    $('profileName').textContent = 'Loading your profile…';
    $('profileEmail').textContent = '';
    $('profileSince').textContent = '';
    $('profileRole').textContent = 'FAN';
    $('profileStats').innerHTML = Array.from({ length: 4 }).map(() => `
      <div class="stat-cell"><div class="skeleton skeleton-line short"></div><div class="skeleton skeleton-line"></div></div>`).join('');
    $('profileMatches').innerHTML = '<div class="skeleton skeleton-line"></div><div class="skeleton skeleton-line short"></div>';
    $('profileRecent').innerHTML = '<div class="skeleton skeleton-line"></div><div class="skeleton skeleton-line"></div><div class="skeleton skeleton-line short"></div>';
  }

  function renderError(message) {
    $('profileError').textContent = `Couldn't load your profile: ${message || 'network error'}`;
    $('profileMatches').innerHTML = `
      <div class="empty-state small">
        <p class="empty-title">Stats unavailable</p>
        <p class="empty-text">${esc(message || 'Network error')}</p>
        <div class="home-board-cta"><button class="btn btn-primary small" type="button" id="profileRetry">Try again</button></div>
      </div>`;
    $('profileRecent').innerHTML = '';
    const btn = $('profileRetry');
    if (btn) btn.addEventListener('click', () => loadProfile(true));
  }

  function renderMatches(matches) {
    if (!matches.length) {
      return `
        <div class="empty-state small">
          <div class="empty-icon" aria-hidden="true">🎯</div>
          <p class="empty-title">No predictions yet</p>
          <p class="empty-text">Open the match centre and call the runs bucket for the next over — your matches and rank will show up here.</p>
          <div class="home-board-cta"><a class="btn btn-primary small" href="/match.html?match=demo#predictions">Make your first prediction →</a></div>
        </div>`;
    }
    return `
      <ul class="profile-list">
        ${matches.map(m => `
          <li class="profile-match-row">
            <div class="profile-match-main">
              <span class="profile-match-title">${esc(m.title)}</span>
              <span class="profile-match-sub">Rank #${m.rank} of ${m.totalFans} fan${m.totalFans === 1 ? '' : 's'} · ${m.exact} exact from ${m.predictions} pick${m.predictions === 1 ? '' : 's'}</span>
            </div>
            <div class="profile-match-side">
              <span class="profile-match-pts">${m.points}<small>pts</small></span>
              <a class="btn btn-ghost small" href="/match.html?match=${encodeURIComponent(m.matchId)}">Open match</a>
            </div>
          </li>`).join('')}
      </ul>`;
  }

  function renderRecent(recent) {
    if (!recent.length) {
      return `
        <div class="empty-state small">
          <p class="empty-title">No picks yet</p>
          <p class="empty-text">Predictions you lock will show up here with their status and points.</p>
        </div>`;
    }
    return `
      <ul class="profile-list">
        ${recent.map(r => {
          let chip;
          let sub;
          if (r.status === 'scored') {
            if (r.points === 10) chip = '<span class="status-chip exact">Exact · +10</span>';
            else if (r.points === 3) chip = '<span class="status-chip near">One away · +3</span>';
            else chip = '<span class="status-chip miss">Missed · 0</span>';
            sub = `${r.runsActual != null ? `${r.runsActual} runs in the over` : 'Scored'}`;
          } else {
            chip = '<span class="status-chip locked">Locked</span>';
            sub = 'Waiting for the over to start';
          }
          return `
            <li class="profile-recent-row">
              <div class="profile-recent-main">
                <span class="profile-recent-title">Innings ${r.innings}, over ${r.over} — called <strong>${esc(r.bucket)}</strong></span>
                <span class="profile-recent-sub">${esc(r.matchTitle)} · ${esc(fmtDateTime(r.createdAt))}</span>
              </div>
              <div class="profile-recent-side">
                ${chip}
                <span class="profile-recent-sub">${esc(sub)}</span>
              </div>
            </li>`;
        }).join('')}
      </ul>`;
  }

  function renderProfile(data) {
    lastData = data;
    lastUpdated = Date.now();
    $('profileGate').classList.add('hidden');
    $('profileContent').classList.remove('hidden');
    setHeroActions(true);
    $('profileError').textContent = '';

    const u = data.user;
    const t = data.totals;
    $('profileAvatar').textContent = initials(u.name);
    $('profileName').textContent = u.name;
    $('profileEmail').textContent = u.email;
    $('profileSince').textContent = u.createdAt ? `Fan since ${fmtDate(u.createdAt)}` : '';
    $('profileRole').textContent = (u.role || 'fan').toUpperCase();
    $('profileHeroSub').textContent = `Signed in as ${u.email}`;
    $('profileUpdated').textContent = 'Updated just now';

    $('profileStats').innerHTML = `
      <div class="stat-cell">
        <span class="stat-big">${t.points}</span>
        <span class="stat-small">career prediction points</span>
      </div>
      <div class="stat-cell">
        <span class="stat-big">${t.exact}</span>
        <span class="stat-small">exact bucket calls from ${t.scored} scored over${t.scored === 1 ? '' : 's'}</span>
      </div>
      <div class="stat-cell">
        <span class="stat-big">${Number(t.accuracy || 0).toFixed(1)}<span class="stat-unit">%</span></span>
        <span class="stat-small">accuracy — exact calls divided by scored picks</span>
      </div>
      <div class="stat-cell">
        <span class="stat-big">${t.predictions}</span>
        <span class="stat-small">${t.scored} scored · ${t.pending} pending</span>
      </div>`;
    $('profileMatches').innerHTML = renderMatches(data.matches || []);
    $('profileRecent').innerHTML = renderRecent(data.recent || []);
  }

  async function loadProfile(showSkeleton) {
    if (!KB.getUser()) { showGate(); return; }
    if (loading) return;
    loading = true;
    $('profileError').textContent = '';
    const btn = $('refreshProfile');
    if (btn) btn.disabled = true;
    if (showSkeleton || !lastData) renderSkeleton();

    try {
      const data = await KB.api('/api/me/stats');
      renderProfile(data);
    } catch (e) {
      if (e.status === 401) {
        KB.logout();
        showGate();
      } else {
        renderError(e.message || 'Network error');
        if (!lastData) {
          $('profileGate').classList.add('hidden');
          $('profileContent').classList.remove('hidden');
          setHeroActions(false);
          $('profileHeroSub').textContent = 'Profile unavailable';
          $('profileAvatar').textContent = '!';
          $('profileName').textContent = 'Could not load profile';
        }
      }
    } finally {
      loading = false;
      if (btn) btn.disabled = false;
    }
  }

  document.addEventListener('kb:auth', () => {
    if (KB.getUser()) loadProfile(true);
    else showGate();
  });

  $('refreshProfile')?.addEventListener('click', () => loadProfile(true));

  if (KB.getUser()) loadProfile(true);
  else showGate();
})();
