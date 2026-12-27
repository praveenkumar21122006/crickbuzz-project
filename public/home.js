/* Krikbuzz Live - home page */
(() => {
  'use strict';

  const KB = window.KB;
  const $ = (id) => document.getElementById(id);
  const esc = KB.escapeHtml;

  const featuredId = 'demo';
  let hero = { match: null, state: null, lastBall: null, lastSeq: -1, ws: null };
  let heroReconnectTimer = null;

  // ---------- hero card ----------
  function renderHeroLoading() {
    $('heroLiveCard').setAttribute('aria-busy', 'true');
    $('heroLiveCard').innerHTML = `
      <div class="skeleton skeleton-pill"></div>
      <div class="skeleton skeleton-title"></div>
      <div class="skeleton skeleton-score"></div>
      <div class="skeleton skeleton-line"></div>
      <div class="skeleton skeleton-line short"></div>`;
  }

  function renderHeroError(message) {
    $('heroLiveCard').setAttribute('aria-busy', 'false');
    $('heroLiveCard').innerHTML = `
      <div class="hero-card-head">
        <span class="status-pill error">OFFLINE</span>
        <span class="hero-card-id">#${esc(featuredId)}</span>
      </div>
      <h2 class="hero-card-title">Live match unavailable</h2>
      <p class="hero-error">${esc(message)}</p>
      <button class="btn btn-primary btn-full" type="button" id="heroRetry">Try again</button>`;
    const btn = $('heroRetry');
    if (btn) btn.addEventListener('click', () => loadHome());
  }

  function renderHeroCard(flash) {
    const m = hero.match;
    const s = hero.state;
    const card = $('heroLiveCard');
    if (!m || !s) return;
    card.setAttribute('aria-busy', 'false');
    const last = hero.lastBall;
    const lastText = last
      ? (last.commentary || `${last.batsman} vs ${last.bowler}, ${last.runsOffBat} run(s).`)
      : 'Waiting for the next delivery…';
    const live = (m.status || 'live') === 'live';
    card.innerHTML = `
      <div class="hero-card-head">
        <span class="status-pill ${live ? 'live' : 'done'}"><span class="pulse" aria-hidden="true"></span>${live ? 'LIVE NOW' : esc((m.status || '').toUpperCase())}</span>
        <span class="hero-card-id">#${esc(m.id)}</span>
      </div>
      <h2 class="hero-card-title">${esc(m.title)}</h2>
      <div class="hero-team-row">
        <span class="hero-batting">${esc(s.battingTeam)}</span>
        <span class="hero-vs">vs ${esc(s.bowlingTeam)}</span>
      </div>
      <div class="hero-score-row">
        <span class="hero-score${flash ? ' flash' : ''}" id="heroScore">${s.totalRuns}/${s.totalWickets}</span>
        <span class="hero-overs" id="heroOvers">(${esc(s.overs)} ov)</span>
      </div>
      <div class="hero-stats">
        <div><span>Run rate</span><strong id="heroRR">${Number(s.runRate || 0).toFixed(2)}</strong></div>
        <div><span>Innings</span><strong id="heroInnings">${s.innings}</strong></div>
        <div><span>Balls bowled</span><strong>${s.legalBalls != null ? esc(s.legalBalls) : '—'}</strong></div>
      </div>
      <div class="hero-lastball">
        <span class="last-ball-label">Last ball</span>
        <span class="hero-lastball-text" id="heroLastBall">${esc(lastText)}</span>
      </div>
      <a class="btn btn-primary btn-full btn-lg" href="/match.html?match=${encodeURIComponent(m.id)}">Watch live ball by ball →</a>`;
  }

  async function loadFeatured(match) {
    renderHeroLoading();
    try {
      const detail = await KB.api(`/api/matches/${encodeURIComponent(match.id)}`);
      const m = detail.match;
      m.id = m.id || m.matchId || match.id;
      const ballsData = await KB.api(`/api/matches/${encodeURIComponent(m.id)}/balls?since=-1`);
      const balls = ballsData.balls || [];
      const last = balls.length ? balls[balls.length - 1] : null;
      hero.match = m;
      hero.state = m.state;
      hero.lastBall = last;
      hero.lastSeq = last ? last.seq : -1;
      renderHeroCard(false);
      connectHeroWS(m.id, hero.lastSeq);
    } catch (e) {
      renderHeroError(e.message || 'Could not reach the match server.');
    }
  }

  function connectHeroWS(matchId, since) {
    if (hero.ws) {
      hero.ws.onclose = null;
      try { hero.ws.close(); } catch {}
      hero.ws = null;
    }
    if (!('WebSocket' in window)) return;
    const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
    const ws = new WebSocket(`${proto}//${location.host}/ws?matchId=${encodeURIComponent(matchId)}&since=${encodeURIComponent(String(since))}`);
    hero.ws = ws;

    ws.onmessage = (ev) => {
      let msg;
      try { msg = JSON.parse(ev.data); } catch { return; }
      if (!msg || !msg.type) return;
      if (msg.type === 'ball' && msg.matchId === matchId) {
        hero.state = msg.state || hero.state;
        hero.lastBall = msg;
        hero.lastSeq = msg.seq || hero.lastSeq;
        renderHeroCard(true);
        updateGridScore(msg);
      } else if (msg.type === 'commentary' && msg.matchId === matchId) {
        if (hero.lastBall && msg.seq === hero.lastBall.seq) {
          hero.lastBall.commentary = msg.commentary;
          const el = $('heroLastBall');
          if (el) el.textContent = msg.commentary;
        }
      }
    };

    ws.onclose = () => {
      if (hero.ws !== ws) return;
      hero.ws = null;
      if (heroReconnectTimer) return;
      heroReconnectTimer = setTimeout(() => {
        heroReconnectTimer = null;
        revalidateHero(matchId);
      }, 4000);
    };
  }

  async function revalidateHero(matchId) {
    // catch up missed balls on the hero card after a dropped connection
    try {
      const since = hero.lastSeq;
      const data = await KB.api(`/api/matches/${encodeURIComponent(matchId)}/balls?since=${encodeURIComponent(String(since))}`);
      const missed = data.balls || [];
      if (missed.length) {
        const last = missed[missed.length - 1];
        const detail = await KB.api(`/api/matches/${encodeURIComponent(matchId)}`);
        const dm = detail.match;
        dm.id = dm.id || dm.matchId || matchId;
        hero.state = dm.state;
        hero.match = dm;
        hero.lastBall = last;
        hero.lastSeq = last.seq;
        renderHeroCard(true);
      }
      connectHeroWS(matchId, hero.lastSeq);
    } catch {
      if (!heroReconnectTimer) {
        heroReconnectTimer = setTimeout(() => { heroReconnectTimer = null; revalidateHero(matchId); }, 5000);
      }
    }
  }

  // ---------- matches grid ----------
  function matchCard(m) {
    const live = (m.status || 'live') === 'live';
    return `
      <article class="card match-card" data-match="${esc(m.id)}">
        <div class="match-card-top">
          <span class="status-pill ${live ? 'live' : 'done'}"><span class="pulse" aria-hidden="true"></span>${live ? 'LIVE' : esc((m.status || '').toUpperCase())}</span>
          <span class="match-card-id">#${esc(m.id)}</span>
        </div>
        <h3 class="match-card-title">${esc(m.title)}</h3>
        <p class="match-card-teams">${esc(m.teamA)} <span>vs</span> ${esc(m.teamB)}</p>
        <div class="match-card-score">
          <span class="mcs-team">${esc(m.battingTeam || '')}</span>
          <span class="mcs-score">${esc(m.score || '—')}</span>
        </div>
        <div class="match-card-foot">
          <span class="match-card-note">Innings ${esc(m.currentInnings || 1)} · 1 ball / 3s</span>
          <a class="btn btn-primary small" href="/match.html?match=${encodeURIComponent(m.id)}">Open match centre →</a>
        </div>
      </article>`;
  }

  function renderMatchGrid(matches) {
    const grid = $('matchGrid');
    $('matchCount').textContent = `${matches.length} match${matches.length === 1 ? '' : 'es'}`;
    if (!matches.length) {
      grid.innerHTML = `
        <div class="card empty-state" style="grid-column:1/-1">
          <div class="empty-icon" aria-hidden="true">🏏</div>
          <p class="empty-title">No matches on right now</p>
          <p class="empty-text">The always-live demo match starts automatically with the server. Check back in a moment.</p>
        </div>`;
      return;
    }
    grid.innerHTML = matches.map(matchCard).join('');
  }

  function updateGridScore(msg) {
    if (!msg.matchId || !msg.state) return;
    const card = document.querySelector(`.match-card[data-match="${CSS.escape(msg.matchId)}"]`);
    if (!card) return;
    const s = msg.state;
    const scoreEl = card.querySelector('.mcs-score');
    const teamEl = card.querySelector('.mcs-team');
    if (teamEl) teamEl.textContent = s.battingTeam || '';
    if (scoreEl) scoreEl.textContent = `${s.totalRuns}/${s.totalWickets} (${s.overs} ov)`;
  }

  async function refreshGrid() {
    try {
      const data = await KB.api('/api/matches');
      renderMatchGrid(data.matches || []);
    } catch { /* keep last grid on transient failures */ }
  }

  // ---------- top fans ----------
  function renderTopFans(rows) {
    const el = $('homeBoard');
    if (!rows || !rows.length) {
      el.innerHTML = `
        <div class="empty-state small">
          <div class="empty-icon" aria-hidden="true">🏆</div>
          <p class="empty-title">Nobody on the board yet</p>
          <p class="empty-text">Be the first fan to call an over. Sign in, open the match and lock a prediction before the next over starts.</p>
          <div class="home-board-cta">
            <a class="btn btn-primary small" href="/match.html?match=${encodeURIComponent(featuredId)}">Make the first prediction →</a>
          </div>
        </div>`;
      return;
    }
    el.innerHTML = `
      <ol class="home-board-list">
        ${rows.map(r => `
          <li class="home-board-row">
            <span class="lb-rank ${r.rank === 1 ? 'gold' : r.rank === 2 ? 'silver' : r.rank === 3 ? 'bronze' : ''}">${r.rank}</span>
            <span class="home-board-who">
              <span class="home-board-name">${esc(r.name)}</span>
              <span class="home-board-sub">${r.exact} exact · ${r.predictions} pick${r.predictions === 1 ? '' : 's'}</span>
            </span>
            <span class="home-board-pts">${r.points}<small>pts</small></span>
          </li>`).join('')}
      </ol>`;
  }

  async function loadTopFans(matchId) {
    try {
      const data = await KB.api(`/api/matches/${encodeURIComponent(matchId)}/leaderboard`);
      renderTopFans((data.leaderboard || []).slice(0, 5));
    } catch {
      $('homeBoard').innerHTML = `
        <div class="empty-state small">
          <p class="empty-title">Leaderboard unavailable</p>
          <p class="empty-text">We couldn't load the prediction standings right now. <button class="btn btn-ghost small" type="button" id="retryFans">Try again</button></p>
        </div>`;
      const btn = $('retryFans');
      if (btn) btn.addEventListener('click', () => loadTopFans(matchId));
    }
  }

  // ---------- CTA reflects auth state ----------
  function updateCta() {
    const user = KB.getUser();
    const wrap = $('ctaSignupWrap');
    if (!wrap) return;
    if (user) {
      wrap.innerHTML = `
        <a class="btn btn-primary btn-lg" href="/match.html?match=demo">You're in, ${esc(user.name)} → Play now</a>
        <a class="btn btn-ghost btn-lg" href="/leaderboard.html?match=demo">View leaderboard</a>`;
    } else {
      wrap.innerHTML = `
        <button class="btn btn-primary btn-lg" type="button" data-auth-open="signup">Create free account</button>
        <a class="btn btn-ghost btn-lg" href="/match.html?match=demo">Watch live</a>`;
    }
  }

  // ---------- boot ----------
  async function loadHome() {
    try {
      const data = await KB.api('/api/matches');
      const matches = data.matches || [];
      renderMatchGrid(matches);
      const match = matches.find(m => m.id === 'demo') || matches.find(m => m.status === 'live') || matches[0];
      if (!match) {
        renderHeroError('No live match right now.');
        renderTopFans([]);
        return;
      }
      await loadFeatured(match);
      loadTopFans(match.id);
    } catch (e) {
      $('matchCount').textContent = 'Offline';
      $('matchGrid').innerHTML = `
        <div class="card empty-state" style="grid-column:1/-1" role="alert">
          <div class="empty-icon" aria-hidden="true">📡</div>
          <p class="empty-title">Can't reach the match server</p>
          <p class="empty-text">${esc(e.message || 'Network error')}. Make sure the Krikbuzz server is running, then try again.</p>
          <div class="home-board-cta"><button class="btn btn-primary small" type="button" id="retryHome">Retry</button></div>
        </div>`;
      const btn = $('retryHome');
      if (btn) btn.addEventListener('click', loadHome);
      renderHeroError(e.message || 'Could not reach the match server.');
      $('homeBoard').innerHTML = `<p class="muted">Leaderboard will appear once the server is back.</p>`;
    }
  }

  document.addEventListener('kb:auth', updateCta);
  updateCta();
  loadHome();
  setInterval(refreshGrid, 15000);
})();
