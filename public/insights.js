/* Krikbuzz Live - match insights page (grounded stories) */
(() => {
  'use strict';

  const KB = window.KB;
  const $ = (id) => document.getElementById(id);
  const esc = KB.escapeHtml;
  const MATCH_ID = new URLSearchParams(location.search).get('match') || 'demo';

  let hasLoaded = false;
  let loading = false;
  let lastUpdated = 0;

  function renderSkeleton() {
    $('insightsGrid').setAttribute('aria-busy', 'true');
    const card = `
      <div class="card story-card">
        <div class="skeleton skeleton-pill"></div>
        <div class="skeleton skeleton-title"></div>
        <div class="skeleton skeleton-line"></div>
        <div class="skeleton skeleton-line"></div>
        <div class="skeleton skeleton-line short"></div>
      </div>`;
    $('insightsGrid').innerHTML = Array.from({ length: 3 }).map(() => card).join('');
  }

  function renderError(message) {
    $('insightsGrid').setAttribute('aria-busy', 'false');
    $('insightsGrid').innerHTML = `
      <div class="card empty-state" style="grid-column: 1 / -1">
        <div class="empty-icon" aria-hidden="true">📡</div>
        <p class="empty-title">Couldn't load match insights</p>
        <p class="empty-text">${esc(message || 'Network error')}</p>
        <div class="home-board-cta"><button class="btn btn-primary" type="button" id="insightsRetry">Try again</button></div>
      </div>`;
    const btn = $('insightsRetry');
    if (btn) btn.addEventListener('click', () => loadInsights(true));
  }

  function renderStories(data) {
    const stories = data.stories || [];
    $('insightsGrid').setAttribute('aria-busy', 'false');
    if (!stories.length) {
      $('insightsGrid').innerHTML = `
        <div class="card empty-state" style="grid-column: 1 / -1">
          <div class="empty-icon" aria-hidden="true">📰</div>
          <p class="empty-title">No insights yet</p>
          <p class="empty-text">Stories are written from the stored ball data. They'll appear as soon as the match gets going.</p>
        </div>`;
      return;
    }
    $('insightsGrid').innerHTML = stories.map(s => `
      <article class="card story-card">
        <div class="story-head">
          <span class="story-icon" aria-hidden="true">${esc(s.icon || '📰')}</span>
          <span class="story-tag">${esc(s.tag || 'Insight')}</span>
        </div>
        <h3 class="story-title">${esc(s.title || '')}</h3>
        <p class="story-body">${esc(s.body || '')}</p>
        <div class="story-stat">${esc(s.stat || '')}</div>
      </article>`).join('');
  }

  function updateUpdatedLabel() {
    const el = $('insightsUpdated');
    if (!lastUpdated) return;
    const secs = Math.floor((Date.now() - lastUpdated) / 1000);
    el.textContent = secs < 2 ? 'Updated just now · auto every 10s' : `Updated ${secs}s ago · auto every 10s`;
  }

  async function loadInsights(showSkeleton) {
    if (loading) return;
    loading = true;
    const btn = $('refreshInsights');
    if (btn) btn.disabled = true;
    $('insightsError').textContent = '';
    if (showSkeleton || !hasLoaded) renderSkeleton();

    try {
      const data = await KB.api(`/api/matches/${encodeURIComponent(MATCH_ID)}/insights`);
      hasLoaded = true;
      lastUpdated = Date.now();
      $('insightsMatchTitle').textContent = data.title;
      $('insightsMatchSub').textContent = data.lastSeq
        ? `Grounded in stored ball data · latest ball #${data.lastSeq} · Innings and score update every 10 seconds`
        : 'Grounded in stored ball data · waiting for the first ball';
      $('insightsLivePill').textContent = (data.status || 'live').toUpperCase();
      document.title = `Insights · ${data.title} · Krikbuzz Live`;
      renderStories(data);
      updateUpdatedLabel();
    } catch (e) {
      $('insightsError').textContent = `Couldn't refresh match insights: ${e.message || 'network error'}`;
      if (!hasLoaded) {
        $('insightsMatchTitle').textContent = 'Match insights unavailable';
        renderError(e.message || 'Network error');
      }
    } finally {
      loading = false;
      if (btn) btn.disabled = false;
    }
  }

  $('refreshInsights')?.addEventListener('click', () => loadInsights(true));
  KB.applyMatchLinks(MATCH_ID);
  loadInsights(true);
  setInterval(() => loadInsights(false), 10000);
  setInterval(updateUpdatedLabel, 1000);
})();
