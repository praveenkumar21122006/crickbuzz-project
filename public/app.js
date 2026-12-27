(() => {
  'use strict';

  // ---------- state ----------
  const params = new URLSearchParams(location.search);
  const MATCH_ID = params.get('match') || 'demo';
  const LS_TOKEN = 'krikbuzz_token';
  const LS_USER = 'krikbuzz_user';
  const lsSeqKey = (id) => `krikbuzz_lastSeq_${id}`;

  let token = localStorage.getItem(LS_TOKEN) || '';
  let currentUser = null;
  try { currentUser = JSON.parse(localStorage.getItem(LS_USER) || 'null'); } catch { currentUser = null; }
  let lastSeq = parseInt(localStorage.getItem(lsSeqKey(MATCH_ID)) || '-1', 10);
  if (Number.isNaN(lastSeq)) lastSeq = -1;
  let ws = null;
  let wsReconnectTimer = null;
  let wsIntentionalClose = false;
  let reconnectDelay = 1000;
  let balls = [];
  let ballSeqSet = new Set();
  let selectedBucket = null;
  let authMode = 'login';

  // ---------- elements ----------
  const $ = (id) => document.getElementById(id);
  const connDot = $('connDot');
  const connText = $('connText');
  const matchTitle = $('matchTitle');
  const matchSub = $('matchSub');
  const matchStatus = $('matchStatus');
  const battingTeam = $('battingTeam');
  const scoreRuns = $('scoreRuns');
  const scoreOvers = $('scoreOvers');
  const runRate = $('runRate');
  const inningsNum = $('inningsNum');
  const thisOver = $('thisOver');
  const lastBallText = $('lastBallText');
  const feed = $('feed');
  const feedEmpty = $('feedEmpty');
  const feedMeta = $('feedMeta');
  const predictTarget = $('predictTarget');
  const predictNote = $('predictNote');
  const predictStatus = $('predictStatus');
  const myPredictions = $('myPredictions');
  const leaderboardEl = $('leaderboard');
  const chatLog = $('chatLog');
  const chatEmpty = $('chatEmpty');
  const chatNote = $('chatNote');
  const askAnswerText = $('askAnswerText');
  const pulseCommentary = $('pulseCommentary');
  const pulseSync = $('pulseSync');
  const authModal = $('authModal');

  // ---------- helpers ----------
  function escapeHtml(s) {
    return String(s ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function fmtTime(iso) {
    try {
      const d = new Date(iso);
      return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
    } catch { return ''; }
  }

  function api(path, opts = {}) {
    const headers = Object.assign({ 'Content-Type': 'application/json' }, opts.headers || {});
    if (token) headers['Authorization'] = 'Bearer ' + token;
    return fetch(path, Object.assign({}, opts, { headers })).then(async (res) => {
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
    });
  }

  function setConn(status, text) {
    connDot.className = 'conn-dot ' + (status === 'ok' ? 'ok' : status === 'bad' ? 'bad' : '');
    connText.textContent = text;
    pulseSync.textContent = status === 'ok'
      ? 'Connected live. If you drop off, missed balls replay automatically.'
      : text;
  }

  function setAuthUI() {
    const chip = $('userChip');
    if (currentUser) {
      chip.innerHTML = `
        <a class="user-name" href="/profile.html" title="Open your fan profile">${escapeHtml(currentUser.name)}</a>
        <span class="user-role">${escapeHtml(currentUser.role)}</span>
        <button class="btn btn-ghost small" id="logoutBtn" type="button">Log out</button>
      `;
      $('logoutBtn').addEventListener('click', logout);
    } else {
      chip.innerHTML = `<button class="btn btn-ghost" id="authBtn" type="button">Sign in</button>`;
      $('authBtn').addEventListener('click', () => openAuth('login'));
    }
  }

  function saveAuth(t, user) {
    token = t;
    currentUser = user;
    localStorage.setItem(LS_TOKEN, token);
    localStorage.setItem(LS_USER, JSON.stringify(user));
    setAuthUI();
  }

  function logout() {
    token = '';
    currentUser = null;
    localStorage.removeItem(LS_TOKEN);
    localStorage.removeItem(LS_USER);
    setAuthUI();
    renderMyPredictions([]);
    chatNote.textContent = 'Signed out.';
    chatNote.className = 'form-note';
  }

  function openAuth(mode) {
    authMode = mode;
    updateAuthMode();
    authModal.classList.remove('hidden');
    $('authError').textContent = '';
    setTimeout(() => (mode === 'signup' ? $('authName') : $('authEmail')).focus(), 50);
  }
  function closeAuth() { authModal.classList.add('hidden'); }
  function updateAuthMode() {
    document.querySelectorAll('.auth-tab').forEach(btn => {
      btn.classList.toggle('active', btn.dataset.auth === authMode);
    });
    $('nameField').style.display = authMode === 'signup' ? '' : 'none';
    $('authTitle').textContent = authMode === 'signup' ? 'Create your fan account' : 'Sign in to play along';
    $('authSubmit').textContent = authMode === 'signup' ? 'Create account' : 'Sign in';
    $('authPassword').autocomplete = authMode === 'signup' ? 'new-password' : 'current-password';
  }

  // ---------- rendering ----------
  function updateScoreboard(state, match) {
    if (match) {
      matchTitle.textContent = match.title || 'Live Match';
      matchSub.textContent = `${match.state?.battingTeam || ''} vs ${match.state?.bowlingTeam || ''}`.replace(/^ vs $/, 'Live cricket, ball by ball');
      matchStatus.textContent = (match.status || 'live').toUpperCase();
    }
    if (!state) return;
    battingTeam.textContent = state.battingTeam || '—';
    scoreRuns.textContent = `${state.totalRuns ?? 0}/${state.totalWickets ?? 0}`;
    scoreOvers.textContent = `(${state.overs ?? '0.0'} ov)`;
    runRate.textContent = Number(state.runRate ?? 0).toFixed(2);
    inningsNum.textContent = String(state.innings ?? 1);
    updateOverTracker();
    updatePredictionTarget();
  }

  function updateOverTracker() {
    // show last 6 legal/balls of current innings as dots
    const last = balls[balls.length - 1];
    if (!last) { thisOver.textContent = '—'; return; }
    const inn = last.innings;
    const over = last.over;
    const overBalls = balls.filter(b => b.innings === inn && b.over === over);
    if (overBalls.length === 0) { thisOver.textContent = '—'; return; }
    thisOver.textContent = overBalls.map(b => {
      if (b.wicket) return 'W';
      if (b.extraType === 'wide') return 'Wd';
      if (b.extraType === 'noball') return 'Nb';
      return String(b.runsOffBat);
    }).join(' ');
  }

  function ballBadgeInfo(ball) {
    if (ball.wicket) return { cls: 'wicket', label: 'W' };
    if (ball.extraType === 'wide') return { cls: 'extra', label: 'Wd' };
    if (ball.extraType === 'noball') return { cls: 'extra', label: 'Nb' };
    if (ball.runsOffBat === 4) return { cls: 'four', label: '4' };
    if (ball.runsOffBat === 6) return { cls: 'six', label: '6' };
    return { cls: '', label: String(ball.runsOffBat) };
  }

  function renderFeed() {
    if (balls.length === 0) {
      feedMeta.textContent = '0 balls';
      feedEmpty.style.display = '';
      // remove ball items
      [...feed.querySelectorAll('.ball-item')].forEach(n => n.remove());
      return;
    }
    feedEmpty.style.display = 'none';
    // render newest first, cap DOM to the latest 60 balls
    const ordered = [...balls].sort((a,b) => b.seq - a.seq);
    const shown = ordered.slice(0, 60);
    feedMeta.textContent = balls.length > shown.length
      ? `${balls.length} balls · latest ${shown.length} shown`
      : `${balls.length} ball${balls.length === 1 ? '' : 's'}`;
    feed.innerHTML = shown.map(ball => {
      const badge = ballBadgeInfo(ball);
      const extra = ball.extras ? ` +${ball.extras} ${escapeHtml(ball.extraType || 'extra')}` : '';
      const wicket = ball.wicket ? ` • WICKET (${escapeHtml(ball.wicketType || 'out')})` : '';
      return `
        <article class="ball-item" data-seq="${ball.seq}">
          <div class="ball-badge ${badge.cls}">
            <span class="ball-over">${escapeHtml(ball.overNumber)}</span>
            <span class="ball-runs">${badge.label}</span>
          </div>
          <div class="ball-body">
            <div class="ball-top">
              <span class="ball-players">${escapeHtml(ball.batsman)} <span style="color:#7f8d84;font-weight:500">vs</span> ${escapeHtml(ball.bowler)}</span>
              <span class="ball-meta">Inn ${ball.innings} • Seq ${ball.seq}</span>
            </div>
            <div class="ball-commentary">${escapeHtml(ball.commentary || 'Commentary coming...')}</div>
            <div class="ball-score">${ball.runsOffBat} run${ball.runsOffBat === 1 ? '' : 's'}${extra}${wicket} • Score ${ball.totalRuns}/${ball.totalWickets}</div>
          </div>
        </article>
      `;
    }).join('');
  }

  function addOrUpdateBall(ball) {
    if (ball.type && ball.type !== 'ball') return;
    if (!ball.seq) return;
    if (ballSeqSet.has(ball.seq)) {
      // update (e.g. commentary upgrade)
      const idx = balls.findIndex(b => b.seq === ball.seq);
      if (idx >= 0) balls[idx] = Object.assign({}, balls[idx], ball);
    } else {
      ballSeqSet.add(ball.seq);
      balls.push(ball);
      balls.sort((a,b) => a.seq - b.seq);
    }
    if (ball.seq > lastSeq) {
      lastSeq = ball.seq;
      localStorage.setItem(lsSeqKey(MATCH_ID), String(lastSeq));
    }
    renderFeed();
    updateScoreboard(ball.state || computeLocalState(), null);
    lastBallText.textContent = ball.commentary || `${ball.batsman} vs ${ball.bowler}, ${ball.runsOffBat} run(s).`;
    pulseCommentary.textContent = ball.commentary || pulseCommentary.textContent;
    updateOverTracker();
  }

  function computeLocalState() {
    const last = balls[balls.length - 1];
    if (!last) return null;
    // compute roughly from balls
    const inn = last.innings;
    const innBalls = balls.filter(b => b.innings === inn);
    const legal = innBalls.filter(b => b.extraType == null).length;
    const overs = `${Math.floor(legal/6)}.${legal%6}`;
    const rr = (legal/6) > 0 ? (last.totalRuns / (legal/6)) : 0;
    return {
      innings: inn,
      battingTeam: null,
      bowlingTeam: null,
      totalRuns: last.totalRuns,
      totalWickets: last.totalWickets,
      overs,
      runRate: rr,
    };
  }

  function updatePredictionTarget() {
    const last = balls[balls.length - 1];
    let innings = 1;
    let nextOver = 0;
    if (last) {
      innings = last.innings;
      const legalInOver = balls.filter(b => b.innings === innings && b.over === last.over && b.extraType == null).length;
      nextOver = legalInOver >= 6 ? last.over + 1 : last.over;
      // if over already started (and not complete) you can only predict next over
      if (legalInOver > 0 && legalInOver < 6) {
        nextOver = last.over + 1;
        predictNote.textContent = `Over ${last.over} is in progress. Predict the runs bucket for over ${nextOver}.`;
      } else if (legalInOver >= 6) {
        predictNote.textContent = `Over ${last.over} is complete. Predict the runs bucket for over ${nextOver}.`;
      } else {
        predictNote.textContent = `Choose how many runs will be scored in over ${nextOver}.`;
      }
    } else {
      predictNote.textContent = 'Choose how many runs will be scored in over 0.';
    }
    predictTarget.textContent = `Innings ${innings}, Over ${nextOver}`;
    predictTarget.dataset.innings = String(innings);
    predictTarget.dataset.over = String(nextOver);
  }

  function renderLeaderboard(items) {
    if (!items || items.length === 0) {
      leaderboardEl.innerHTML = `
        <div class="empty-state small">
          <p class="empty-title">No predictions yet</p>
          <p class="empty-text">Make the first call on the next over.</p>
        </div>`;
      return;
    }
    leaderboardEl.innerHTML = items.map((r) => `
      <div class="lb-row ${r.rank === 1 ? 'top' : ''}">
        <div class="lb-rank">${r.rank}</div>
        <div>
          <div class="lb-name">${escapeHtml(r.name)}</div>
          <div class="lb-sub">${r.exact} exact • ${r.predictions} picks</div>
        </div>
        <div>
          <div class="lb-points">${r.points}</div>
          <div class="lb-pts-label">pts</div>
        </div>
      </div>
    `).join('');
  }

  function renderMyPredictions(items) {
    if (!currentUser) {
      myPredictions.innerHTML = `<p class="muted">Sign in to see your predictions.</p>`;
      return;
    }
    if (!items || items.length === 0) {
      myPredictions.innerHTML = `<p class="muted">No predictions yet. Pick a bucket for the next over.</p>`;
      return;
    }
    myPredictions.innerHTML = items.slice().reverse().slice(0, 12).map(p => {
      let ptsLabel = 'Pending';
      let cls = 'pending';
      if (p.status === 'scored') {
        ptsLabel = `+${p.points} pts`;
        cls = p.points === 10 ? 'win' : p.points === 3 ? 'partial' : 'lose';
      }
      const actual = p.runsActual != null ? ` • actual ${p.runsActual} (${bucketForRuns(p.runsActual)})` : '';
      return `
        <div class="pred-row">
          <div>
            <div class="pred-main">Innings ${p.innings}, Over ${p.over} — <strong>${escapeHtml(p.bucket)}</strong></div>
            <div class="pred-sub">${escapeHtml(p.status)}${actual}</div>
          </div>
          <div class="pred-points ${cls}">${ptsLabel}</div>
        </div>`;
    }).join('');
  }

  function bucketForRuns(runs) {
    if (runs <= 5) return '0-5';
    if (runs <= 10) return '6-10';
    return '11+';
  }

  function renderChat(messages) {
    if (!messages || messages.length === 0) {
      chatEmpty.style.display = '';
      [...chatLog.querySelectorAll('.chat-msg')].forEach(n => n.remove());
      return;
    }
    chatEmpty.style.display = 'none';
    chatLog.innerHTML = messages.map(m => {
      const mine = currentUser && m.userId === currentUser.id;
      return `
        <div class="chat-msg ${mine ? 'mine' : ''}">
          <div class="chat-top">
            <span class="chat-user">${escapeHtml(m.userName || 'Fan')}</span>
            <span class="chat-time">${fmtTime(m.createdAt)}</span>
          </div>
          <div class="chat-text">${escapeHtml(m.text)}</div>
        </div>`;
    }).join('');
    chatLog.scrollTop = chatLog.scrollHeight;
  }

  function appendChatMessage(m) {
    // keep simple: re-fetch or append
    chatEmpty.style.display = 'none';
    const mine = currentUser && m.userId === currentUser.id;
    const el = document.createElement('div');
    el.className = `chat-msg ${mine ? 'mine' : ''}`;
    el.innerHTML = `
      <div class="chat-top">
        <span class="chat-user">${escapeHtml(m.userName || 'Fan')}</span>
        <span class="chat-time">${fmtTime(m.createdAt)}</span>
      </div>
      <div class="chat-text">${escapeHtml(m.text)}</div>`;
    chatLog.appendChild(el);
    chatLog.scrollTop = chatLog.scrollHeight;
  }

  // ---------- data loading ----------
  async function loadMatch() {
    const data = await api(`/api/matches/${encodeURIComponent(MATCH_ID)}`);
    const match = data.match;
    updateScoreboard(match.state, match);
    // load existing balls so UI isn't empty before WS replay
    const ballsData = await api(`/api/matches/${encodeURIComponent(MATCH_ID)}/balls?since=-1`);
    (ballsData.balls || []).forEach(b => {
      if (!ballSeqSet.has(b.seq)) {
        ballSeqSet.add(b.seq);
        balls.push(b);
        if (b.seq > lastSeq) lastSeq = b.seq;
      }
    });
    balls.sort((a,b) => a.seq - b.seq);
    localStorage.setItem(lsSeqKey(MATCH_ID), String(lastSeq));
    renderFeed();
    if (balls.length > 0) {
      const last = balls[balls.length - 1];
      lastBallText.textContent = last.commentary || `${last.batsman} vs ${last.bowler}, ${last.runsOffBat} run(s).`;
      pulseCommentary.textContent = last.commentary || pulseCommentary.textContent;
      updateScoreboard(match.state, match);
    }
    updateOverTracker();
    updatePredictionTarget();
  }

  async function loadLeaderboard() {
    try {
      const data = await api(`/api/matches/${encodeURIComponent(MATCH_ID)}/leaderboard`);
      renderLeaderboard(data.leaderboard || []);
    } catch (e) {
      leaderboardEl.innerHTML = `<p class="muted">Could not load leaderboard.</p>`;
    }
  }

  async function loadMyPredictions() {
    if (!currentUser) { renderMyPredictions([]); return; }
    try {
      const data = await api(`/api/matches/${encodeURIComponent(MATCH_ID)}/predictions/me`);
      renderMyPredictions(data.predictions || []);
    } catch (e) {
      // ignore
    }
  }

  async function loadChat() {
    try {
      const data = await api(`/api/matches/${encodeURIComponent(MATCH_ID)}/chat`);
      renderChat(data.messages || []);
    } catch (e) {
      // ignore
    }
  }

  // ---------- websocket ----------
  function connectWS() {
    if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) return;
    wsIntentionalClose = false;
    const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
    const url = `${proto}//${location.host}/ws?matchId=${encodeURIComponent(MATCH_ID)}&since=${encodeURIComponent(String(lastSeq))}`;
    setConn('pending', lastSeq >= 0 ? 'Reconnecting...' : 'Connecting...');
    ws = new WebSocket(url);

    ws.onopen = () => {
      reconnectDelay = 1000;
      setConn('ok', 'Live');
    };

    ws.onmessage = (ev) => {
      let msg;
      try { msg = JSON.parse(ev.data); } catch { return; }
      if (!msg || !msg.type) return;

      if (msg.type === 'hello') {
        if (typeof msg.latestSeq === 'number' && lastSeq > msg.latestSeq) {
          // Server sequence is behind ours (fresh server / new demo cycle): resync
          // instead of waiting forever for balls that will never arrive.
          balls = [];
          ballSeqSet = new Set();
          lastSeq = msg.latestSeq;
          localStorage.setItem(lsSeqKey(MATCH_ID), String(lastSeq));
          renderFeed();
          loadMatch().catch(() => {});
          loadLeaderboard();
        }
        if (msg.state) updateScoreboard(msg.state, null);
        return;
      }
      if (msg.type === 'ball') {
        addOrUpdateBall(msg);
        return;
      }
      if (msg.type === 'commentary') {
        // upgrade commentary for an existing ball
        const idx = balls.findIndex(b => b.seq === msg.seq);
        if (idx >= 0) {
          balls[idx].commentary = msg.commentary;
          renderFeed();
          const last = balls[balls.length - 1];
          if (last && last.seq === msg.seq) {
            lastBallText.textContent = msg.commentary;
            pulseCommentary.textContent = msg.commentary;
          }
        }
        return;
      }
      if (msg.type === 'chat') {
        appendChatMessage(msg);
        return;
      }
      if (msg.type === 'over_complete') {
        // refresh leaderboard/predictions because scoring happened
        loadLeaderboard();
        loadMyPredictions();
        predictStatus.textContent = `Over ${msg.over} done: ${msg.runs} runs (${msg.bucket}). Predictions scored.`;
        predictStatus.className = 'predict-status ok';
        updatePredictionTarget();
        return;
      }
      if (msg.type === 'prediction') {
        // light refresh
        loadLeaderboard();
        return;
      }
    };

    ws.onclose = () => {
      if (wsIntentionalClose) return;
      setConn('bad', `Disconnected. Reconnecting...`);
      scheduleReconnect();
    };

    ws.onerror = () => {
      setConn('bad', 'Connection issue. Reconnecting...');
      // onclose will handle reconnect
    };
  }

  function scheduleReconnect() {
    if (wsReconnectTimer) return;
    wsReconnectTimer = setTimeout(() => {
      wsReconnectTimer = null;
      connectWS();
    }, reconnectDelay);
    reconnectDelay = Math.min(reconnectDelay * 1.7, 8000);
  }

  // ---------- actions ----------
  async function submitPrediction() {
    if (!currentUser) {
      predictStatus.textContent = 'Sign in to make a prediction.';
      predictStatus.className = 'predict-status err';
      openAuth('login');
      return;
    }
    if (!selectedBucket) {
      predictStatus.textContent = 'Pick a runs bucket first.';
      predictStatus.className = 'predict-status err';
      return;
    }
    const innings = parseInt(predictTarget.dataset.innings || '1', 10);
    const over = parseInt(predictTarget.dataset.over || '0', 10);
    predictStatus.textContent = 'Locking prediction...';
    predictStatus.className = 'predict-status';
    try {
      await api(`/api/matches/${encodeURIComponent(MATCH_ID)}/predictions`, {
        method: 'POST',
        body: JSON.stringify({ innings, over, bucket: selectedBucket })
      });
      predictStatus.textContent = `Locked: ${selectedBucket} for innings ${innings}, over ${over}.`;
      predictStatus.className = 'predict-status ok';
      loadMyPredictions();
      loadLeaderboard();
    } catch (e) {
      predictStatus.textContent = e.message || 'Could not save prediction.';
      predictStatus.className = 'predict-status err';
      if (e.status === 401) openAuth('login');
    }
  }

  async function sendChat(text) {
    if (!currentUser) {
      chatNote.textContent = 'Sign in to join the chat.';
      chatNote.className = 'form-note err';
      openAuth('login');
      return;
    }
    chatNote.textContent = 'Sending...';
    chatNote.className = 'form-note';
    try {
      await api(`/api/matches/${encodeURIComponent(MATCH_ID)}/chat`, {
        method: 'POST',
        body: JSON.stringify({ text })
      });
      $('chatInput').value = '';
      chatNote.textContent = '';
    } catch (e) {
      chatNote.textContent = e.message || 'Message failed.';
      chatNote.className = 'form-note err';
      if (e.status === 401) openAuth('login');
    }
  }

  async function askQuestion(question) {
    askAnswerText.textContent = 'Checking the match data...';
    try {
      const data = await api(`/api/matches/${encodeURIComponent(MATCH_ID)}/ask`, {
        method: 'POST',
        body: JSON.stringify({ question })
      });
      askAnswerText.textContent = data.answer || 'No answer.';
    } catch (e) {
      askAnswerText.textContent = e.message || 'Could not get an answer.';
    }
  }

  // ---------- wiring ----------
  function wireUI() {
    // tabs
    const activateTab = (name) => {
      const tab = document.querySelector(`.tab[data-tab="${name}"]`);
      if (!tab) return;
      document.querySelectorAll('.tab').forEach(t => {
        t.classList.toggle('active', t === tab);
        t.setAttribute('aria-selected', t === tab ? 'true' : 'false');
      });
      document.querySelectorAll('.panel').forEach(p => p.classList.add('hidden'));
      const panel = document.getElementById('panel-' + name);
      if (panel) panel.classList.remove('hidden');
      if (name === 'predictions') { loadMyPredictions(); loadLeaderboard(); }
      if (name === 'chat') { loadChat(); }
    };
    document.querySelectorAll('.tab').forEach(tab => {
      tab.addEventListener('click', () => activateTab(tab.dataset.tab));
    });
    // open a specific tab straight from the URL hash (e.g. #ask, #predictions, #chat)
    const hashTab = (location.hash || '').replace('#', '');
    if (['feed', 'predictions', 'chat', 'ask'].includes(hashTab)) activateTab(hashTab);

    // auth
    $('authBtn')?.addEventListener('click', () => openAuth('login'));
    $('closeAuth').addEventListener('click', closeAuth);
    authModal.addEventListener('click', (e) => { if (e.target === authModal) closeAuth(); });
    document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeAuth(); });
    document.querySelectorAll('.auth-tab').forEach(btn => {
      btn.addEventListener('click', () => { authMode = btn.dataset.auth; updateAuthMode(); });
    });
    $('authForm').addEventListener('submit', async (e) => {
      e.preventDefault();
      $('authError').textContent = '';
      const email = $('authEmail').value.trim();
      const password = $('authPassword').value;
      const name = $('authName').value.trim();
      try {
        const path = authMode === 'signup' ? '/api/auth/signup' : '/api/auth/login';
        const payload = authMode === 'signup' ? { email, password, name } : { email, password };
        const data = await api(path, { method: 'POST', body: JSON.stringify(payload) });
        saveAuth(data.token, data.user);
        closeAuth();
        loadMyPredictions();
        chatNote.textContent = `Signed in as ${data.user.name}.`;
        chatNote.className = 'form-note ok';
      } catch (err) {
        $('authError').textContent = err.message || 'Authentication failed.';
      }
    });

    // prediction buckets
    document.querySelectorAll('.bucket-btn').forEach(btn => {
      btn.addEventListener('click', () => {
        selectedBucket = btn.dataset.bucket;
        document.querySelectorAll('.bucket-btn').forEach(b => b.classList.toggle('selected', b === btn));
        predictStatus.textContent = `Selected ${selectedBucket}. Lock it before the over starts.`;
        predictStatus.className = 'predict-status';
      });
    });
    $('submitPrediction').addEventListener('click', submitPrediction);

    // chat
    $('chatForm').addEventListener('submit', async (e) => {
      e.preventDefault();
      const text = $('chatInput').value.trim();
      if (!text) return;
      await sendChat(text);
    });

    // ask
    $('askForm').addEventListener('submit', async (e) => {
      e.preventDefault();
      const q = $('askInput').value.trim();
      if (!q) return;
      await askQuestion(q);
    });
    document.querySelectorAll('[data-q]').forEach(btn => {
      btn.addEventListener('click', () => {
        $('askInput').value = btn.dataset.q;
        askQuestion(btn.dataset.q);
      });
    });

    $('refreshLeaderboard').addEventListener('click', loadLeaderboard);

    // If user is stored, validate token silently
    if (token) {
      api('/api/auth/me').then(d => {
        if (d && d.user) { currentUser = d.user; localStorage.setItem(LS_USER, JSON.stringify(d.user)); setAuthUI(); loadMyPredictions(); }
      }).catch(() => {
        // token invalid
        logout();
      });
    }
  }

  function syncNavLinks() {
    document.querySelectorAll('a[data-match-link], a[href^="/match.html"], a[href^="/leaderboard.html"], a[href^="/stats.html"], a[href^="/insights.html"]').forEach(a => {
      const raw = a.dataset.matchLink || a.getAttribute('href') || '';
      const base = raw.split('?')[0].split('#')[0];
      if (!base) return;
      const hashPart = a.dataset.matchHash || (raw.includes('#') ? '#' + raw.split('#')[1] : '');
      a.setAttribute('href', base + '?match=' + encodeURIComponent(MATCH_ID) + hashPart);
    });
  }

  async function init() {
    setAuthUI();
    syncNavLinks();
    wireUI();
    try {
      await loadMatch();
    } catch (e) {
      matchTitle.textContent = 'Could not load match';
      matchSub.textContent = e.message || 'Check that the server is running.';
      setConn('bad', 'Error');
    }
    loadLeaderboard();
    loadChat();
    loadMyPredictions();
    connectWS();

    // periodic refresh as a safety net (leaderboard/chat) - WS handles live feed
    setInterval(() => { loadLeaderboard(); }, 15000);
    setInterval(() => { if (!document.getElementById('panel-chat').classList.contains('hidden')) loadChat(); }, 10000);
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
