/* Krikbuzz Live - match stats & scorecard page */
(() => {
  'use strict';

  const KB = window.KB;
  const $ = (id) => document.getElementById(id);
  const esc = KB.escapeHtml;
  const MATCH_ID = new URLSearchParams(location.search).get('match') || 'demo';

  let hasLoaded = false;
  let loading = false;
  let lastUpdated = 0;

  function skeletonStrip() {
    return Array.from({ length: 6 }).map(() => `
      <div class="stat-cell">
        <div class="skeleton skeleton-line short"></div>
        <div class="skeleton skeleton-line"></div>
      </div>`).join('');
  }

  function renderSkeleton() {
    $('scorecard').setAttribute('aria-busy', 'true');
    $('scorecard').innerHTML = `
      <div class="card sc-card">
        <div class="skeleton skeleton-title"></div>
        <div class="skeleton skeleton-line"></div>
        <div class="skeleton skeleton-line"></div>
        <div class="skeleton skeleton-line short"></div>
      </div>
      <div class="card sc-card">
        <div class="skeleton skeleton-title"></div>
        <div class="skeleton skeleton-line"></div>
        <div class="skeleton skeleton-line short"></div>
      </div>`;
    $('momentum').innerHTML = `
      <div class="card momentum-card">
        <div class="skeleton skeleton-line short"></div>
        <div class="skeleton skeleton-score"></div>
      </div>`;
  }

  function renderError(message) {
    $('scorecard').setAttribute('aria-busy', 'false');
    $('scorecard').innerHTML = `
      <div class="card empty-state">
        <div class="empty-icon" aria-hidden="true">📡</div>
        <p class="empty-title">Couldn't load the scorecard</p>
        <p class="empty-text">${esc(message || 'Network error')}</p>
        <div class="home-board-cta"><button class="btn btn-primary" type="button" id="statsRetry">Try again</button></div>
      </div>`;
    $('momentum').innerHTML = '';
    const btn = $('statsRetry');
    if (btn) btn.addEventListener('click', () => loadStats(true));
  }

  function renderStrip(sc) {
    const s = sc.state;
    const inn = sc.innings.length ? sc.innings[sc.innings.length - 1] : null;
    const tiles = [
      { big: `${s.totalRuns}<span class="stat-unit">/${s.totalWickets}</span>`, small: `${esc(s.battingTeam || '')} batting` },
      { big: `${esc(s.overs)}`, small: `overs · RR ${Number(s.runRate || 0).toFixed(2)}` },
      { big: inn ? `${inn.fours + inn.sixes}` : '—', small: inn ? `${inn.fours} fours · ${inn.sixes} sixes` : 'boundaries' },
      { big: inn ? `${inn.dotBalls}` : '—', small: 'dot balls this innings' },
      { big: inn ? `${inn.extras}` : '—', small: 'extras (wides & no-balls)' },
      { big: `${s.innings}`, small: `innings vs ${esc(s.bowlingTeam || '')}` },
    ];
    $('statsStrip').innerHTML = tiles.map(t => `
      <div class="stat-cell">
        <span class="stat-big">${t.big}</span>
        <span class="stat-small">${t.small}</span>
      </div>`).join('');
  }

  function battingTable(inn) {
    if (!inn.batting.length) return '<p class="sc-none">No batting data recorded yet.</p>';
    return `
      <div class="table-wrap">
        <table class="score-table" aria-label="Batting — ${esc(inn.battingTeam)}, innings ${inn.innings}">
          <thead>
            <tr><th scope="col">Batter</th><th scope="col">R</th><th scope="col">B</th><th scope="col">4s</th><th scope="col">6s</th><th scope="col">SR</th></tr>
          </thead>
          <tbody>
            ${inn.batting.map(b => `
              <tr>
                <td class="st-name-cell">
                  <span class="st-player">${esc(b.name)}</span>
                  <span class="st-status">${b.out ? `out · ${esc(b.dismissal || 'wicket')}` : 'not out'}</span>
                </td>
                <td class="st-strong">${b.runs}</td>
                <td>${b.balls}</td>
                <td>${b.fours}</td>
                <td>${b.sixes}</td>
                <td>${Number(b.strikeRate || 0).toFixed(1)}</td>
              </tr>`).join('')}
          </tbody>
        </table>
      </div>`;
  }

  function bowlingTable(inn) {
    if (!inn.bowling.length) return '<p class="sc-none">No bowling data recorded yet.</p>';
    return `
      <div class="table-wrap">
        <table class="score-table" aria-label="Bowling — ${esc(inn.bowlingTeam)}, innings ${inn.innings}">
          <thead>
            <tr><th scope="col">Bowler</th><th scope="col">O</th><th scope="col">R</th><th scope="col">W</th><th scope="col">Econ</th></tr>
          </thead>
          <tbody>
            ${inn.bowling.map(b => `
              <tr>
                <td class="st-name-cell"><span class="st-player">${esc(b.name)}</span></td>
                <td>${esc(b.overs)}</td>
                <td>${b.runs}</td>
                <td class="st-strong">${b.wickets}</td>
                <td>${Number(b.economy || 0).toFixed(2)}</td>
              </tr>`).join('')}
          </tbody>
        </table>
      </div>`;
  }

  function renderScorecard(sc) {
    $('scorecard').setAttribute('aria-busy', 'false');
    if (!sc.innings.length) {
      $('scorecard').innerHTML = `
        <div class="card empty-state">
          <div class="empty-icon" aria-hidden="true">🏏</div>
          <p class="empty-title">Waiting for the first ball</p>
          <p class="empty-text">The batting and bowling scorecard will fill in as soon as the innings starts.</p>
        </div>`;
      return;
    }
    $('scorecard').innerHTML = sc.innings.map(inn => `
      <article class="card sc-card">
        <div class="sc-head">
          <div>
            <p class="eyebrow">Innings ${inn.innings}</p>
            <h3 class="sc-team">${esc(inn.battingTeam)} <span>${inn.runs}/${inn.wickets}</span></h3>
            <p class="sc-sub">${esc(inn.overs)} overs · RR ${Number(inn.runRate || 0).toFixed(2)} · ${inn.fours} fours · ${inn.sixes} sixes · ${inn.dotBalls} dots · ${inn.extras} extras</p>
          </div>
          <span class="panel-meta">vs ${esc(inn.bowlingTeam)}</span>
        </div>
        <h4 class="sc-subhead">Batting</h4>
        ${battingTable(inn)}
        <h4 class="sc-subhead">Bowling</h4>
        ${bowlingTable(inn)}
      </article>`).join('');
  }

  function renderMomentum(sc) {
    const withOvers = sc.innings.filter(inn => inn.overByOver && inn.overByOver.length);
    if (!withOvers.length) {
      $('momentum').innerHTML = `
        <div class="card empty-state small">
          <p class="empty-title">No overs to chart yet</p>
          <p class="empty-text">Runs per over will appear here once the first over is bowled.</p>
        </div>`;
      return;
    }
    $('momentum').innerHTML = withOvers.map(inn => {
      const overs = inn.overByOver;
      const maxRuns = Math.max(1, ...overs.map(o => o.runs));
      const big = overs.reduce((a, b) => (b.runs > a.runs ? b : a), overs[0]);
      return `
        <div class="card momentum-card">
          <div class="panel-head compact">
            <div>
              <p class="eyebrow">Runs per over</p>
              <h3 class="panel-title">${esc(inn.battingTeam)} — innings ${inn.innings}</h3>
            </div>
            <span class="panel-meta">Peak: over ${big.over} · ${big.runs} runs</span>
          </div>
          <div class="over-chart" role="img" aria-label="Bar chart of runs per over for ${esc(inn.battingTeam)}: ${overs.map(o => `over ${o.over} ${o.runs} runs`).join(', ')}">
            ${overs.map(o => `
              <div class="oc-col" title="Over ${o.over}: ${o.runs} run${o.runs === 1 ? '' : 's'}${o.wickets ? `, ${o.wickets} wicket${o.wickets === 1 ? '' : 's'}` : ''}">
                <span class="oc-val">${o.runs}</span>
                <div class="oc-bar-wrap">
                  <div class="oc-bar${o.wickets ? ' has-wicket' : ''}${o.runs === maxRuns && o.runs > 0 ? ' big' : ''}" style="height:${Math.max(5, Math.round((o.runs / maxRuns) * 100))}%"></div>
                </div>
                <span class="oc-label">${o.over}</span>
              </div>`).join('')}
          </div>
          <p class="chart-legend">
            <span><i class="lg-dot" aria-hidden="true"></i> runs in over</span>
            <span><i class="lg-dot wkt" aria-hidden="true"></i> wicket in over</span>
            <span class="chart-axis-note">number under each bar = over</span>
          </p>
        </div>`;
    }).join('');
  }

  function updateUpdatedLabel() {
    const el = $('statsUpdated');
    if (!lastUpdated) return;
    const secs = Math.floor((Date.now() - lastUpdated) / 1000);
    el.textContent = secs < 2 ? 'Updated just now · auto every 10s' : `Updated ${secs}s ago · auto every 10s`;
  }

  async function loadStats(showSkeleton) {
    if (loading) return;
    loading = true;
    const btn = $('refreshStats');
    if (btn) btn.disabled = true;
    $('statsError').textContent = '';
    if (showSkeleton || !hasLoaded) renderSkeleton();

    try {
      const sc = await KB.api(`/api/matches/${encodeURIComponent(MATCH_ID)}/scorecard`);
      hasLoaded = true;
      lastUpdated = Date.now();
      $('statsMatchTitle').textContent = sc.title;
      $('statsMatchSub').textContent = `${sc.state.battingTeam} ${sc.state.totalRuns}/${sc.state.totalWickets} in ${sc.state.overs} overs · Innings ${sc.state.innings} · Run rate ${Number(sc.state.runRate || 0).toFixed(2)}`;
      $('statsLivePill').textContent = (sc.status || 'live').toUpperCase();
      document.title = `Match stats · ${sc.title} · Krikbuzz Live`;
      renderStrip(sc);
      renderScorecard(sc);
      renderMomentum(sc);
      updateUpdatedLabel();
    } catch (e) {
      $('statsError').textContent = `Couldn't refresh match stats: ${e.message || 'network error'}`;
      if (!hasLoaded) {
        $('statsMatchTitle').textContent = 'Match stats unavailable';
        renderError(e.message || 'Network error');
      }
    } finally {
      loading = false;
      if (btn) btn.disabled = false;
    }
  }

  $('refreshStats')?.addEventListener('click', () => loadStats(true));
  document.addEventListener('kb:auth', () => {});

  $('statsStrip').innerHTML = skeletonStrip();
  KB.applyMatchLinks(MATCH_ID);
  loadStats(true);
  setInterval(() => loadStats(false), 10000);
  setInterval(updateUpdatedLabel, 1000);
})();
