/* Krikbuzz Live - leaderboard page */
(() => {
  'use strict';

  const KB = window.KB;
  const $ = (id) => document.getElementById(id);
  const esc = KB.escapeHtml;

  const params = new URLSearchParams(location.search);
  const MATCH_ID = params.get('match') || 'demo';

  let lastRows = [];
  let hasLoaded = false;
  let lastUpdated = 0;
  let loading = false;

  function renderSkeleton() {
    $('lbBoard').setAttribute('aria-busy', 'true');
    $('lbBoard').innerHTML = `
      <div class="lb-head" aria-hidden="true"><span>Rank</span><span>Fan</span><span>Exact</span><span>Picks</span><span>Points</span></div>
      <div class="skeleton skeleton-line"></div>
      <div class="skeleton skeleton-line"></div>
      <div class="skeleton skeleton-line short"></div>`;
  }

  function renderEmpty() {
    $('lbBoard').setAttribute('aria-busy', 'false');
    $('lbBoard').innerHTML = `
      <div class="empty-state">
        <div class="empty-icon" aria-hidden="true">🏆</div>
        <p class="empty-title">No predictions yet — the board is wide open</p>
        <p class="empty-text">Predictions lock as soon as an over starts. Open the match centre and make the first call to claim rank 1.</p>
        <div class="home-board-cta">
          <a class="btn btn-primary" href="/match.html?match=${encodeURIComponent(MATCH_ID)}#predictions">Make the first prediction →</a>
        </div>
      </div>`;
  }

  function renderError(message) {
    $('lbBoard').setAttribute('aria-busy', 'false');
    $('lbBoard').innerHTML = `
      <div class="empty-state" role="alert">
        <div class="empty-icon" aria-hidden="true">📡</div>
        <p class="empty-title">Couldn't load the leaderboard</p>
        <p class="empty-text">${esc(message || 'Network error')}</p>
        <div class="home-board-cta">
          <button class="btn btn-primary" type="button" id="lbRetry">Try again</button>
        </div>
      </div>`;
    const btn = $('lbRetry');
    if (btn) btn.addEventListener('click', () => loadLeaderboard(true));
  }

  function renderBoard(rows) {
    $('lbBoard').setAttribute('aria-busy', 'false');
    if (!rows || !rows.length) { renderEmpty(); return; }
    const me = KB.getUser();
    $('lbBoard').innerHTML = `
      <div class="lb-head" aria-hidden="true"><span>Rank</span><span>Fan</span><span>Exact</span><span>Picks</span><span>Points</span></div>
      <ol class="lb-rows">
        ${rows.map(r => {
          const mine = me && r.userId === me.id;
          const rankCls = r.rank === 1 ? 'gold' : r.rank === 2 ? 'silver' : r.rank === 3 ? 'bronze' : '';
          return `
            <li class="lb-board-row${mine ? ' mine' : ''}">
              <span class="lb-rank ${rankCls}">${r.rank}</span>
              <span class="lb-fan">
                <span class="lb-name">${esc(r.name)}${mine ? ' <span class="you-pill">you</span>' : ''}</span>
                <span class="lb-sub">${r.points === 0 ? 'No points yet' : `${r.exact} of ${r.predictions} exact`}</span>
              </span>
              <span class="lb-col-num lb-col-exact" title="Exact bucket hits">${r.exact}</span>
              <span class="lb-col-num lb-col-picks" title="Predictions locked">${r.predictions}</span>
              <span class="lb-col-pts"><strong>${r.points}</strong><small>pts</small></span>
            </li>`;
        }).join('')}
      </ol>`;
  }

  async function loadLeaderboard(showSkeleton) {
    if (loading) return;
    loading = true;
    const btn = $('refreshLb');
    btn.disabled = true;
    $('lbError').textContent = '';
    if (showSkeleton || !hasLoaded) renderSkeleton();

    try {
      const [matchData, lbData] = await Promise.all([
        KB.api(`/api/matches/${encodeURIComponent(MATCH_ID)}`),
        KB.api(`/api/matches/${encodeURIComponent(MATCH_ID)}/leaderboard`),
      ]);
      const m = matchData.match;
      const s = m.state;
      $('lbMatchTitle').textContent = m.title;
      $('lbMatchSub').textContent = `${s.battingTeam} ${s.totalRuns}/${s.totalWickets} (${s.overs} ov) · Run rate ${Number(s.runRate || 0).toFixed(2)} · Innings ${s.innings}`;
      $('lbLivePill').textContent = (m.status || 'live').toUpperCase();
      document.title = `Leaderboard · ${m.title} · Krikbuzz Live`;

      lastRows = lbData.leaderboard || [];
      hasLoaded = true;
      lastUpdated = Date.now();
      renderBoard(lastRows);
      updateUpdatedLabel();
    } catch (e) {
      $('lbError').textContent = `Couldn't refresh the leaderboard: ${e.message || 'network error'}`;
      if (!hasLoaded) {
        $('lbMatchTitle').textContent = 'Leaderboard unavailable';
        renderError(e.message || 'Network error');
      }
    } finally {
      loading = false;
      btn.disabled = false;
    }
  }

  function updateUpdatedLabel() {
    const el = $('lbUpdated');
    if (!lastUpdated) return;
    const secs = Math.floor((Date.now() - lastUpdated) / 1000);
    el.textContent = secs < 2 ? 'Updated just now' : `Updated ${secs}s ago · auto every 10s`;
  }

  function applyMatchLinks() {
    document.querySelectorAll('a[data-match-link]').forEach(a => {
      a.href = `${a.dataset.matchLink}?match=${encodeURIComponent(MATCH_ID)}` + (a.dataset.matchHash || '');
    });
  }

  document.addEventListener('kb:auth', () => {
    if (hasLoaded) renderBoard(lastRows);
  });

  // boot
  applyMatchLinks();
  loadLeaderboard(true);
  setInterval(() => loadLeaderboard(false), 10000);
  setInterval(updateUpdatedLabel, 1000);
})();
