(function () {
  'use strict';

  const state = {
    data: null,
    activeTab: 'progress',
    settingsDirty: false,
    inventoryFilter: 'All',
    inventorySearch: '',
    loading: false,
  };

  const $ = (id) => document.getElementById(id);
  const esc = (value) => String(value == null ? '' : value)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');

  function safeIconUrl(url) {
    if (!url) return '';
    try {
      const parsed = new URL(url, window.location.href);
      const host = parsed.hostname.toLowerCase();
      if (parsed.protocol !== 'https:' || !(host === 'kick.com' || host.endsWith('.kick.com'))) return '';
      return parsed.href;
    } catch (err) {
      return '';
    }
  }

  function isSafeGithubUrl(url) {
    if (!url) return false;
    try {
      const parsed = new URL(url, window.location.href);
      const host = parsed.hostname.toLowerCase();
      return parsed.protocol === 'https:' && (host === 'github.com' || host.endsWith('.github.com'));
    } catch (err) {
      return false;
    }
  }

  function renderVersion(info) {
    if (!info) return;
    const current = String(info.version || info.current || '').replace(/^v/i, '');
    const versionEl = $('appVersion');
    if (versionEl) versionEl.textContent = current ? `v${current}` : 'unknown';
    const updateEl = $('updateAvailable');
    if (updateEl) {
      if (info.update_available && isSafeGithubUrl(info.release_url)) {
        updateEl.href = info.release_url;
        const latest = String(info.latest || info.latest_tag || '').replace(/^v/i, '');
        const latestEl = $('latestVersion');
        if (latestEl) latestEl.textContent = latest ? `v${latest}` : 'new release';
        updateEl.title = info.latest_name ? `Open ${info.latest_name}` : 'Open latest release';
        updateEl.classList.remove('hidden');
        updateEl.classList.add('inline-flex');
      } else {
        updateEl.classList.add('hidden');
        updateEl.classList.remove('inline-flex');
      }
    }
    const githubEl = $('githubLink');
    if (githubEl && isSafeGithubUrl(info.github_url)) githubEl.href = info.github_url;
  }

  async function loadVersion() {
    try {
      renderVersion(await api('/api/version'));
    } catch (_) {
      // Version footer is optional; leave static fallback link in place.
    }
  }

  function showToast(message, type = 'info') {
    const container = $('toastContainer');
    if (!container) return;
    const toast = document.createElement('div');
    const accent =
      type === 'success' ? 'border-kick-green text-kick-green' :
      type === 'error' ? 'border-kick-red text-[#FCA5A5]' :
      type === 'warn' ? 'border-kick-amber text-[#FCD34D]' :
      'border-kick-border text-kick-text';
    toast.className = `pointer-events-auto px-4 py-2.5 rounded-md bg-kick-card border ${accent} text-xs font-medium flex items-center gap-2`;
    toast.textContent = message;
    container.appendChild(toast);
    setTimeout(() => {
      toast.style.opacity = '0';
      toast.style.transition = 'opacity 200ms ease';
      setTimeout(() => toast.remove(), 220);
    }, 3400);
  }

  async function api(path, options = {}) {
    const response = await fetch(path, {
      cache: 'no-store',
      headers: options.body ? { 'Content-Type': 'application/json' } : {},
      ...options,
      body: options.body ? JSON.stringify(options.body) : undefined,
    });
    let data = {};
    try { data = await response.json(); } catch (_) { data = {}; }
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
    return data;
  }

  function status() {
    return (state.data && state.data.status) || {};
  }

  function settings() {
    return (state.data && state.data.settings) || {};
  }

  function fmtCountdown(totalSec) {
    const total = Math.max(0, Math.floor(totalSec));
    const hrs = Math.floor(total / 3600);
    const mins = Math.floor((total % 3600) / 60);
    const secs = total % 60;
    const pad = (n) => String(n).padStart(2, '0');
    return hrs > 0 ? `${hrs}h ${pad(mins)}m` : `${pad(mins)}:${pad(secs)}`;
  }

  function fmtNumber(n) {
    const value = Number(n) || 0;
    return value.toLocaleString('en-US');
  }

  function fmtDate(unix) {
    if (!unix) return '-';
    const d = new Date(unix * 1000);
    if (isNaN(d.getTime())) return '-';
    const pad = (n) => String(n).padStart(2, '0');
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }

  function pauseUntil() {
    const raw = Number(settings().paused_until || 0);
    return isNaN(raw) ? 0 : raw;
  }

  function isPaused() {
    const until = pauseUntil();
    return until === -1 || (until > 0 && until * 1000 > Date.now());
  }

  function pauseRemainingSec() {
    const until = pauseUntil();
    if (until === -1) return 0;
    return Math.max(0, Math.floor(until - Date.now() / 1000));
  }

  // -------------------- TABS --------------------
  function setActiveTab(tabName) {
    state.activeTab = tabName;
    document.querySelectorAll('.tab-panel').forEach((panel) => {
      panel.classList.toggle('hidden', panel.id !== `tab-${tabName}`);
    });
    const apply = (btn, mobile) => {
      const active = btn.dataset.tab === tabName;
      if (mobile) {
        btn.classList.toggle('border-kick-green', active);
        btn.classList.toggle('text-kick-text', active);
        btn.classList.toggle('border-transparent', !active);
        btn.classList.toggle('text-kick-muted', !active);
      } else {
        btn.classList.toggle('border-kick-green', active);
        btn.classList.toggle('text-kick-text', active);
        btn.classList.toggle('border-transparent', !active);
        btn.classList.toggle('text-kick-muted', !active);
      }
    };
    document.querySelectorAll('.nav-tab').forEach((btn) => apply(btn, false));
    document.querySelectorAll('.nav-tab-mobile').forEach((btn) => apply(btn, true));
    if (tabName === 'settings') renderConnections();
  }

  document.querySelectorAll('.nav-tab, .nav-tab-mobile').forEach((btn) => {
    btn.addEventListener('click', () => setActiveTab(btn.dataset.tab));
  });

  // -------------------- HEADER / BANNERS --------------------
  function renderHeader() {
    const s = status();
    const settingsData = settings();
    const connected = s.session_ok === true;
    const failed = s.session_ok === false;
    const paused = isPaused();
    const watchers = s.watching || [];
    const account = s.account || {};

    const dot = $('statusDot');
    const label = $('statusLabel');
    const user = $('statusUser');
    if (connected) {
      dot.className = 'w-2 h-2 rounded-full bg-kick-green shrink-0';
      label.className = 'text-kick-green font-medium';
      label.textContent = 'Connected';
    } else if (failed) {
      dot.className = 'w-2 h-2 rounded-full bg-kick-red shrink-0';
      label.className = 'text-kick-red font-medium';
      label.textContent = 'Disconnected';
    } else {
      dot.className = 'w-2 h-2 rounded-full bg-kick-amber shrink-0';
      label.className = 'text-kick-amber font-medium';
      label.textContent = 'Checking...';
    }
    user.textContent = account.username ? '@' + account.username : 'Kick account';

    const disconnectBanner = $('disconnectBanner');
    const bannerText = $('disconnectBannerText');
    if (failed) {
      const detail = s.error ? ` (${s.error})` : '';
      bannerText.innerHTML = `<strong class="font-semibold text-white">Connection lost:</strong> Kick session rejected or unavailable${esc(detail)}. Auto-claim and drop tracking are paused until the session is valid.`;
      disconnectBanner.classList.remove('hidden');
    } else {
      disconnectBanner.classList.add('hidden');
    }

    const pausedBanner = $('pausedBanner');
    const pausedText = $('pausedBannerText');
    const pauseMainBtn = $('pauseMainBtn');
    const pauseBtnText = $('pauseBtnText');
    const pauseChevron = $('pauseChevron');
    if (paused) {
      pausedBanner.classList.remove('hidden');
      pauseMainBtn.className = 'flex items-center gap-1.5 px-3 py-1.5 rounded-md bg-kick-amber text-[#1A1202] text-xs font-semibold hover:bg-amber-400 transition-colors';
      pauseBtnText.textContent = 'Resume';
      pauseChevron.classList.add('hidden');
      const until = pauseUntil();
      pausedText.textContent = until === -1
        ? 'Miner paused until manually resumed'
        : `Miner paused - resumes in ${fmtCountdown(pauseRemainingSec())}`;
    } else {
      pausedBanner.classList.add('hidden');
      pauseMainBtn.className = 'flex items-center gap-1.5 px-3 py-1.5 rounded-md bg-kick-bg border border-kick-border hover:bg-kick-hover text-xs font-medium text-kick-text transition-colors';
      pauseBtnText.textContent = 'Pause';
      pauseChevron.classList.remove('hidden');
    }

    const watchingBadge = $('watchingStateBadge');
    if (failed) {
      watchingBadge.className = 'inline-flex items-center gap-1.5 px-2 py-0.5 rounded bg-[#2A1215] border border-[#7F1D1D] text-[11px] font-mono text-kick-red';
      watchingBadge.innerHTML = '<span class="w-1.5 h-1.5 rounded-full bg-kick-red"></span>HALTED';
    } else if (paused) {
      watchingBadge.className = 'inline-flex items-center gap-1.5 px-2 py-0.5 rounded bg-[#261D0D] border border-[#78350F] text-[11px] font-mono text-kick-amber';
      watchingBadge.innerHTML = '<span class="w-1.5 h-1.5 rounded-full bg-kick-amber"></span>PAUSED';
    } else if (!watchers.length) {
      watchingBadge.className = 'inline-flex items-center gap-1.5 px-2 py-0.5 rounded bg-kick-bg border border-kick-border text-[11px] font-mono text-kick-muted';
      watchingBadge.innerHTML = '<span class="w-1.5 h-1.5 rounded-full bg-kick-muted"></span>IDLE';
    } else {
      watchingBadge.className = 'inline-flex items-center gap-1.5 px-2 py-0.5 rounded bg-kick-bg border border-kick-border text-[11px] font-mono text-kick-green';
      watchingBadge.innerHTML = '<span class="w-1.5 h-1.5 rounded-full bg-kick-green"></span>LIVE';
    }

    // Settings account card + session badge.
    const avatar = $('accountAvatar');
    const accountName = $('accountUsername');
    const accountId = $('accountId');
    const sessionBadge = $('settingsSessionBadge');
    if (avatar) avatar.textContent = account.username ? account.username.slice(0, 2).toUpperCase() : '--';
    if (accountName) accountName.textContent = account.username ? '@' + account.username : 'Not signed in';
    if (accountId) accountId.textContent = 'Kick Account ID: ' + (account.id != null ? account.id : '-');
    if (sessionBadge) {
      if (connected) {
        sessionBadge.className = 'px-2 py-0.5 rounded bg-[#132610] border border-[#244D1B] text-[11px] font-mono text-kick-green';
        sessionBadge.textContent = 'Session Valid';
      } else if (failed) {
        sessionBadge.className = 'px-2 py-0.5 rounded bg-[#2A1215] border border-[#7F1D1D] text-[11px] font-mono text-kick-red';
        sessionBadge.textContent = 'Disconnected';
      } else {
        sessionBadge.className = 'px-2 py-0.5 rounded bg-[#261D0D] border border-[#78350F] text-[11px] font-mono text-kick-amber';
        sessionBadge.textContent = 'Checking';
      }
    }
    const apiInput = $('apiEndpointInput');
    if (apiInput) apiInput.value = window.location.origin + '/api';
  }

  // -------------------- PROGRESS: NOW WATCHING --------------------
  function pickReward(watcher) {
    const rewards = watcher.rewards || [];
    if (rewards.length) {
      const active = rewards.find((r) => !r.claimed);
      if (active) return { name: active.name, progress: active.progress || 0, required: active.required_units || 0, claimed: false };
      const first = rewards[0];
      return { name: first.name, progress: first.progress || 0, required: first.required_units || 0, claimed: true };
    }
    const cases = status().rewards || [];
    const activeCase = cases.find((r) => r.status !== 'claimed' && r.status !== 'claimable' && (r.progress || 0) < (r.threshold || 0)) || cases.find((r) => r.status === 'claimable');
    if (activeCase) {
      return { name: activeCase.name, progress: activeCase.progress || 0, required: activeCase.threshold || 0, claimed: activeCase.status === 'claimed' };
    }
    return null;
  }

  function renderNowWatching() {
    const s = status();
    const watchers = s.watching || [];
    const paused = isPaused();
    const watcher = paused ? null : watchers[0];
    const maxSlots = settings().max_campaigns || 1;
    const slotsText = $('activeSlotsText');
    if (slotsText) slotsText.textContent = `${paused ? 0 : watchers.length}/${maxSlots}`;

    const pingEl = $('lastPingText');
    if (pingEl) {
      if (s.session_ok === false) {
        pingEl.className = 'text-kick-red';
        pingEl.textContent = 'Session rejected';
      } else if (paused) {
        pingEl.className = 'text-kick-amber';
        pingEl.textContent = 'Idle (Paused)';
      } else if (s.updated) {
        const age = Math.max(0, Math.floor(Date.now() / 1000 - s.updated));
        pingEl.className = 'text-kick-green';
        pingEl.textContent = `${age}s ago (${s.session_ok ? '200 OK' : 'pending'})`;
      } else {
        pingEl.className = 'text-kick-muted';
        pingEl.textContent = 'Waiting';
      }
    }

    if (!watcher) {
      $('channelAvatar').textContent = '--';
      $('channelName').textContent = paused ? 'Paused' : 'Idle';
      $('channelGame').textContent = 'No campaign';
      $('channelTitle').textContent = s.idle_reason || 'No active campaign being watched.';
      $('channelViewers').textContent = '-';
      $('activeDropTitle').textContent = 'No active drop';
      $('activeDropCampaign').textContent = s.idle_reason || 'Waiting for a campaign or reward case';
      $('activeDropEta').textContent = '-';
      $('activeDropBar').style.width = '0%';
      $('activeDropMinutes').textContent = '0 / 0 min';
      $('activeDropPercent').textContent = '0%';
      return;
    }

    const slug = (watcher.url || '').split('/').filter(Boolean).pop() || 'channel';
    const displayName = decodeURIComponent(slug);
    const initials = displayName.replace(/[^a-zA-Z0-9]/g, '').slice(0, 2).toUpperCase() || '??';
    $('channelAvatar').textContent = initials;
    $('channelName').textContent = displayName;
    $('channelGame').textContent = watcher.game || 'Campaign';
    $('channelTitle').textContent = watcher.name + (watcher.fallback ? ' · fallback watch for reward cases' : ' · priority campaign');
    $('channelViewers').textContent = watcher.alive ? 'live' : 'stopped';

    const reward = pickReward(watcher);
    if (reward) {
      const progress = Number(reward.progress) || 0;
      const required = Number(reward.required) || 0;
      const pct = required > 0 ? Math.min(100, Math.round((progress / required) * 100)) : (reward.claimed ? 100 : 0);
      const remaining = Math.max(0, required - progress);
      $('activeDropTitle').textContent = reward.name;
      $('activeDropCampaign').textContent = watcher.name + (watcher.game ? ' · ' + watcher.game : '') + (watcher.fallback ? ' · fallback' : '');
      $('activeDropEta').textContent = reward.claimed || (required > 0 && remaining === 0) ? 'Ready' : (required > 0 ? `${remaining}m left` : '-');
      $('activeDropBar').style.width = `${pct}%`;
      $('activeDropMinutes').textContent = `${progress} / ${required} min`;
      $('activeDropPercent').textContent = `${pct}%`;
    } else {
      $('activeDropTitle').textContent = 'Watching for drops';
      $('activeDropCampaign').textContent = watcher.name + (watcher.game ? ' · ' + watcher.game : '');
      $('activeDropEta').textContent = '-';
      $('activeDropBar').style.width = '0%';
      $('activeDropMinutes').textContent = '0 / 0 min';
      $('activeDropPercent').textContent = '0%';
    }
  }

  // -------------------- PROGRESS: REWARDS --------------------
  function rewardKind(item) {
    const name = (item.name || '').toLowerCase();
    if (name.includes('daily')) return 'Daily';
    if (name.includes('weekly')) return 'Weekly';
    if (name.includes('christmas') || name.includes('winter') || name.includes('event')) return 'Event';
    if (item.recurrence === 'weekly') return 'Weekly';
    if (item.recurrence === 'daily') return 'Daily';
    return 'Event';
  }

  function rewardProgressText(item, pct) {
    const threshold = Number(item.threshold) || 0;
    const progress = Number(item.progress) || 0;
    if (threshold >= 240) {
      const p = (progress / 60).toFixed(1).replace(/\.0$/, '');
      const t = (threshold / 60).toFixed(1).replace(/\.0$/, '');
      return `${p} / ${t} hrs (${pct}%)`;
    }
    return `${progress} / ${threshold} min (${pct}%)`;
  }

  function renderRewards() {
    const container = $('rewardsProgressList');
    if (!container) return;
    const rewards = status().rewards || [];
    const settingsData = settings();
    const autoOn = settingsData.auto_claim_rewards !== false;
    if (!rewards.length) {
      container.innerHTML = '<div class="text-xs text-kick-dim">No active watch-time reward cases seen yet.</div>';
      return;
    }
    container.innerHTML = rewards.map((item) => {
      const kind = rewardKind(item);
      const threshold = Number(item.threshold) || 0;
      const progress = Number(item.progress) || 0;
      const pct = threshold > 0 ? Math.min(100, Math.round((progress / threshold) * 100)) : 0;
      const claimed = item.status === 'claimed';
      const claimable = item.status === 'claimable';
      const badgeClass = kind === 'Daily'
        ? 'bg-[#132610] text-kick-green border-[#244D1B]'
        : kind === 'Weekly'
          ? 'bg-[#0E222E] text-kick-sky border-[#1E465E]'
          : 'bg-[#291E0B] text-kick-amber border-[#593F12]';
      const barClass = kind === 'Weekly' ? 'bg-kick-sky' : kind === 'Event' ? 'bg-kick-amber' : 'bg-kick-green';
      let resetText = '';
      if (claimed) resetText = 'Completed';
      else if (item.ends_at) {
        const ms = new Date(item.ends_at).getTime() - Date.now();
        resetText = ms > 0 ? `Resets in ${fmtCountdown(ms / 1000)}` : 'Resetting';
      }
      let rightTop = autoOn ? 'Auto-claim ON' : 'Auto-claim OFF';
      if (claimed) {
        rightTop = '<span class="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-[#132610] border border-[#244D1B] text-[11px] font-mono text-kick-green"><svg class="w-3 h-3" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><polyline points="20 6 9 17 4 12"/></svg>Claimed</span>';
      } else if (claimable) {
        rightTop = '<span class="text-kick-amber">Claimable</span>';
      }
      const rewardIcon = safeIconUrl(item.icon);
      const winnerTypeLabels = {
        emote: 'Emote',
        badge: 'Badge',
        skin: 'Skin',
        card: 'Card',
        redeemable_code: 'Reward',
        kicks: 'Kick Gift',
        streak_recharge: 'Streak Recharge',
        watch_time: 'Watch Time',
      };
      const winnerType = String(item.winner_type || '').toLowerCase();
      const winnerTypeLabel = winnerTypeLabels[winnerType] || '';
      const winnerRarity = String(item.winner_rarity || '').trim();
      const winnerKind = winnerTypeLabel
        ? (winnerRarity ? `${winnerRarity.charAt(0).toUpperCase()}${winnerRarity.slice(1)} ` : '') + winnerTypeLabel
        : '';
      const winnerName = winnerType === 'watch_time'
        ? (item.winner || 'Watch time')
        : (item.winner_name || item.winner || '');
      const winnerHtml = claimed && (winnerName || rewardIcon || winnerKind)
        ? `<div class="flex items-center gap-2 mt-2">
            ${rewardIcon ? `<img src="${esc(rewardIcon)}" alt="" loading="lazy" class="w-8 h-11 rounded bg-kick-bg border border-kick-border object-contain p-0.5 shrink-0" />` : ''}
            <div class="min-w-0">
              ${winnerKind ? `<div class="text-[10px] font-mono uppercase tracking-wide text-kick-dim">${esc(winnerKind)}</div>` : ''}
              <div class="text-xs font-medium text-kick-text leading-snug break-words">${esc(winnerName)}</div>
            </div>
          </div>`
        : '';
      return `
        <div class="p-3.5 rounded-md bg-kick-bg border border-kick-border">
          <div class="flex items-center justify-between gap-2 mb-1.5">
            <div class="flex items-center gap-2 min-w-0">
              <span class="px-1.5 py-0.5 rounded text-[10px] font-mono font-semibold uppercase border ${badgeClass}">${esc(kind)}</span>
              <span class="text-sm font-medium text-kick-text truncate">${esc(item.name || 'Reward')}</span>
            </div>
            <span class="text-[11px] font-mono text-kick-muted shrink-0">${rightTop}</span>
          </div>
          <div class="w-full h-2 bg-kick-card border border-kick-border rounded-sm overflow-hidden my-2">
            <div class="h-full ${barClass}" style="width: ${claimed ? 100 : pct}%;"></div>
          </div>
          <div class="flex items-center justify-between text-xs font-mono tabular-nums gap-2">
            <span class="text-kick-text">${esc(rewardProgressText(item, claimed ? 100 : pct))}</span>
            <span class="text-kick-dim">${esc(resetText)}</span>
          </div>
          ${winnerHtml}
        </div>`;
    }).join('');
  }

  // -------------------- PROGRESS: QUEUE --------------------
  function renderQueue() {
    const container = $('dropsQueueList');
    const badge = $('queueCountBadge');
    if (!container) return;
    const queue = status().queue || [];
    if (badge) badge.textContent = queue.length;
    if (!queue.length) {
      container.innerHTML = '<div class="p-6 text-center text-xs text-kick-dim">No drops in queue. Add games in the Games tab to discover campaigns, or enable fallback games for watch-time rewards.</div>';
      return;
    }
    container.innerHTML = queue.map((item, idx) => {
      const progress = Number(item.progress) || 0;
      const required = Number(item.required) || 0;
      const pct = required > 0 ? Math.min(100, Math.round((progress / required) * 100)) : 0;
      const tagClass = item.tag === 'Fallback'
        ? 'bg-[#291E0B] text-kick-amber border-[#593F12]'
        : 'bg-[#0E222E] text-kick-sky border-[#1E465E]';
      const title = item.reward || item.name || 'Campaign';
      return `
        <div class="px-5 py-3.5 flex flex-col md:flex-row md:items-center justify-between gap-3 hover:bg-kick-hover transition-colors">
          <div class="flex items-center gap-3.5 min-w-0 flex-1">
            <span class="font-mono text-xs text-kick-dim w-6 shrink-0 tabular-nums">#${idx + 1}</span>
            <div class="min-w-0 flex-1">
              <div class="flex items-center gap-2 flex-wrap">
                <span class="text-sm font-medium text-kick-text truncate">${esc(title)}</span>
                <span class="px-1.5 py-0.5 rounded text-[10px] font-mono border ${tagClass}">${esc(item.tag || 'Priority')}</span>
              </div>
              <div class="text-xs text-kick-dim mt-0.5">${esc(item.name || '')}${item.game ? ' · ' + esc(item.game) : ''}</div>
            </div>
          </div>
          <div class="flex items-center justify-between md:justify-end gap-4 shrink-0">
            <div class="w-36 sm:w-44">
              <div class="flex items-center justify-between text-[11px] font-mono tabular-nums mb-1">
                <span class="text-kick-muted">${progress}/${required} min</span>
                <span class="text-kick-text">${item.claimed ? 'Claimed' : pct + '%'}</span>
              </div>
              <div class="w-full h-1.5 bg-kick-bg border border-kick-border rounded-sm overflow-hidden">
                <div class="h-full bg-kick-green" style="width: ${item.claimed ? 100 : pct}%;"></div>
              </div>
            </div>
            <div class="flex items-center gap-1">
              <button data-q-up="${idx}" ${idx === 0 ? 'disabled' : ''} class="p-1.5 rounded bg-kick-bg border border-kick-border text-kick-muted hover:text-kick-text disabled:opacity-30" title="Move Up">
                <svg class="w-3.5 h-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M18 15l-6-6-6 6"/></svg>
              </button>
              <button data-q-down="${idx}" ${idx === queue.length - 1 ? 'disabled' : ''} class="p-1.5 rounded bg-kick-bg border border-kick-border text-kick-muted hover:text-kick-text disabled:opacity-30" title="Move Down">
                <svg class="w-3.5 h-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M6 9l6 6 6-6"/></svg>
              </button>
              <button data-q-remove="${idx}" class="p-1.5 rounded bg-kick-bg border border-kick-border text-kick-muted hover:text-kick-red hover:border-[#7F1D1D]" title="Ignore Drop">
                <svg class="w-3.5 h-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>
              </button>
            </div>
          </div>
        </div>`;
    }).join('');

    const ids = queue.map((item) => item.id).filter(Boolean);
    container.querySelectorAll('[data-q-up]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const i = Number(btn.dataset.qUp);
        if (i <= 0) return;
        [ids[i - 1], ids[i]] = [ids[i], ids[i - 1]];
        try {
          await api('/api/queue', { method: 'POST', body: { action: 'reorder', ids } });
          showToast('Queue priority updated.', 'success');
          await loadState();
        } catch (e) { showToast(e.message || 'queue update failed', 'error'); }
      });
    });
    container.querySelectorAll('[data-q-down]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const i = Number(btn.dataset.qDown);
        if (i >= ids.length - 1) return;
        [ids[i + 1], ids[i]] = [ids[i], ids[i + 1]];
        try {
          await api('/api/queue', { method: 'POST', body: { action: 'reorder', ids } });
          showToast('Queue priority updated.', 'success');
          await loadState();
        } catch (e) { showToast(e.message || 'queue update failed', 'error'); }
      });
    });
    container.querySelectorAll('[data-q-remove]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const i = Number(btn.dataset.qRemove);
        const item = queue[i];
        if (!item || !item.id) return;
        try {
          await api('/api/queue', { method: 'POST', body: { action: 'remove', id: item.id } });
          showToast(`Ignored campaign "${item.name}".`, 'info');
          await loadState();
        } catch (e) { showToast(e.message || 'queue update failed', 'error'); }
      });
    });
  }

  // -------------------- INVENTORY --------------------
  function claimType(claim) {
    const combined = `${claim.campaign || ''} ${claim.recurrence || ''}`.toLowerCase();
    const isReward = claim.kind === 'reward' || claim.game === 'Kick Platform' || combined.includes('daily') || combined.includes('weekly') || combined.includes('christmas') || combined.includes('reward case');
    if (!isReward) return 'Drop';
    if (combined.includes('weekly')) return 'Weekly';
    if (combined.includes('daily')) return 'Daily';
    if (combined.includes('christmas') || combined.includes('winter') || combined.includes('event')) return 'Event';
    if (claim.recurrence === 'weekly') return 'Weekly';
    if (claim.recurrence === 'daily') return 'Daily';
    return 'Event';
  }

  function activeConnectionRequired(campaign) {
    const groups = (status().connections || {}).campaigns || [];
    const org = String(campaign.organization || '').toLowerCase();
    const url = campaign.connect_url || '';
    return groups.some((group) => group && group.required && (
      (url && group.connect_url === url) ||
      (org && String(group.organization || '').toLowerCase() === org)
    ));
  }

  function inventoryItems() {
    const claims = status().claims || [];
    const claimedDropKeys = new Set();
    claims.forEach((claim) => {
      if (claim.kind === 'drop' && claim.status === 'claimed') {
        claimedDropKeys.add(`${claim.campaign || ''}|${claim.reward || ''}`);
      }
    });
    const items = [];
    const drops = new Map();
    (status().drop_inventory || []).forEach((drop) => {
      if (drop && drop.id) drops.set(String(drop.id), { ...drop });
    });
    (status().watching || []).forEach((campaign) => {
      (campaign.rewards || []).forEach((reward) => {
        if (!reward || !reward.id) return;
        const key = String(reward.id);
        const prev = drops.get(key) || {};
        drops.set(key, {
          ...prev,
          id: key,
          name: reward.name || prev.name || 'Drop',
          icon: reward.icon || prev.icon || '',
          game: campaign.game || prev.game || '',
          campaign: campaign.name || prev.campaign || '',
          campaign_id: campaign.id || prev.campaign_id || '',
          organization: campaign.organization || prev.organization || '',
          connect_url: campaign.connect_url || prev.connect_url || '',
          progress: Number(reward.progress) || 0,
          required_units: Number(reward.required_units) || 0,
          claimed: Boolean(reward.claimed),
          claimed_at: reward.claimed_at || prev.claimed_at || null,
          updated: Math.floor(Date.now() / 1000),
        });
      });
    });
    drops.forEach((drop, id) => {
      const key = `${drop.campaign || ''}|${drop.name || ''}`;
      if (drop.claimed && claimedDropKeys.has(key)) return;
      const required = Number(drop.required_units) || 0;
      const progress = Number(drop.progress) || 0;
      const ready = required > 0 && progress >= required;
      let sync = 'Watching';
      if (drop.claimed) sync = 'Claimed';
      else if (activeConnectionRequired(drop)) sync = 'Connection Needed';
      else if (ready) sync = 'Ready';
      const progressLabel = required > 0 ? `${Math.floor(progress + 0.05)}/${required} min` : '';
      const claimedAt = Number(drop.claimed_at) || 0;
      items.push({
        id: `drop-${id}`,
        name: drop.name || 'Drop',
        icon: drop.icon || '',
        game: drop.game || '',
        type: 'Drop',
        date: drop.claimed ? (claimedAt ? fmtDate(claimedAt) : '-') : (progressLabel || 'Watching'),
        time: drop.claimed ? claimedAt : (Number(drop.updated) || 0),
        status: sync,
        detail: drop.claimed ? 'Claimed on Kick' : (progressLabel ? `Watch progress ${progressLabel}` : ''),
        connectUrl: drop.claimed ? '' : (drop.connect_url || ''),
        campaign: drop.campaign || '',
      });
    });
    claims.slice().reverse().forEach((claim, idx) => {
      const type = claimType(claim);
      const isReward = type !== 'Drop';
      let sync = 'Failed';
      if (claim.status === 'claimed') sync = 'Claimed';
      else if (claim.connect_url) sync = 'Pending Sync';
      const name = claim.reward || claim.campaign || 'Reward';
      const game = claim.game || (isReward ? 'Kick Platform' : (claim.campaign || 'Kick'));
      items.push({
        id: `${claim.time || 0}-${idx}`,
        name,
        icon: claim.icon || '',
        game,
        type,
        date: fmtDate(claim.time),
        time: Number(claim.time) || 0,
        status: sync,
        detail: claim.detail || '',
        connectUrl: claim.connect_url || '',
        campaign: claim.campaign || '',
      });
    });
    items.sort((a, b) => (b.time || 0) - (a.time || 0));
    return items;
  }

  function filteredInventory() {
    const q = state.inventorySearch.trim().toLowerCase();
    return inventoryItems().filter((item) => {
      const matchesType = state.inventoryFilter === 'All' || item.type === state.inventoryFilter;
      const matchesSearch = !q || item.name.toLowerCase().includes(q) || item.game.toLowerCase().includes(q) || item.campaign.toLowerCase().includes(q);
      return matchesType && matchesSearch;
    });
  }

  function renderInventory() {
    const all = inventoryItems();
    const total = all.filter((i) => i.status === 'Synced' || i.status === 'Claimed').length;
    const weekCutoff = Date.now() / 1000 - 7 * 24 * 3600;
    const week = all.filter((i) => (i.status === 'Synced' || i.status === 'Claimed') && i.time >= weekCutoff).length;
    const pending = all.filter((i) => i.status === 'Pending Sync' || i.status === 'Failed' || i.status === 'Connection Needed').length;
    const setText = (id, value) => { const el = $(id); if (el) el.textContent = value; };
    setText('statTotalClaimed', total);
    setText('statWeeklyClaimed', week);
    setText('statPendingSync', pending);
    setText('statTotalClaimed', total);

    const tbody = $('inventoryTableBody');
    const items = filteredInventory();
    if (!tbody) return;
    if (!items.length) {
      tbody.innerHTML = '<tr><td colspan="5" class="py-8 text-center text-xs text-kick-dim">No drops or claimed items match your filter.</td></tr>';
      return;
    }
    tbody.innerHTML = items.map((item) => {
      const typeBadge =
        item.type === 'Daily' ? 'bg-[#132610] text-kick-green border-[#244D1B]' :
        item.type === 'Weekly' ? 'bg-[#0E222E] text-kick-sky border-[#1E465E]' :
        item.type === 'Event' ? 'bg-[#291E0B] text-kick-amber border-[#593F12]' :
        'bg-kick-bg text-kick-muted border-kick-border';
      const statusClass =
        item.status === 'Synced' || item.status === 'Ready' ? 'text-kick-green' :
        item.status === 'Claimed' ? 'text-kick-text' :
        item.status === 'Failed' || item.status === 'Connection Needed' ? 'text-kick-red' :
        item.status === 'Watching' ? 'text-kick-muted' :
        'text-kick-amber';
      const statusTitle = item.detail ? ` title="${esc(item.detail)}"` : '';
      const nameExtra = item.connectUrl ? ` <a href="${esc(item.connectUrl)}" target="_blank" rel="noopener" class="text-kick-amber underline text-[11px]">Connect</a>` : '';
      const iconUrl = safeIconUrl(item.icon);
      const iconHtml = iconUrl
        ? `<img src="${esc(iconUrl)}" alt="" loading="lazy" class="w-8 h-10 rounded bg-kick-bg border border-kick-border object-contain p-0.5 shrink-0" />`
        : `<div class="w-8 h-8 rounded bg-kick-bg border border-kick-border flex items-center justify-center text-kick-muted shrink-0">
                <svg class="w-4 h-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16z"/></svg>
              </div>`;
      return `
        <tr class="hover:bg-kick-hover transition-colors">
          <td class="py-3 px-4">
            <div class="flex items-center gap-3">
              ${iconHtml}
              <span class="font-medium text-kick-text text-xs sm:text-sm">${esc(item.name)}${nameExtra}</span>
            </div>
          </td>
          <td class="py-3 px-4 text-xs text-kick-muted">${esc(item.game)}</td>
          <td class="py-3 px-4"><span class="px-2 py-0.5 rounded text-[11px] font-mono border ${typeBadge}">${esc(item.type === 'Drop' ? 'Drop' : item.type)}</span></td>
          <td class="py-3 px-4 font-mono text-xs text-kick-dim tabular-nums">${esc(item.date)}</td>
          <td class="py-3 px-4 text-right font-mono text-xs ${statusClass}"${statusTitle}>${esc(item.status)}</td>
        </tr>`;
    }).join('');
  }

  // -------------------- GAMES --------------------
  function slugify(name) {
    return String(name || '').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '');
  }

  async function saveGames(games, disabledGames) {
    try {
      const res = await api('/api/settings', {
        method: 'POST',
        body: { games, disabled_games: disabledGames || settings().disabled_games || [] },
      });
      if (state.data) state.data.settings = res.settings;
      showToast('Game list saved - miner applies within 15s.', 'success');
      await loadState();
    } catch (e) { showToast(e.message || 'could not save games', 'error'); }
  }

  function renderGames() {
    const activeContainer = $('activeGamesList');
    if (!activeContainer) return;
    const settingsData = settings();
    const games = settingsData.games || [];
    const disabled = new Set(settingsData.disabled_games || []);
    const activeMap = {};
    (state.data && state.data.active || []).forEach((g) => { activeMap[String(g.name).toLowerCase()] = Number(g.campaigns) || 0; });
    const count = $('activeGamesCount');
    if (count) count.textContent = games.length;

    if (!games.length) {
      activeContainer.innerHTML = '<div class="p-6 text-center text-xs text-kick-dim">No games selected. Add games below to start scraping campaigns.</div>';
    } else {
      activeContainer.innerHTML = games.map((name, idx) => {
        const campaigns = activeMap[String(name).toLowerCase()] || 0;
        const enabled = !disabled.has(name);
        return `
          <div class="px-5 py-3.5 flex flex-col sm:flex-row sm:items-center justify-between gap-3 hover:bg-kick-hover transition-colors">
            <div class="flex items-center gap-3.5 min-w-0">
              <span class="font-mono text-xs text-kick-dim w-6 shrink-0 tabular-nums">#${idx + 1}</span>
              <div class="min-w-0">
                <div class="flex items-center gap-2 flex-wrap">
                  <span class="text-sm font-medium ${enabled ? 'text-kick-text' : 'text-kick-dim line-through'}">${esc(name)}</span>
                  <span class="font-mono text-[11px] text-kick-dim">${esc(slugify(name))}</span>
                </div>
                <div class="text-xs text-kick-muted mt-0.5 font-mono">${campaigns} active campaign${campaigns === 1 ? '' : 's'}</div>
              </div>
            </div>
            <div class="flex items-center gap-2 shrink-0">
              <label class="flex items-center gap-1.5 text-xs text-kick-muted mr-2 cursor-pointer">
                <input type="checkbox" data-g-toggle="${idx}" ${enabled ? 'checked' : ''} class="kick-check" />
                <span>Enabled</span>
              </label>
              <button data-g-up="${idx}" ${idx === 0 ? 'disabled' : ''} class="p-1.5 rounded bg-kick-bg border border-kick-border text-kick-muted hover:text-kick-text disabled:opacity-30" title="Move Up">
                <svg class="w-3.5 h-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M18 15l-6-6-6 6"/></svg>
              </button>
              <button data-g-down="${idx}" ${idx === games.length - 1 ? 'disabled' : ''} class="p-1.5 rounded bg-kick-bg border border-kick-border text-kick-muted hover:text-kick-text disabled:opacity-30" title="Move Down">
                <svg class="w-3.5 h-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M6 9l6 6 6-6"/></svg>
              </button>
              <button data-g-remove="${idx}" class="p-1.5 rounded bg-kick-bg border border-kick-border text-kick-muted hover:text-kick-red hover:border-[#7F1D1D]" title="Remove Game">
                <svg class="w-3.5 h-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>
              </button>
            </div>
          </div>`;
      }).join('');

      activeContainer.querySelectorAll('[data-g-toggle]').forEach((cb) => {
        cb.addEventListener('change', () => {
          const i = Number(cb.dataset.gToggle);
          const name = games[i];
          const nextDisabled = new Set(disabled);
          if (cb.checked) nextDisabled.delete(name); else nextDisabled.add(name);
          saveGames(games, Array.from(nextDisabled));
        });
      });
      activeContainer.querySelectorAll('[data-g-up]').forEach((btn) => {
        btn.addEventListener('click', () => {
          const i = Number(btn.dataset.gUp);
          if (i <= 0) return;
          const next = games.slice();
          [next[i - 1], next[i]] = [next[i], next[i - 1]];
          saveGames(next, Array.from(disabled));
        });
      });
      activeContainer.querySelectorAll('[data-g-down]').forEach((btn) => {
        btn.addEventListener('click', () => {
          const i = Number(btn.dataset.gDown);
          if (i >= games.length - 1) return;
          const next = games.slice();
          [next[i + 1], next[i]] = [next[i], next[i + 1]];
          saveGames(next, Array.from(disabled));
        });
      });
      activeContainer.querySelectorAll('[data-g-remove]').forEach((btn) => {
        btn.addEventListener('click', () => {
          const i = Number(btn.dataset.gRemove);
          const name = games[i];
          const next = games.filter((_, idx) => idx !== i);
          const nextDisabled = Array.from(disabled).filter((x) => x !== name);
          saveGames(next, nextDisabled);
        });
      });
    }

    const searchQ = ($('gameCatalogSearch') ? $('gameCatalogSearch').value : '').trim().toLowerCase();
    const activeSlugs = new Set(games.map((g) => slugify(g)));
    const available = (state.data && state.data.active || [])
      .filter((g) => !activeSlugs.has(slugify(g.name)))
      .filter((g) => !searchQ || String(g.name).toLowerCase().includes(searchQ) || slugify(g.name).includes(searchQ));
    const grid = $('availableGamesGrid');
    if (!grid) return;
    if (!available.length) {
      grid.innerHTML = '<div class="col-span-full text-xs text-kick-dim py-3">All matching active campaign games are already in your active scrape list.</div>';
      return;
    }
    grid.innerHTML = available.map((g) => `
      <div class="p-3 rounded-md bg-kick-bg border border-kick-border flex items-center justify-between gap-2">
        <div class="min-w-0">
          <div class="text-xs font-medium text-kick-text truncate">${esc(g.name)}</div>
          <div class="text-[11px] font-mono text-kick-dim">${Number(g.campaigns) || 0} active campaign${Number(g.campaigns) === 1 ? '' : 's'}</div>
        </div>
        <button data-add-game="${esc(g.name)}" class="px-2.5 py-1 rounded bg-kick-card border border-kick-border hover:border-kick-green hover:text-kick-green text-xs font-medium text-kick-text shrink-0 transition-colors">+ Add</button>
      </div>`).join('');
    grid.querySelectorAll('[data-add-game]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const name = btn.dataset.addGame;
        if (!name) return;
        const next = games.concat([name]);
        const nextDisabled = Array.from(disabled).filter((x) => x.toLowerCase() !== name.toLowerCase());
        saveGames(next, nextDisabled);
      });
    });
  }

  // -------------------- CONNECTIONS --------------------
  function renderConnections() {
    const container = $('connectionsList');
    if (!container) return;
    const conns = status().connections || {};
    const linked = conns.linked_accounts || [];
    const linkedMap = {};
    linked.forEach((a) => { linkedMap[String(a.provider || '').toLowerCase()] = a; });
    const groups = conns.campaigns || [];
    let html = '';
    const discord = linkedMap['discord'];
    html += `
      <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-3 p-3.5 rounded-md bg-kick-bg border border-kick-border">
        <div>
          <div class="text-sm font-medium text-kick-text">Discord${discord && discord.username ? ' (' + esc(discord.username) + ')' : ''}</div>
          <div class="text-xs text-kick-dim mt-0.5">Kick account link used for Discord-connected drops.</div>
        </div>
        <div class="flex items-center gap-2 shrink-0">
          ${discord ? '<span class="px-2 py-0.5 rounded bg-[#132610] border border-[#244D1B] text-[11px] font-mono text-kick-green">Connected</span>' : '<span class="px-2 py-0.5 rounded bg-[#291E0B] border border-[#593F12] text-[11px] font-mono text-kick-amber">Not connected</span><button data-connect-provider="discord" class="px-2.5 py-1 rounded bg-kick-card border border-kick-border hover:border-kick-green hover:text-kick-green text-xs font-medium text-kick-text transition-colors">Connect</button>'}
        </div>
      </div>`;
    if (groups.length) {
      html += groups.map((group) => {
        const title = group.organization || (group.connect_url || '').replace(/^https?:\/\//, '') || 'Campaign service';
        const names = (group.campaigns || []).map((c) => c.name + (c.game ? ' (' + c.game + ')' : '')).join(', ');
        const connected = !!group.connected;
        const required = !!group.required || (!!group.known && !connected);
        const action = group.organization_id
          ? `data-connect-org="${esc(group.organization_id)}" data-connect-label="${esc(title)}"`
          : `data-connect-url="${esc(group.connect_url || '')}"`;
        const statusBadge = connected
          ? '<span class="px-2 py-0.5 rounded bg-[#132610] border border-[#244D1B] text-[11px] font-mono text-kick-green">Connected</span>'
          : required
            ? '<span class="px-2 py-0.5 rounded bg-[#291E0B] border border-[#593F12] text-[11px] font-mono text-kick-amber">Needs connection</span>'
            : '<span class="px-2 py-0.5 rounded bg-kick-bg border border-kick-border text-[11px] font-mono text-kick-dim">Link available</span>';
        const connectBtn = connected
          ? ''
          : `<button ${action} class="connect-action px-2.5 py-1 rounded bg-kick-card border border-kick-border hover:border-kick-green hover:text-kick-green text-xs font-medium text-kick-text transition-colors">Connect</button>`;
        const detail = group.detail && required
          ? `<div class="text-[11px] font-mono text-kick-amber mt-1 break-words">${esc(group.detail)}</div>`
          : '';
        return `
          <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-3 p-3.5 rounded-md bg-kick-bg border border-kick-border">
            <div class="min-w-0">
              <div class="text-sm font-medium text-kick-text">${esc(title)}</div>
              <div class="text-xs text-kick-dim mt-0.5 break-words">Active drops: ${esc(names)}</div>
              ${detail}
            </div>
            <div class="flex items-center gap-2 shrink-0">
              ${statusBadge}
              ${connectBtn}
            </div>
          </div>`;
      }).join('');
    } else {
      html += '<div class="text-xs text-kick-dim p-1">No active campaigns require an external account link right now.</div>';
    }
    container.innerHTML = html;

    container.querySelectorAll('[data-connect-provider]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        try {
          const res = await api('/api/connect', { method: 'POST', body: { provider: btn.dataset.connectProvider } });
          if (res.url) window.open(res.url, '_blank', 'noopener');
          showToast('Opened Kick connection flow - finish there, then Refresh.', 'info');
        } catch (e) { showToast(e.message || 'connect failed', 'error'); }
      });
    });
    container.querySelectorAll('[data-connect-org]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const label = btn.dataset.connectLabel || 'service';
        try {
          const res = await api('/api/connect', { method: 'POST', body: { organization_id: btn.dataset.connectOrg } });
          if (res.url) window.open(res.url, '_blank', 'noopener');
          showToast(`Opened ${label} connection flow.`, 'info');
        } catch (e) { showToast(e.message || 'connect failed', 'error'); }
      });
    });
    container.querySelectorAll('[data-connect-url]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const url = btn.dataset.connectUrl;
        if (url) window.open(url, '_blank', 'noopener');
        showToast('Opened connection page - link Kick there, then Refresh.', 'info');
      });
    });
  }

  // -------------------- SETTINGS --------------------
  function renderSettingsForm(force) {
    if (state.settingsDirty && !force) return;
    const s = settings();
    const slider = $('concurrentSlider');
    if (slider) slider.value = Math.max(1, Math.min(5, Number(s.max_campaigns) || 1));
    const concurrentValue = $('concurrentValue');
    if (concurrentValue) concurrentValue.textContent = slider ? slider.value : String(s.max_campaigns || 1);
    const hb = $('heartbeatInput');
    if (hb) hb.value = Number(s.heartbeat_seconds) || 60;
    const setChecked = (id, value) => { const el = $(id); if (el) el.checked = !!value; };
    setChecked('toggleAutoClaimDrops', s.auto_claim !== false);
    setChecked('toggleAutoClaimRewards', s.auto_claim_rewards !== false);
    setChecked('toggleFallbackGames', s.fallback_games !== false);
    setChecked('toggleNotifyDrop', s.notify_on_drop_claim !== false);
    setChecked('toggleNotifyDisconnect', s.notify_on_disconnect !== false);
    setChecked('toggleNotifyReward', s.notify_on_reward_claim !== false);
    setChecked('toggleNotifyCampaign', !!s.notify_on_new_campaign);
    const webhook = $('discordWebhookInput');
    if (webhook) webhook.value = s.discord_webhook || '';
    const apiInput = $('apiEndpointInput');
    if (apiInput) apiInput.value = window.location.origin + '/api';
    if (force) state.settingsDirty = false;
  }

  function markSettingsDirty() {
    state.settingsDirty = true;
  }

  document.querySelectorAll('#tab-settings input, #tab-settings textarea, #tab-settings select').forEach((el) => {
    el.addEventListener('input', markSettingsDirty);
    el.addEventListener('change', markSettingsDirty);
  });
  const slider = $('concurrentSlider');
  if (slider) {
    slider.addEventListener('input', () => {
      const value = $('concurrentValue');
      if (value) value.textContent = slider.value;
    });
  }

  // -------------------- ACTIONS --------------------
  async function postPause(until) {
    try {
      const res = await api('/api/pause', { method: 'POST', body: { until } });
      if (state.data) state.data.settings = res.settings;
      renderHeader();
      showToast(until === -1 ? 'Miner paused until manually resumed.' : `Miner paused until ${new Date(until * 1000).toLocaleTimeString()}.`, 'warn');
      await loadState();
    } catch (e) { showToast(e.message || 'pause failed', 'error'); }
  }

  async function resumeMiner() {
    try {
      const res = await api('/api/resume', { method: 'POST', body: {} });
      if (state.data) state.data.settings = res.settings;
      renderHeader();
      showToast('Watcher resumed.', 'success');
      await loadState();
    } catch (e) { showToast(e.message || 'resume failed', 'error'); }
  }

  // Header status / pause.
  $('statusPillBtn').addEventListener('click', () => {
    const s = status();
    if (s.session_ok === true) showToast('Kick session is valid.', 'success');
    else if (s.session_ok === false) showToast('Kick session rejected - refresh login cookies.', 'error');
    else showToast('Waiting for the runner to check the session.', 'info');
    loadState();
  });

  const pauseMenu = $('pauseMenu');
  $('pauseMainBtn').addEventListener('click', (e) => {
    e.stopPropagation();
    if (isPaused()) resumeMiner();
    else pauseMenu.classList.toggle('hidden');
  });
  document.addEventListener('click', (e) => {
    if (!$('pauseControlWrapper').contains(e.target)) pauseMenu.classList.add('hidden');
  });
  document.querySelectorAll('.pause-preset-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      const preset = btn.dataset.pause;
      pauseMenu.classList.add('hidden');
      if (preset === '10m') postPause(Math.floor(Date.now() / 1000) + 10 * 60);
      else if (preset === '1h') postPause(Math.floor(Date.now() / 1000) + 3600);
      else if (preset === 'tomorrow') {
        const now = new Date();
        const tomorrow = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1, 0, 0, 0);
        postPause(Math.floor(tomorrow.getTime() / 1000));
      } else postPause(-1);
    });
  });
  $('bannerResumeBtn').addEventListener('click', resumeMiner);
  $('bannerReconnectBtn').addEventListener('click', async () => {
    try {
      await api('/api/action', { method: 'POST', body: { action: 'refresh' } });
      showToast('Session/progress refresh requested - applies within 15s.', 'info');
    } catch (e) { showToast(e.message || 'refresh failed', 'error'); }
  });
  $('bannerReloginBtn').addEventListener('click', () => {
    window.open('https://kick.com/', '_blank', 'noopener');
    showToast('Sign in on kick.com, export cookies with Cookie-Editor, then click Import Cookies in Settings.', 'info');
  });

  $('switchChannelBtn').addEventListener('click', async () => {
    try {
      await api('/api/action', { method: 'POST', body: { action: 'switch_channel' } });
      showToast('Channel switch requested - applies within 15s.', 'info');
    } catch (e) { showToast(e.message || 'switch failed', 'error'); }
  });
  $('forceRefreshBtn').addEventListener('click', async () => {
    try {
      await api('/api/action', { method: 'POST', body: { action: 'refresh' } });
      showToast('Force refresh requested - applies within 15s.', 'success');
    } catch (e) { showToast(e.message || 'refresh failed', 'error'); }
  });

  // Inventory controls.
  const invSearch = $('inventorySearch');
  if (invSearch) invSearch.addEventListener('input', (e) => { state.inventorySearch = e.target.value; renderInventory(); });
  document.querySelectorAll('.inv-filter-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      state.inventoryFilter = btn.dataset.filter;
      document.querySelectorAll('.inv-filter-btn').forEach((b) => {
        const active = b.dataset.filter === state.inventoryFilter;
        b.className = active
          ? 'inv-filter-btn px-2.5 py-1 rounded text-xs font-medium bg-kick-green text-kick-greenText'
          : 'inv-filter-btn px-2.5 py-1 rounded text-xs font-medium bg-kick-bg border border-kick-border text-kick-muted hover:text-kick-text';
      });
      renderInventory();
    });
  });
  $('exportCsvBtn').addEventListener('click', () => {
    const rows = filteredInventory();
    const header = ['Item Name', 'Game/Category', 'Type', 'Claimed Date', 'Sync Status', 'Detail'];
    const csvLines = [
      header.join(','),
      ...rows.map((r) => [r.name, r.game, r.type, r.date, r.status, r.detail].map((v) => `"${String(v).replace(/"/g, '""')}"`).join(',')),
    ];
    const blob = new Blob([csvLines.join('\n')], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'kick-drops-inventory.csv';
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    showToast(`Exported ${rows.length} items to CSV.`, 'success');
  });

  // Games controls.
  const catalogSearch = $('gameCatalogSearch');
  if (catalogSearch) catalogSearch.addEventListener('input', renderGames);
  $('addCustomGameBtn').addEventListener('click', () => {
    const input = $('customGameInput');
    const raw = input.value.trim();
    if (!raw) return;
    const games = settings().games || [];
    if (games.some((g) => g.toLowerCase() === raw.toLowerCase())) {
      showToast('Game is already in your scrape list.', 'warn');
      return;
    }
    input.value = '';
    const disabled = (settings().disabled_games || []).filter((x) => x.toLowerCase() !== raw.toLowerCase());
    saveGames(games.concat([raw]), disabled);
  });
  $('customGameInput').addEventListener('keydown', (e) => {
    if (e.key === 'Enter') { e.preventDefault(); $('addCustomGameBtn').click(); }
  });

  // Settings actions.
  $('testWebhookBtn').addEventListener('click', async () => {
    const url = $('discordWebhookInput').value.trim();
    if (!url) { showToast('Enter a Discord Webhook URL first.', 'error'); return; }
    const btn = $('testWebhookBtn');
    btn.disabled = true;
    try {
      await api('/api/test-webhook', { method: 'POST', body: { url } });
      showToast('Test payload sent to Discord webhook.', 'success');
    } catch (e) { showToast(e.message || 'webhook test failed', 'error'); }
    finally { btn.disabled = false; }
  });
  $('reauthBtn').addEventListener('click', () => {
    window.open('https://kick.com/', '_blank', 'noopener');
    showToast('Sign in on kick.com, export cookies with Cookie-Editor, then click Import Cookies.', 'info');
  });

  // Kick cookie import modal.
  function setCookieImportError(message) {
    const el = $('cookieImportError');
    if (!el) return;
    el.textContent = message || '';
    el.classList.toggle('hidden', !message);
  }
  function openCookieImportModal() {
    const modal = $('cookieImportModal');
    if (!modal) return;
    setCookieImportError('');
    modal.classList.remove('hidden');
    const input = $('cookieJsonInput');
    if (input) input.focus();
  }
  function closeCookieImportModal() {
    const modal = $('cookieImportModal');
    if (!modal) return;
    modal.classList.add('hidden');
    setCookieImportError('');
  }
  if ($('importCookiesBtn')) $('importCookiesBtn').addEventListener('click', openCookieImportModal);
  if ($('cookieImportCloseBtn')) $('cookieImportCloseBtn').addEventListener('click', closeCookieImportModal);
  if ($('cookieImportCancelBtn')) $('cookieImportCancelBtn').addEventListener('click', closeCookieImportModal);
  if ($('cookieImportModal')) {
    $('cookieImportModal').addEventListener('click', (e) => {
      if (e.target === $('cookieImportModal')) closeCookieImportModal();
    });
  }
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && $('cookieImportModal') && !$('cookieImportModal').classList.contains('hidden')) {
      closeCookieImportModal();
    }
  });
  if ($('cookieFileInput')) {
    $('cookieFileInput').addEventListener('change', async (e) => {
      const file = e.target.files && e.target.files[0];
      if (!file) return;
      try {
        const text = await file.text();
        $('cookieJsonInput').value = text;
        setCookieImportError('');
        showToast(`Loaded ${file.name}. Click Import Cookies to apply.`, 'info');
      } catch (_) {
        setCookieImportError('Could not read that file.');
      }
      e.target.value = '';
    });
  }
  if ($('cookieImportSubmitBtn')) {
    $('cookieImportSubmitBtn').addEventListener('click', async () => {
      const raw = ($('cookieJsonInput').value || '').trim();
      if (!raw) {
        setCookieImportError('Paste Cookie-Editor JSON or choose a .json file first.');
        return;
      }
      let parsed;
      try {
        parsed = JSON.parse(raw);
      } catch (_) {
        setCookieImportError('Invalid JSON. In Cookie-Editor choose Export -> JSON.');
        return;
      }
      const btn = $('cookieImportSubmitBtn');
      btn.disabled = true;
      setCookieImportError('');
      try {
        const res = await api('/api/import-cookies', { method: 'POST', body: { cookies: parsed } });
        $('cookieJsonInput').value = '';
        closeCookieImportModal();
        showToast(`Imported ${res.imported || 0} Kick login cookies. Reconnecting session...`, 'success');
        setTimeout(loadState, 1500);
      } catch (e) {
        setCookieImportError(e.message || 'cookie import failed');
      } finally {
        btn.disabled = false;
      }
    });
  }
  $('logoutBtn').addEventListener('click', async () => {
    if (!window.confirm('Disconnect Kick session? The cookie jar is backed up first and the miner will stop earning drops until you log in again.')) return;
    try {
      const res = await api('/api/logout', { method: 'POST', body: {} });
      showToast(`Disconnected Kick session (${res.removed || 0} login cookies cleared).`, 'warn');
      await loadState();
    } catch (e) { showToast(e.message || 'logout failed', 'error'); }
  });
  $('reloadConnectionsBtn').addEventListener('click', async () => { await loadState(); showToast('Connections reloaded.', 'info'); });
  $('saveSettingsBtn').addEventListener('click', async () => {
    const payload = {
      max_campaigns: Number($('concurrentSlider').value) || 1,
      heartbeat_seconds: Number($('heartbeatInput').value) || 60,
      auto_claim: !!$('toggleAutoClaimDrops').checked,
      auto_claim_rewards: !!$('toggleAutoClaimRewards').checked,
      fallback_games: !!$('toggleFallbackGames').checked,
      discord_webhook: $('discordWebhookInput').value.trim(),
      notify_on_drop_claim: !!$('toggleNotifyDrop').checked,
      notify_on_disconnect: !!$('toggleNotifyDisconnect').checked,
      notify_on_reward_claim: !!$('toggleNotifyReward').checked,
      notify_on_new_campaign: !!$('toggleNotifyCampaign').checked,
    };
    const btn = $('saveSettingsBtn');
    btn.disabled = true;
    try {
      const res = await api('/api/settings', { method: 'POST', body: payload });
      state.settingsDirty = false;
      if (state.data) state.data.settings = res.settings;
      renderSettingsForm(true);
      showToast('Settings saved and applied to miner.', 'success');
      await loadState();
    } catch (e) { showToast(e.message || 'save failed', 'error'); }
    finally { btn.disabled = false; }
  });

  // -------------------- LIVE CONSOLE --------------------
  const consolePanel = $('consolePanel');
  const consoleOutput = $('consoleOutput');
  const consoleStatus = $('consoleStatus');
  let consoleTimer = null;

  async function loadConsole() {
    if (!consoleOutput) return;
    try {
      const res = await fetch('/api/logs?lines=200', { cache: 'no-store' });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      const lines = data.lines || [];
      const atBottom = consoleOutput.scrollTop + consoleOutput.clientHeight >= consoleOutput.scrollHeight - 24;
      consoleOutput.textContent = lines.length ? lines.join('\n') : 'No activity yet.';
      if (atBottom) consoleOutput.scrollTop = consoleOutput.scrollHeight;
      if (consoleStatus) consoleStatus.textContent = `${lines.length} lines`;
    } catch (err) {
      if (consoleStatus) consoleStatus.textContent = 'unavailable';
    }
  }

  function startConsole() {
    if (consoleTimer || !consolePanel || !consolePanel.open) return;
    loadConsole();
    consoleTimer = setInterval(loadConsole, 5000);
  }

  function stopConsole() {
    if (consoleTimer) clearInterval(consoleTimer);
    consoleTimer = null;
    if (consoleStatus) consoleStatus.textContent = 'collapsed';
  }

  if (consolePanel) {
    consolePanel.addEventListener('toggle', () => (consolePanel.open ? startConsole() : stopConsole()));
    if (consolePanel.open) startConsole();
  }

  // -------------------- STATE LOAD / RENDER --------------------
  function renderAll(forceSettings) {
    renderHeader();
    renderNowWatching();
    renderRewards();
    renderQueue();
    renderInventory();
    renderGames();
    renderConnections();
    renderSettingsForm(!!forceSettings);
  }

  async function loadState(forceSettings) {
    if (state.loading) return;
    state.loading = true;
    try {
      const data = await api('/api/state');
      state.data = data;
      renderAll(forceSettings);
    } catch (e) {
      // Keep last known state; surface only if there is no data yet.
      if (!state.data) showToast('Could not load dashboard state.', 'error');
    } finally {
      state.loading = false;
    }
  }

  // Live countdowns without refetching.
  setInterval(() => {
    if (!state.data) return;
    renderHeader();
    renderNowWatching();
  }, 1000);
  setInterval(() => loadState(false), 5000);

  // Initial load + tab from hash.
  const initialTab = (window.location.hash || '#progress').replace('#', '');
  if (['progress', 'inventory', 'games', 'settings'].includes(initialTab)) setActiveTab(initialTab);
  loadVersion();
  loadState(true);
  setInterval(() => loadState(false), 60000);
  setInterval(loadVersion, 1800000);
})();
