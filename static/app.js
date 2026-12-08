/* yt-dlp Dashboard 前端：纯原生 JS，无构建流程、无外部依赖。
   所有来自服务端 / 用户输入的内容插入 DOM 前一律 esc() 或 textContent。
   命令文本始终来自 /api/command 响应，前端不拼接、不执行。 */
(() => {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const ESC_MAP = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
  const esc = (v) => String(v == null ? '' : v).replace(/[&<>"']/g, (c) => ESC_MAP[c]);

  const state = {
    csrf: '', appVersion: '', tools: {}, settings: {}, limits: {}, roots: [], defaults: { audio: '', video: '' },
    parse: null, mediaType: 'video_audio', mode: 'muxed',
    singleId: '', splitVideo: '', splitAudio: '', selected: [],
    dirKind: 'video', dirValid: false, dirPath: '',
    modalPath: '', modalParent: null, modalTarget: 'output', command: null,
    commandSignature: '',
  };

  let toastTimer = null;
  let dirTimer = null;
  let filterTimer = null;
  const overlayStack = [];

  // ------------------------------------------------------------ 基础工具
  function toast(msg) {
    const el = $('toast');
    el.textContent = msg;
    el.classList.remove('hidden');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add('hidden'), 2400);
  }

  async function api(path, { method = 'GET', body = null } = {}) {
    const headers = { 'Content-Type': 'application/json' };
    if (method !== 'GET') headers['X-CSRF-Token'] = state.csrf;
    const res = await fetch(path, {
      method,
      headers,
      credentials: 'same-origin',
      body: body == null ? undefined : JSON.stringify(body),
    });
    let data = {};
    try { data = await res.json(); } catch (_) { /* 忽略非 JSON 响应 */ }
    if (!res.ok) {
      const detail = data.detail || {};
      const payload = typeof detail === 'string' ? { message: detail } : detail;
      const err = new Error(payload.message || `请求失败（${res.status}）`);
      err.payload = payload;
      err.status = res.status;
      throw err;
    }
    return data;
  }

  function humanSize(bytes) {
    const n = Number(bytes);
    if (!Number.isFinite(n) || n <= 0) return '未知';
    const units = ['B', 'KB', 'MB', 'GB', 'TB'];
    let i = 0, v = n;
    while (v >= 1024 && i < units.length - 1) { v /= 1024; i += 1; }
    return `${v >= 100 || i === 0 ? v.toFixed(0) : v.toFixed(1)} ${units[i]}`;
  }

  function durationText(sec) {
    const s = Number(sec);
    if (!Number.isFinite(s) || s <= 0) return '未知';
    const total = Math.floor(s);
    const h = Math.floor(total / 3600), m = Math.floor((total % 3600) / 60), r = total % 60;
    const pad = (x) => String(x).padStart(2, '0');
    return h ? `${h}:${pad(m)}:${pad(r)}` : `${m}:${pad(r)}`;
  }

  function mediaLabel(t) {
    return t === 'video_audio' ? '视频 + 音频' : t === 'audio' ? '仅音频' : '仅视频';
  }

  function shortPath(p) {
    if (!p) return '未设置';
    const parts = String(p).split('/').filter(Boolean);
    return parts.length > 2 ? `…/${parts.slice(-2).join('/')}` : String(p);
  }

  // ------------------------------------------------------------ 初始化
  async function init() {
    bindEvents();
    try {
      const d = await api('/api/bootstrap');
      state.csrf = d.csrf_token;
      state.appVersion = d.app_version || '';
      state.tools = d.tools;
      state.settings = d.settings;
      state.limits = d.limits || {};
      state.roots = d.allowed_roots;
      state.defaults = { audio: d.default_audio_dir, video: d.default_video_dir };
      renderTools(d.tools);
      renderVersion();
      fillSettings(d);
      updateCookieState();
      await syncOutputDir();
    } catch (e) {
      renderToolsError('初始化失败：请确认服务已启动');
      toast(`初始化失败：${e.message}`);
    }
  }

  function renderTools(tools) {
    const defs = [
      ['yt-dlp', tools.ytdlp || {}],
      ['FFmpeg', tools.ffmpeg || {}],
      ['FFprobe', tools.ffprobe || {}],
    ];
    const el = $('toolStatus');
    el.className = 'tool-chips';
    el.innerHTML = defs.map(([name, t]) => {
      const ok = !!t.ok;
      const label = name === 'yt-dlp' && ok ? `yt-dlp ${t.version_number || t.version || ''}`.trim() : name;
      let detail = ok ? '就绪' : '未检测到';
      if (ok && name === 'yt-dlp' && t.version_ok === false) detail = '版本偏旧';
      const cls = ok ? (t.version_ok === false ? 'chip warn' : 'chip ok') : 'chip bad';
      const tip = esc(t.warning || t.error || '');
      return `<span class="${cls}" title="${tip}"><b>${esc(label)}</b><small>${esc(detail)}</small></span>`;
    }).join('');
  }

  function renderVersion() {
    const el = $('appVersion');
    if (el) el.textContent = state.appVersion ? `v${state.appVersion}` : 'v…';
  }

  function renderToolsError(msg) {
    const el = $('toolStatus');
    el.className = 'tool-chips';
    el.innerHTML = `<span class="chip bad"><b>${esc(msg)}</b></span>`;
  }

  // 侧栏目录只读：填入路径同时把完整路径放进 title，避免长路径被输入框裁掉后看不到
  function setDirInput(id, path) {
    const el = $(id);
    el.value = path || '';
    if (id === 'audioDir' || id === 'videoDir') {
      el.title = path ? `${path}（点击选择文件夹）` : '点击选择文件夹';
    }
  }

  function fillSettings(d) {
    const s = d.settings || {};
    setDirInput('audioDir', s.audio_dir || state.defaults.audio);
    setDirInput('videoDir', s.video_dir || state.defaults.video);
    $('filenameRule').value = s.filename_rule || 'title';
    $('cookiesDefault').checked = String(s.cookies_default) === '1';
    $('chromeProfile').value = s.chrome_profile || '';
    $('useCookies').checked = String(s.cookies_default) === '1';
  }

  // ------------------------------------------------------------ 通用覆盖层（焦点陷阱 / inert / 焦点还原）
  function focusables(root) {
    const sel = 'a[href], button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), summary, [tabindex]:not([tabindex="-1"])';
    return [...root.querySelectorAll(sel)].filter((el) =>
      !el.closest('.hidden') && el.getClientRects().length > 0);
  }

  function syncInert() {
    const app = document.querySelector('.app');
    const drawer = $('settingsDrawer');
    const modal = $('dirModal');
    const backdrop = $('settingsBackdrop');
    const drawerOpen = !drawer.classList.contains('hidden');
    const modalOpen = !modal.classList.contains('hidden');
    if (app) { if (drawerOpen || modalOpen) app.setAttribute('inert', ''); else app.removeAttribute('inert'); }
    if (drawer) { if (modalOpen) drawer.setAttribute('inert', ''); else drawer.removeAttribute('inert'); }
    if (backdrop) { if (modalOpen) backdrop.setAttribute('inert', ''); else backdrop.removeAttribute('inert'); }
  }

  function openOverlay(el, trigger) {
    overlayStack.push({ el, trigger: trigger || document.activeElement });
    el.classList.remove('hidden');
    syncInert();
    const list = focusables(el);
    if (list.length) list[0].focus();
  }

  function closeOverlay(el) {
    el.classList.add('hidden');
    let rec = null;
    for (let i = overlayStack.length - 1; i >= 0; i -= 1) {
      if (overlayStack[i].el === el) { rec = overlayStack.splice(i, 1)[0]; break; }
    }
    syncInert();
    if (rec && rec.trigger && document.contains(rec.trigger)) {
      try { rec.trigger.focus(); } catch (_) { /* 忽略焦点还原失败 */ }
    }
  }

  function activeOverlay() {
    return overlayStack.length ? overlayStack[overlayStack.length - 1].el : null;
  }

  function openDrawer() {
    $('settingsBackdrop').classList.remove('hidden');
    openOverlay($('settingsDrawer'), $('btnSettings'));
  }

  function closeDrawer() {
    closeOverlay($('settingsDrawer'));
    $('settingsBackdrop').classList.add('hidden');
  }

  function setRailExpanded(on) {
    $('summaryRail').classList.toggle('expanded', on);
    $('railToggle').setAttribute('aria-expanded', on ? 'true' : 'false');
  }

  // ------------------------------------------------------------ 解析
  async function doParse() {
    const url = $('urlInput').value.trim();
    if (!url) { showParseError({ code: 'EMPTY_URL', message: '请先输入视频网址' }); return; }

    state.parse = null;
    state.command = null;
    state.commandSignature = '';
    state.selected = [];
    $('videoSummaryCard').classList.add('hidden');
    $('resultCard').classList.add('hidden');
    $('outputCard').classList.add('hidden');
    $('commandCard').classList.add('hidden');
    $('layout').classList.remove('has-result');
    $('parseError').classList.add('hidden');
    $('parseOk').classList.add('hidden');
    $('btnRetry').classList.add('hidden');
    $('commandBox').classList.add('hidden');
    $('commandError').classList.add('hidden');
    $('commandStale').classList.add('hidden');
    $('commandPlaceholder').classList.remove('hidden');
    $('btnCopyRail').classList.add('hidden');
    $('btnParse').disabled = true;
    $('btnParse').textContent = '解析中…';
    $('parseCard').setAttribute('aria-busy', 'true');
    $('parseStatus').className = 'status';
    $('parseStatus').innerHTML = `<span class="spinner"></span>正在调用本机 yt-dlp 解析（最长 ${esc(state.limits.parse_timeout || 60)} 秒）…`;
    $('parseStatus').classList.remove('hidden');

    try {
      const d = await api('/api/parse', {
        method: 'POST',
        body: {
          url,
          use_cookies: $('useCookies').checked,
          chrome_profile: $('chromeProfile').value.trim(),
        },
      });
      state.parse = d;
      $('parseStatus').classList.add('hidden');
      $('parseOk').textContent = '✓ 解析成功，下方已按步骤展开。可随时修改网址重新解析。';
      $('parseOk').classList.remove('hidden');
      renderParseResult(d);
    } catch (e) {
      $('parseStatus').classList.add('hidden');
      $('parseOk').classList.add('hidden');
      showParseError(e.payload || { message: e.message });
    } finally {
      $('btnParse').disabled = false;
      $('btnParse').textContent = '开始解析';
      $('parseCard').removeAttribute('aria-busy');
    }
  }

  function showParseError(p) {
    const code = p.code || 'ERROR';
    const warnCodes = ['TIMEOUT', 'AUTH_REQUIRED', 'COOKIE_LOCKED', 'NETWORK_ERROR'];
    const cls = warnCodes.indexOf(code) >= 0 ? 'is-warn' : (code === 'EMPTY_URL' ? 'is-neutral' : '');
    let html = `<div class="err-title">解析失败（${esc(code)}）</div><div>${esc(p.message || '未知错误')}</div>`;
    if (p.hint) html += `<div class="err-hint">建议：${esc(p.hint)}</div>`;
    if (p.auth_required) html += '<div class="err-hint">该内容可能需要登录或会员权限：可在「高级选项」勾选 Chrome Cookie 后重新解析。</div>';
    if (code === 'TIMEOUT') html += '<div class="err-hint">这是超时提示，可在 .env 中调大 YTDLP_PARSE_TIMEOUT 后重启服务。</div>';
    if (code === 'NETWORK_ERROR') html += '<div class="err-hint">本机网络或代理不可用，请检查连接后重试。</div>';
    if (code === 'COOKIE_LOCKED') html += '<div class="err-hint">Cookie 读取失败：请完全退出 Chrome 后重试，或检查 profile 名称。应用不会自动重试，也不会读取或显示任何 Cookie / 认证数据。</div>';
    if (p.detail) html += `<details class="err-detail"><summary>技术细节（已脱敏）</summary><pre>${esc(p.detail)}</pre></details>`;
    const el = $('parseError');
    el.innerHTML = html;
    el.className = `error-box ${cls}`;
    el.classList.remove('hidden');
    $('btnRetry').classList.remove('hidden');
  }

  function renderVideoSummary(d) {
    const v = d.video || {};
    const auth = d.auth || {};
    const src = v.source || '未知来源';
    const domain = v.domain || '';
    const seedText = domain || src || '?';
    let seed = 0;
    for (const ch of seedText) seed += ch.charCodeAt(0);
    const tile = $('sourceTile');
    tile.textContent = (domain || src).trim().charAt(0).toUpperCase() || '?';
    tile.style.setProperty('--tile-hue', String(seed % 360));
    $('summaryTitle').textContent = v.title || '未知标题';
    $('playlistTag').textContent = v.is_playlist ? '已强制单视频' : '单视频';

    let chips = `<span class="sum-chip">来源 ${esc(src)}</span>`;
    if (domain) chips += `<span class="sum-chip">域名 ${esc(domain)}</span>`;
    chips += `<span class="sum-chip">时长 ${esc(durationText(v.duration))}</span>` +
      `<span class="sum-chip">上传者 ${esc(v.uploader || '未知')}</span>`;
    chips += v.is_playlist
      ? '<span class="sum-chip warn">播放列表，已强制单视频</span>'
      : '<span class="sum-chip ok">单视频</span>';
    if (auth.required) chips += '<span class="sum-chip warn">需要登录 / 可能需要会员</span>';
    $('summaryChips').innerHTML = chips;
  }

  function renderFormatAvailability(d) {
    const c = d.counts || {};
    const parts = [`合并格式 ${c.muxed || 0}`, `纯视频 ${c.video || 0}`, `纯音频 ${c.audio || 0}`];
    const unavailable = [];
    if (!((c.muxed || 0) > 0) && !((c.video || 0) > 0 && (c.audio || 0) > 0)) unavailable.push('视频 + 音频');
    if (!((c.audio || 0) > 0)) unavailable.push('仅音频');
    if (!((c.video || 0) > 0)) unavailable.push('仅视频');
    const el = $('formatAvailability');
    el.textContent = `本次解析可用：${parts.join('，')}。排序与筛选只影响显示，不改变默认选择和命令。` +
      (unavailable.length ? `以下类型本次不可用（已禁用）：${unavailable.join('、')}。` : '');
    el.className = `format-availability${unavailable.length ? ' has-warn' : ''}`;
  }

  function renderParseResult(d) {
    const v = d.video || {};
    const items = [
      ['来源网站', `${v.source || '未知'}${v.domain ? `（${v.domain}）` : ''}`],
      ['视频标题', v.title || '未知', true],
      ['上传者', v.uploader || '未知'],
      ['视频 ID', v.video_id || '未知'],
      ['时长', durationText(v.duration)],
      ['发布日期', v.upload_date || '未知'],
      ['是否播放列表', v.is_playlist ? '是（已强制 --no-playlist，仅处理单个视频）' : '否'],
    ];
    $('videoMeta').innerHTML = items.map(([k, val, wide]) =>
      `<div class="meta-item${wide ? ' wide' : ''}"><div class="k">${esc(k)}</div><div class="v">${esc(val)}</div></div>`
    ).join('');

    renderVideoSummary(d);
    renderFormatAvailability(d);

    const auth = d.auth || {};
    if (auth.required) {
      $('authBanner').innerHTML = `<strong>需要登录 / 可能需要会员</strong>：${esc(auth.hint || '')}` +
        `<br><span>判断依据：${esc(auth.source || 'yt-dlp 实际结果')}。未勾选 Chrome Cookie 时可在「高级选项」勾选后重新解析。</span>`;
      $('authBanner').classList.remove('hidden');
    } else {
      $('authBanner').classList.add('hidden');
    }

    // 按实际解析结果决定哪些分类可用
    const c = d.counts || {};
    const canAudio = (c.audio || 0) > 0;
    const canVideo = (c.video || 0) > 0;
    const canMuxed = (c.muxed || 0) > 0;
    const canSplit = canVideo && canAudio;
    const tabs = { video_audio: canMuxed || canSplit, audio: canAudio, video: canVideo };
    [...document.querySelectorAll('#mediaTabs .tab')].forEach((tab) => {
      tab.disabled = !tabs[tab.dataset.media];
      tab.title = tab.disabled ? '本次解析结果中没有该类型的可用格式' : '';
    });
    if (!tabs[state.mediaType]) {
      state.mediaType = ['video_audio', 'audio', 'video'].find((t) => tabs[t]) || 'video_audio';
    }
    state.mode = canMuxed ? 'muxed' : 'split';

    // 默认文件名（不编造）
    const names = d.suggested_names || {};
    applyDefaultFilename(names);
    $('nameHint').textContent = names.basis
      ? `文件名依据：${names.basis}`
      : '默认文件名来自清理后的视频标题，可自由编辑。';

    state.command = null;
    state.commandSignature = '';
    $('layout').classList.add('has-result');
    $('videoSummaryCard').classList.remove('hidden');
    $('resultCard').classList.remove('hidden');
    $('outputCard').classList.remove('hidden');
    $('commandCard').classList.remove('hidden');
    $('commandBox').classList.add('hidden');
    $('commandError').classList.add('hidden');
    $('commandStale').classList.add('hidden');
    $('commandPlaceholder').classList.remove('hidden');
    $('btnCopyRail').classList.add('hidden');

    resetSelectionForMedia();
    updateMediaTabs();
    renderFormats();
    syncOutputDir();
    updateCookieState();
    renderSummary();
  }

  function applyDefaultFilename(names) {
    const rule = $('filenameRule').value;
    const value = rule === 'song' ? (names.filename || names.title) : (names.title || names.filename);
    $('filename').value = value || 'video';
  }

  function firstId(kind) {
    const list = (state.parse && state.parse.formats[kind]) || [];
    return list.length ? list[0].format_id : '';
  }

  function resetSelectionForMedia() {
    state.singleId = state.mediaType === 'video_audio'
      ? (state.mode === 'muxed' ? firstId('muxed') : '')
      : firstId(state.mediaType);
    state.splitVideo = firstId('video');
    state.splitAudio = firstId('audio');
    updateSelected();
  }

  function updateSelected() {
    if (state.mediaType === 'video_audio') {
      state.selected = state.mode === 'muxed'
        ? (state.singleId ? [state.singleId] : [])
        : (state.splitVideo && state.splitAudio ? [state.splitVideo, state.splitAudio] : []);
    } else {
      state.selected = state.singleId ? [state.singleId] : [];
    }
  }

  function updateMediaTabs() {
    const tabs = [...document.querySelectorAll('#mediaTabs .tab')];
    let activeId = 'tab-va';
    tabs.forEach((t) => {
      const active = t.dataset.media === state.mediaType;
      t.classList.toggle('active', active);
      t.setAttribute('aria-selected', active ? 'true' : 'false');
      t.tabIndex = active && !t.disabled ? 0 : -1;
      if (active) activeId = t.id;
    });
    $('formatArea').setAttribute('aria-labelledby', activeId);
    const notes = {
      video_audio: '当前：视频 + 音频。可选 1 个已含音视频的单文件格式，或分别选 1 条视频流 + 1 条音频流由 yt-dlp 合并。',
      audio: '当前：仅音频。只列出 yt-dlp 实际返回的纯音频流（无视频轨），输出目录自动切到音频目录。',
      video: '当前：仅视频。只列出 yt-dlp 实际返回的纯视频流（无音频轨），不会自动补音频。',
    };
    $('tabNote').textContent = notes[state.mediaType] || '';
    $('dirKindTag').textContent = state.mediaType === 'audio' ? '音频' : '视频';
  }

  // ------------------------------------------------------------ 格式渲染
  function fmtTitle(item) {
    if (item.kind === 'audio') {
      const br = item.abr || item.tbr || item.vbr;
      return `音频 ${br ? `${Math.round(br)} kbps` : '码率未知'}，${item.ext || '未知容器'}`;
    }
    const quality = item.height ? `${item.height}p`
      : (item.width && item.height ? `${item.width}×${item.height}` : '分辨率未知');
    const fps = item.fps ? `，${Number(item.fps).toFixed(0)} fps` : '';
    const note = item.format_note ? `，${item.format_note}` : '';
    return `${quality}${fps}${note}${item.kind === 'muxed' ? '，已含音视频' : ''}`;
  }

  function fmtBrief(item) {
    const bits = [];
    if (item.ext) bits.push(`容器 ${item.ext}`);
    if (item.vcodec && item.vcodec !== 'none') bits.push(`视频 ${item.vcodec}`);
    if (item.acodec && item.acodec !== 'none') bits.push(`音频 ${item.acodec}`);
    if (item.width && item.height) bits.push(`${item.width}×${item.height}`);
    if (item.fps) bits.push(`${item.fps} fps`);
    if (item.asr) bits.push(`采样 ${item.asr} Hz`);
    if (item.audio_channels) bits.push(`${item.audio_channels} 声道`);
    if (item.hdr) bits.push(`HDR ${item.hdr}`);
    return bits.join('，') || '更多字段见技术细节';
  }

  function fmtSize(item) {
    if (item.size_bytes == null || item.size_kind === 'unknown') {
      return '<span class="fmt-size unknown">大小：未知</span>';
    }
    const text = humanSize(item.size_bytes);
    if (item.size_kind === 'approx') {
      return `<span class="fmt-size approx">约 ${esc(text)} <span class="badge-mini badge-est">估算</span></span>`;
    }
    return `<span class="fmt-size">${esc(text)}</span>`;
  }

  function fmtBadges(item) {
    const out = [];
    if (item.best) out.push('<span class="badge-mini badge-best">最高可用</span>');
    if (item.needs_auth) {
      out.push(`<span class="badge-mini badge-auth" title="${esc(item.auth_note || '')}">需要登录 / 可能需要会员</span>`);
    }
    if (item.hdr) out.push(`<span class="badge-mini badge-est" title="${esc(item.hdr)}">HDR</span>`);
    return out.join('');
  }

  function fmtDetail(item) {
    const pairs = [
      ['容器 / 扩展名', item.ext], ['视频编码', item.vcodec], ['音频编码', item.acodec],
      ['分辨率', item.width && item.height ? `${item.width}×${item.height}` : ''],
      ['帧率', item.fps ? `${item.fps} fps` : ''],
      ['总码率', item.tbr ? `${item.tbr} kbps` : ''],
      ['音频码率', item.abr ? `${item.abr} kbps` : ''],
      ['采样率', item.asr ? `${item.asr} Hz` : ''],
      ['声道数', item.audio_channels || ''],
      ['HDR', item.hdr], ['协议', item.protocol], ['格式备注', item.format_note],
    ];
    const text = pairs
      .filter(([, v]) => v !== null && v !== undefined && v !== '' && v !== 'none' && v !== 'unknown')
      .map(([k, v]) => `<span><b>${esc(k)}：</b>${esc(v)}</span>`)
      .join('');
    const authLine = item.needs_auth
      ? `<div class="fmt-auth-note">${esc(item.auth_note || '')}</div>` : '';
    return `<div class="fmt-detail">${text}${authLine}</div>`;
  }

  // 筛选匹配用的文本，只取 yt-dlp 实际返回的字段，不引入任何推断值。
  function formatSearchText(x) {
    return [
      x.format_id, x.ext, x.vcodec, x.acodec, x.format_note, x.hdr, x.protocol,
      x.width && x.height ? `${x.width}x${x.height}` : '',
      x.width && x.height ? `${x.width}×${x.height}` : '',
    ].filter(Boolean).join(' ').toLowerCase();
  }

  // 排序 / 筛选只作用于渲染副本：不改 state.parse、不改默认选择、不改命令请求体。
  function visibleFormats(kind, selectedId) {
    const list = (state.parse && state.parse.formats[kind]) || [];
    const sortEl = $('formatSort');
    const filterEl = $('formatFilter');
    const sort = sortEl ? sortEl.value : 'default';
    const q = filterEl ? filterEl.value.trim().toLowerCase() : '';
    const byId = (a, b) => String(a.format_id).localeCompare(String(b.format_id), undefined, { numeric: true });
    const out = list.slice();
    if (sort === 'quality') {
      const score = (x) => Number(x.height || 0) * 1000 + Number(x.tbr || x.abr || x.vbr || 0);
      out.sort((a, b) => score(b) - score(a) || byId(a, b));
    } else if (sort === 'id') {
      out.sort(byId);
    }
    if (!q) return out;
    const kept = out.filter((x) => formatSearchText(x).includes(q));
    // 当前选中项始终保留，避免筛选后看不到「已经选了哪个」
    if (selectedId && !kept.some((x) => x.format_id === selectedId)) {
      const sel = out.find((x) => x.format_id === selectedId);
      if (sel) kept.unshift(sel);
    }
    return kept;
  }

  // 统一的格式行：单文件与 split 双栏共用。
  // groupName 必须在两栏之间独立，否则浏览器会让视频流/音频流互斥。
  function formatCards(kind, selectedId, dataKind, groupName, idPrefix) {
    const all = (state.parse && state.parse.formats[kind]) || [];
    const list = visibleFormats(kind, selectedId);
    if (!all.length) return '<div class="empty-note">本次解析结果中没有该类型的格式，可切换到其他媒体类型。</div>';
    if (!list.length) return '<div class="empty-note">没有匹配的格式，可清除筛选或换个关键词。</div>';
    const q = ($('formatFilter') && $('formatFilter').value.trim().toLowerCase()) || '';
    const matched = q ? all.filter((x) => formatSearchText(x).includes(q)).length : all.length;
    const notice = (q && matched === 0)
      ? '<div class="empty-note">没有匹配的格式，下面仅保留当前选中项。可清除筛选或换个关键词。</div>'
      : '';
    return notice + `<div class="format-list">${list.map((item, i) => {
      const domId = `${idPrefix}-${i}`;
      const checked = item.format_id === selectedId ? 'checked' : '';
      const cls = item.format_id === selectedId ? ' selected' : '';
      return `<div class="fmt-item${cls}">
        <div class="fmt-head">
          <input type="radio" id="${domId}" name="${groupName}" data-kind="${dataKind}" value="${esc(item.format_id)}" ${checked}>
          <label class="fmt-main" for="${domId}">
            <div class="fmt-primary">
              <span class="fmt-title">${esc(fmtTitle(item))}</span>
              ${fmtSize(item)}
            </div>
            <div class="fmt-badges"><span class="fmt-id">ID ${esc(item.format_id)}</span>${fmtBadges(item)}</div>
            <div class="fmt-sub">${esc(fmtBrief(item))}</div>
          </label>
        </div>
        <details class="fmt-more"><summary>技术细节</summary>${fmtDetail(item)}</details>
      </div>`;
    }).join('')}</div>`;
  }

  function syncFilterButton() {
    const btn = $('btnClearFilter');
    const input = $('formatFilter');
    if (btn && input) btn.classList.toggle('hidden', !input.value.trim());
  }

  function renderFormats() {
    const area = $('formatArea');
    if (!state.parse) { area.innerHTML = ''; return; }

    let html = '';
    if (state.mediaType !== 'video_audio') {
      html += formatCards(state.mediaType, state.singleId, 'single', 'fmt', 'fmt-s');
    } else {
      const c = state.parse.counts || {};
      const canMuxed = (c.muxed || 0) > 0;
      const canSplit = (c.video || 0) > 0 && (c.audio || 0) > 0;
      if (state.mode === 'muxed' && !canMuxed) state.mode = 'split';
      if (state.mode === 'split' && !canSplit) state.mode = 'muxed';

      html += '<div class="mode-switch" role="radiogroup" aria-label="格式组合方式">';
      html += `<label class="mode-card${state.mode === 'muxed' ? ' active' : ''}${canMuxed ? '' : ' disabled'}">
        <input type="radio" name="fmtmode" data-kind="mode" value="muxed" ${state.mode === 'muxed' ? 'checked' : ''} ${canMuxed ? '' : 'disabled'}>
        <span class="mode-stack"><span class="mode-title">单文件格式</span><span class="mode-desc">已包含视频轨与音频轨，直接得到一个文件${canMuxed ? '' : '，本次无此格式'}</span></span>
      </label>`;
      html += `<label class="mode-card${state.mode === 'split' ? ' active' : ''}${canSplit ? '' : ' disabled'}">
        <input type="radio" name="fmtmode" data-kind="mode" value="split" ${state.mode === 'split' ? 'checked' : ''} ${canSplit ? '' : 'disabled'}>
        <span class="mode-stack"><span class="mode-title">视频流 + 音频流</span><span class="mode-desc">左右各选一项，由 yt-dlp 合并${canSplit ? '' : '，本次无此组合'}</span></span>
      </label>`;
      html += '</div>';

      if (state.mode === 'muxed') {
        html += '<div class="mode-caption">以下格式已自带音视频，选择一个即可。</div>';
        html += formatCards('muxed', state.singleId, 'single', 'fmt', 'fmt-s');
      } else {
        html += '<div class="mode-caption">左右各选一项，下方实时显示最终选择；合并容器由后端按实际编码判定。</div>';
        html += `<div class="split-grid">
          <div class="split-col"><div class="split-col-head"><h4>视频流</h4><span class="hint">第 1 项，无音频轨</span></div>${formatCards('video', state.splitVideo, 'split-video', 'fmt-video', 'fmt-v')}</div>
          <div class="split-col"><div class="split-col-head"><h4>音频流</h4><span class="hint">第 2 项，无视频轨</span></div>${formatCards('audio', state.splitAudio, 'split-audio', 'fmt-audio', 'fmt-a')}</div>
        </div>`;
        html += '<div class="split-summary" id="splitSummary" role="status" aria-live="polite"></div>';
      }
    }
    area.innerHTML = html;
    if (state.mediaType === 'video_audio' && state.mode === 'split') updateSplitSummary();
    syncFilterButton();
    updateSelected();
    updateGenerateState();
  }

  function updateSplitSummary() {
    const el = $('splitSummary');
    if (!el || !state.parse) return;
    const find = (id) => {
      for (const kind of ['video', 'audio', 'muxed']) {
        const hit = state.parse.formats[kind].find((x) => x.format_id === id);
        if (hit) return hit;
      }
      return null;
    };
    const v = find(state.splitVideo), a = find(state.splitAudio);
    el.textContent = (v && a)
      ? `最终选择：视频 ${v.format_id}（${v.vcodec || '编码未知'} / ${v.ext || '?'}），音频 ${a.format_id}（${a.acodec || '编码未知'} / ${a.ext || '?'}）。合并容器由后端按编码组合决定。`
      : '请在左右两栏各选一项，才能生成有效组合。';
  }

  function onFormatChange(e) {
    const el = e.target;
    const kind = el.dataset.kind;
    if (!kind) return;
    if (kind === 'mode') {
      state.mode = el.value;
      state.singleId = firstId('muxed');
      renderFormats();
      return;
    }
    if (kind === 'single') state.singleId = el.value;
    if (kind === 'split-video') state.splitVideo = el.value;
    if (kind === 'split-audio') state.splitAudio = el.value;
    if (kind === 'split-video' || kind === 'split-audio') updateSplitSummary();
    [...document.querySelectorAll('.fmt-item')].forEach((node) => {
      const input = node.querySelector('input[type=radio]');
      node.classList.toggle('selected', !!(input && input.checked));
    });
    updateSelected();
    updateGenerateState();
  }

  // ------------------------------------------------------------ 目录
  async function syncOutputDir() {
    const isAudio = state.mediaType === 'audio';
    state.dirKind = isAudio ? 'audio' : 'video';
    $('dirKindTag').textContent = isAudio ? '音频' : '视频';
    const saved = isAudio ? $('audioDir').value : $('videoDir').value;
    $('outputDir').value = saved || (isAudio ? state.defaults.audio : state.defaults.video);
    await checkDir(false);
  }

  function setDirStatus(text, cls) {
    const el = $('dirStatus');
    el.textContent = text;
    el.className = `dir-status ${cls || ''}`;
  }

  async function checkDir(persist = true) {
    const raw = $('outputDir').value.trim();
    state.dirValid = false;
    state.dirPath = '';
    $('outputDir').setAttribute('aria-invalid', 'true');
    if (!raw) { setDirStatus('请填写输出目录', 'bad'); updateGenerateState(); return; }
    setDirStatus('正在校验目录…', '');
    try {
      const r = await api('/api/check-dir', { method: 'POST', body: { path: raw } });
      state.dirValid = !!r.ok;
      state.dirPath = r.path || '';
      $('outputDir').setAttribute('aria-invalid', r.ok ? 'false' : 'true');
      setDirStatus(r.ok ? `✓ 目录有效且可写：${r.path}` : `✗ ${r.reason}`, r.ok ? 'ok' : 'bad');
      if (r.ok && persist) {
        // 用户选择的目录持久化到 SQLite，重启后保留
        const key = state.dirKind === 'audio' ? 'audio_dir' : 'video_dir';
        await saveSettings({ [key]: r.path }, true);
        setDirInput(state.dirKind === 'audio' ? 'audioDir' : 'videoDir', r.path);
      }
    } catch (e) {
      setDirStatus(`✗ 校验失败：${(e.payload && e.payload.message) || e.message}`, 'bad');
    }
    updateGenerateState();
  }

  function onDirInput() {
    clearTimeout(dirTimer);
    dirTimer = setTimeout(() => checkDir(true), 450);
  }

  async function loadDirs(path) {
    try {
      const r = await api('/api/dirs', { method: 'POST', body: { path } });
      state.modalPath = r.path;
      state.modalParent = r.parent;
      $('modalPath').textContent = `当前路径：${r.path}`;
      $('modalRoots').textContent = `允许根目录：${(r.roots || []).join('、')}`;
      $('btnParent').disabled = !r.parent;
      let list = (r.entries || []).length
        ? r.entries.map((x) => `<button class="modal-item" type="button" data-path="${esc(x.path)}"><span class="modal-item-name">${esc(x.name)}</span><span class="modal-item-slash" aria-hidden="true">/</span></button>`).join('')
        : '<div class="empty-note">该目录下没有可选的子文件夹（隐藏目录与文件不会显示）。</div>';
      if (r.warning) list += `<div class="empty-note warn-note">${esc(r.warning)}</div>`;
      $('modalList').innerHTML = list;
    } catch (e) {
      toast(`读取目录失败：${(e.payload && e.payload.message) || e.message}`);
    }
  }

  // 目录浏览弹窗服务于三个字段：主流程输出目录、设置抽屉内的音频 / 视频目录。
  function modalInputId(target) {
    return target === 'audio' ? 'audioDir' : target === 'video' ? 'videoDir' : 'outputDir';
  }

  function openDirModal(target = 'output') {
    state.modalTarget = target;
    const id = modalInputId(target);
    if (target === 'output') {
      state.modalPath = state.dirPath || $(id).value.trim() || state.roots[0] || '';
    } else {
      const fallback = target === 'audio' ? state.defaults.audio : state.defaults.video;
      state.modalPath = $(id).value.trim() || fallback || state.roots[0] || '';
    }
    $('modalNew').classList.add('hidden');
    openOverlay($('dirModal'), document.activeElement);
    loadDirs(state.modalPath);
  }

  function closeDirModal() { closeOverlay($('dirModal')); }

  async function createFolder() {
    const name = $('newFolderName').value.trim();
    if (!name) { toast('请输入文件夹名称'); return; }
    try {
      await api('/api/dirs/create', { method: 'POST', body: { parent: state.modalPath, name } });
      $('newFolderName').value = '';
      $('modalNew').classList.add('hidden');
      toast('文件夹已创建');
      await loadDirs(state.modalPath);
    } catch (e) {
      toast(`创建失败：${(e.payload && e.payload.message) || e.message}`);
    }
  }

  // ------------------------------------------------------------ 设置（SQLite 持久化）
  async function saveSettings(fields, silent = false) {
    try {
      const r = await api('/api/settings', { method: 'POST', body: fields });
      state.settings = r.settings;
      state.roots = r.allowed_roots;
      if (!silent) {
        $('settingsHint').textContent = '已保存，重启服务后仍然保留。';
        toast('设置已保存（重启后保留）');
      }
      return true;
    } catch (e) {
      if (!silent) {
        $('settingsHint').textContent = '';
        toast(`保存失败：${(e.payload && e.payload.message) || e.message}`);
      }
      return false;
    }
  }

  function saveAllSettings() {
    return saveSettings({
      audio_dir: $('audioDir').value.trim(),
      video_dir: $('videoDir').value.trim(),
      filename_rule: $('filenameRule').value,
      cookies_default: $('cookiesDefault').checked,
      chrome_profile: $('chromeProfile').value.trim(),
    });
  }

  // ------------------------------------------------------------ 命令
  function canGenerate() {
    return !!(state.parse && state.selected.length > 0 && state.dirValid &&
      $('filename').value.trim() && $('outputDir').value.trim());
  }

  // 生成命令时记录一次「选择签名」；之后任何输入变更都会让已展示的命令被标为过期。
  function currentSignature() {
    return [
      state.parse ? state.parse.parse_id : '', state.mediaType, state.mode,
      state.selected.join('+'), state.dirPath, $('filename').value.trim(),
      $('extPolicy').value, $('conflictGuard').checked ? '1' : '0',
      $('useCookies').checked ? '1' : '0', $('chromeProfile').value.trim(),
    ].join('|');
  }

  function syncCommandFreshness() {
    const el = $('commandStale');
    if (!el) return;
    const stale = !!(state.command && state.commandSignature &&
      state.commandSignature !== currentSignature());
    el.classList.toggle('hidden', !stale);
    $('commandBox').classList.toggle('is-stale', stale);
    $('btnCopy').disabled = stale;
    $('btnCopyRail').disabled = stale;
    if (stale) {
      el.textContent = '选择已变更，下面的命令对应上一次的选择。请重新生成命令后再复制。';
      setCopyLabels('需重新生成');
    } else if (state.command) {
      setCopyLabels('复制命令');
    }
  }

  function updateGenerateState() {
    const ok = canGenerate();
    $('btnGenerate').disabled = !ok;
    const missing = [];
    if (!state.parse) missing.push('先解析视频');
    if (state.parse && !state.selected.length) missing.push('选择格式');
    if (!state.dirValid) missing.push('输出目录有效');
    if (!$('filename').value.trim()) missing.push('文件名非空');
    const hint = $('generateHint');
    hint.textContent = ok ? '✓ 条件已满足，可生成命令。' : `还需：${missing.join('、')}`;
    hint.className = `generate-hint ${ok ? 'ok' : 'warn'}`;
    renderSummary();
    syncCommandFreshness();
  }

  async function generateCommand() {
    if (!canGenerate()) return;
    $('btnGenerate').disabled = true;
    $('commandError').classList.add('hidden');
    try {
      const r = await api('/api/command', {
        method: 'POST',
        body: {
          parse_id: state.parse.parse_id,
          media_type: state.mediaType,
          format_ids: state.selected,
          output_dir: state.dirPath,
          filename: $('filename').value.trim(),
          use_cookies: $('useCookies').checked,
          chrome_profile: $('chromeProfile').value.trim(),
          conflict_guard: $('conflictGuard').checked,
          ext_policy: $('extPolicy').value,
        },
      });
      state.command = r;
      state.commandSignature = currentSignature();
      renderCommand(r);
    } catch (e) {
      // 失败时清掉上一次的命令，避免展示与当前选择不匹配的过期命令
      state.command = null;
      state.commandSignature = '';
      $('commandBox').classList.add('hidden');
      $('btnCopyRail').classList.add('hidden');
      $('commandPlaceholder').classList.remove('hidden');
      setCopyLabels('复制命令');
      const p = e.payload || { message: e.message };
      $('commandError').innerHTML = `<div class="err-title">命令生成失败（${esc(p.code || 'ERROR')}）</div>` +
        `<div>${esc(p.message || '')}</div>` +
        (p.hint ? `<div class="err-hint">${esc(p.hint)}</div>` : '');
      $('commandError').classList.remove('hidden');
    } finally {
      updateGenerateState();
    }
  }

  function setCopyLabels(text) {
    $('btnCopy').textContent = text;
    $('btnCopyRail').textContent = text;
  }

  function renderCommand(r) {
    $('commandText').textContent = r.command;   // textContent，避免任何注入
    const cookiesOn = $('useCookies').checked;
    const profile = $('chromeProfile').value.trim();
    const rows = [
      ['格式选择器', `-f ${r.selector}`],
      ['输出目录', `-P ${r.output_dir}`],
      ['输出模板', `-o ${r.output_template}`],
      ['合并容器', r.merge_container ? `--merge-output-format ${r.merge_container}` : '不需要（单格式）'],
      ['预计扩展名', `.${r.expected_ext}`],
      ['Cookie 使用状态', cookiesOn ? `已启用，${profile ? `chrome:${profile}` : 'chrome 默认配置'}` : '未启用'],
    ];
    let html = rows.map(([k, v]) => `<div class="row"><span class="k">${esc(k)}</span><span>${esc(v)}</span></div>`).join('');
    if (r.container_reason) html += `<div class="row"><span class="k">容器判定依据</span><span>${esc(r.container_reason)}</span></div>`;
    $('commandDetail').innerHTML = html;
    $('commandNotes').innerHTML = `<ul>${(r.notes || []).map((n) => `<li>${esc(n)}</li>`).join('')}</ul>`;
    $('commandBox').classList.remove('hidden');
    $('commandPlaceholder').classList.add('hidden');
    setCopyLabels('复制命令');
    $('btnCopyRail').classList.remove('hidden');
    renderSummary();
    if (!window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
      $('commandBox').scrollIntoView({ block: 'nearest' });
    }
  }

  async function copyCommand() {
    const text = state.command && state.command.command;
    if (!text) { toast('请先生成命令'); return; }
    try {
      await navigator.clipboard.writeText(text);
    } catch (_) {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      try { document.execCommand('copy'); } catch (_) { /* 忽略 */ }
      document.body.removeChild(ta);
    }
    setCopyLabels('命令已复制');
    toast('命令已复制');
    setTimeout(() => setCopyLabels('复制命令'), 2200);
  }

  // ------------------------------------------------------------ 状态摘要与 Cookie 说明
  function updateCookieState() {
    const on = $('useCookies').checked;
    const profile = $('chromeProfile').value.trim();
    $('cookieState').textContent = on
      ? `当前：解析与生成的命令都会带上 --cookies-from-browser ${profile ? `chrome:${profile}` : 'chrome'}。Cookie 仅由本机 yt-dlp 读取，应用不接触其内容。`
      : '当前：未启用 Chrome Cookie。若视频需要登录/会员，可在「高级选项」勾选后重新解析。';
    // 走统一的生成状态入口，让 Cookie / profile 变更也参与命令过期判定
    updateGenerateState();
  }

  function renderSummary() {
    if (!$('sumMedia')) return;
    const ready = !!state.parse;
    $('sumMedia').textContent = ready ? mediaLabel(state.mediaType) : '未设置';

    let fmt = '未设置';
    if (ready) {
      if (!state.selected.length) fmt = '未选择';
      else if (state.mediaType === 'video_audio' && state.mode === 'split') {
        fmt = `视频 ${state.splitVideo} + 音频 ${state.splitAudio}`;
      } else fmt = `单文件，ID ${state.singleId || state.selected[0]}`;
    }
    $('sumFormat').textContent = fmt;

    const dirRaw = state.dirPath || $('outputDir').value.trim();
    $('sumDir').textContent = dirRaw ? shortPath(dirRaw) : '未设置';
    $('sumDir').title = dirRaw || '';
    $('sumDir').classList.toggle('is-bad', ready && !state.dirValid);

    const name = $('filename').value.trim();
    $('sumName').textContent = name || '未设置';
    $('sumName').title = name || '';

    const cookiesOn = $('useCookies').checked;
    const profile = $('chromeProfile').value.trim();
    $('sumCookie').textContent = cookiesOn
      ? (profile ? `已启用，${profile}` : '已启用，Chrome 默认')
      : '未启用';

    const container = $('sumContainer');
    if (state.command) {
      container.textContent = state.command.merge_container
        ? `${String(state.command.merge_container).toUpperCase()}，${state.command.auto_container ? '按编码自动判定' : '手动指定'}`
        : '单格式（无需合并）';
      container.title = state.command.container_reason || '';
    } else {
      container.textContent = '生成后判定';
      container.title = '合并容器由后端按实际编码判定，生成命令后回填。';
    }

    $('railCompact').textContent = ready
      ? `${mediaLabel(state.mediaType)}，${fmt}，${dirRaw ? shortPath(dirRaw) : '目录未定'}`
      : '尚未解析';
    $('railCompact').title = ready
      ? `${mediaLabel(state.mediaType)}，${fmt}，${dirRaw || '目录未定'}`
      : '尚未解析';
  }

  // ------------------------------------------------------------ 事件
  function bindEvents() {
    $('btnParse').addEventListener('click', doParse);
    $('btnRetry').addEventListener('click', doParse);
    $('urlInput').addEventListener('keydown', (e) => { if (e.key === 'Enter') doParse(); });

    $('useCookies').addEventListener('change', () => {
      $('cookiesDefault').checked = $('useCookies').checked;
      updateCookieState();
      saveSettings({ cookies_default: $('useCookies').checked }, true);
    });
    $('chromeProfile').addEventListener('change', () => {
      updateCookieState();
      saveSettings({ chrome_profile: $('chromeProfile').value.trim() }, true);
    });

    // 一级媒体类型：点击 + 键盘方向键 / Home / End（roving tabindex）
    $('mediaTabs').addEventListener('click', (e) => {
      const tab = e.target.closest('.tab');
      if (!tab || tab.disabled) return;
      state.mediaType = tab.dataset.media;
      state.mode = (state.parse && ((state.parse.counts || {}).muxed || 0) > 0) ? 'muxed' : 'split';
      resetSelectionForMedia();
      updateMediaTabs();
      renderFormats();
      syncOutputDir();
    });
    $('mediaTabs').addEventListener('keydown', (e) => {
      const tabs = [...document.querySelectorAll('#mediaTabs .tab')].filter((t) => !t.disabled);
      if (!tabs.length) return;
      const cur = tabs.indexOf(document.activeElement);
      let next = -1;
      if (e.key === 'ArrowRight' || e.key === 'ArrowDown') next = (cur + 1) % tabs.length;
      else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') next = (cur - 1 + tabs.length) % tabs.length;
      else if (e.key === 'Home') next = 0;
      else if (e.key === 'End') next = tabs.length - 1;
      else return;
      e.preventDefault();
      tabs[next].focus();
      tabs[next].click();
    });

    $('formatArea').addEventListener('change', onFormatChange);

    // 排序 / 筛选：只重排渲染副本，不触碰 state.parse 与接口
    $('formatSort').addEventListener('change', () => renderFormats());
    $('formatFilter').addEventListener('input', () => {
      syncFilterButton();
      clearTimeout(filterTimer);
      filterTimer = setTimeout(() => renderFormats(), 150);
    });
    $('btnClearFilter').addEventListener('click', () => {
      $('formatFilter').value = '';
      syncFilterButton();
      renderFormats();
      $('formatFilter').focus();
    });

    document.querySelectorAll('[data-action]').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        const action = e.currentTarget.dataset.action;
        if (action === 'use-title' && state.parse) {
          $('filename').value = state.parse.suggested_names.title || 'video';
          $('nameHint').textContent = '已切换为清理后的完整视频标题。';
        }
        if (action === 'use-song' && state.parse) {
          $('filename').value = state.parse.suggested_names.filename || state.parse.suggested_names.title || 'video';
          $('nameHint').textContent = `已切换为推测曲名：${state.parse.suggested_names.basis || ''}`;
        }
        updateGenerateState();
      });
    });

    $('outputDir').addEventListener('input', onDirInput);
    $('outputDir').addEventListener('change', () => checkDir(true));
    $('btnCheckDir').addEventListener('click', () => checkDir(true));
    $('filename').addEventListener('input', updateGenerateState);
    $('extPolicy').addEventListener('change', updateGenerateState);
    $('conflictGuard').addEventListener('change', updateGenerateState);
    $('filenameRule').addEventListener('change', () => {
      if (state.parse) applyDefaultFilename(state.parse.suggested_names);
    });

    // 设置抽屉
    $('btnSettings').addEventListener('click', openDrawer);
    $('btnCloseSettings').addEventListener('click', closeDrawer);
    $('settingsBackdrop').addEventListener('click', closeDrawer);
    $('railToggle').addEventListener('click', () => {
      setRailExpanded(!$('summaryRail').classList.contains('expanded'));
    });

    // 目录浏览（三个入口共用同一个弹窗，按 modalTarget 回填）
    $('btnBrowse').addEventListener('click', () => openDirModal('output'));
    document.querySelectorAll('[data-browse]').forEach((btn) => {
      btn.addEventListener('click', () => openDirModal(btn.dataset.browse));
    });
    ['audioDir', 'videoDir'].forEach((id) => {
      $(id).addEventListener('click', () => openDirModal(id === 'audioDir' ? 'audio' : 'video'));
    });
    $('btnCloseModal').addEventListener('click', closeDirModal);
    $('btnParent').addEventListener('click', () => { if (state.modalParent) loadDirs(state.modalParent); });
    $('modalList').addEventListener('click', (e) => {
      const item = e.target.closest('[data-path]');
      if (item) loadDirs(item.dataset.path);
    });
    $('btnNewFolder').addEventListener('click', () => $('modalNew').classList.toggle('hidden'));
    $('btnCancelNew').addEventListener('click', () => $('modalNew').classList.add('hidden'));
    $('btnCreateFolder').addEventListener('click', createFolder);
    $('newFolderName').addEventListener('keydown', (e) => { if (e.key === 'Enter') createFolder(); });
    $('btnPickDir').addEventListener('click', () => {
      const target = state.modalTarget;
      setDirInput(modalInputId(target), state.modalPath);
      closeDirModal();
      if (target === 'output') {
        checkDir(true);
      } else {
        // 设置抽屉内目录只读，值来自服务端目录浏览；由「保存设置」统一持久化
        toast('已选择文件夹，点「保存设置」后重启仍保留');
      }
    });
    $('dirModal').addEventListener('click', (e) => { if (e.target === $('dirModal')) closeDirModal(); });

    $('btnGenerate').addEventListener('click', generateCommand);
    $('btnCopy').addEventListener('click', copyCommand);
    $('btnCopyRail').addEventListener('click', copyCommand);
    $('btnSaveSettings').addEventListener('click', saveAllSettings);
    $('btnRefreshTools').addEventListener('click', async () => {
      try {
        const d = await api('/api/tools?refresh=1');
        state.tools = d;
        renderTools(d);
        toast('已重新检查本机工具');
      } catch (e) { toast(`检查失败：${e.message}`); }
    });

    // 覆盖层：Escape 关闭最上层、Tab 焦点循环
    document.addEventListener('keydown', (e) => {
      const overlay = activeOverlay();
      if (!overlay) return;
      if (e.key === 'Escape') {
        e.preventDefault();
        if (overlay === $('dirModal')) closeDirModal(); else closeDrawer();
        return;
      }
      if (e.key === 'Tab') {
        const list = focusables(overlay);
        if (!list.length) return;
        const first = list[0], last = list[list.length - 1];
        const inside = overlay.contains(document.activeElement);
        if (e.shiftKey && (!inside || document.activeElement === first)) {
          e.preventDefault(); last.focus();
        } else if (!e.shiftKey && (!inside || document.activeElement === last)) {
          e.preventDefault(); first.focus();
        }
      }
    });
  }

  init();
})();
