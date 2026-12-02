/* yt-dlp Dashboard 前端：纯原生 JS，无构建流程、无外部依赖。
   所有来自服务端 / 用户输入的内容插入 DOM 前一律 esc()。 */
(() => {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const ESC_MAP = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
  const esc = (v) => String(v == null ? '' : v).replace(/[&<>"']/g, (c) => ESC_MAP[c]);

  const state = {
    csrf: '', tools: {}, settings: {}, limits: {}, roots: [], defaults: { audio: '', video: '' },
    parse: null, mediaType: 'video_audio', mode: 'muxed',
    singleId: '', splitVideo: '', splitAudio: '', selected: [],
    dirKind: 'video', dirValid: false, dirPath: '',
    modalPath: '', modalParent: null, modalTarget: 'output', command: null,
  };

  let toastTimer = null;
  let dirTimer = null;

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

  // ------------------------------------------------------------ 初始化
  async function init() {
    bindEvents();
    try {
      const d = await api('/api/bootstrap');
      state.csrf = d.csrf_token;
      state.tools = d.tools;
      state.settings = d.settings;
      state.limits = d.limits || {};
      state.roots = d.allowed_roots;
      state.defaults = { audio: d.default_audio_dir, video: d.default_video_dir };
      renderTools(d.tools);
      fillSettings(d);
      updateCookieState();
      await syncOutputDir();
    } catch (e) {
      $('toolStatus').textContent = '初始化失败：请确认服务已启动';
      $('toolStatus').className = 'tool-status bad';
      toast(`初始化失败：${e.message}`);
    }
  }

  function renderTools(tools) {
    const y = tools.ytdlp || {}, f = tools.ffmpeg || {}, p = tools.ffprobe || {};
    const el = $('toolStatus');
    const ok = y.ok && f.ok && p.ok;
    el.className = `tool-status ${ok ? 'ok' : 'bad'}`;
    const parts = [];
    parts.push(y.ok ? `yt-dlp ${y.version_number || y.version}` : 'yt-dlp 未检测到');
    parts.push(`${f.ok ? 'FFmpeg ✓' : 'FFmpeg ✗'} / ${p.ok ? 'FFprobe ✓' : 'FFprobe ✗'}`);
    if (y.version_ok === false) parts.push('版本偏旧');
    el.textContent = parts.join(' · ');
    el.title = y.warning || (y.error || '');
  }

  // 侧栏目录只读：填入路径同时把完整路径放进 title，避免长路径被输入框裁掉后看不到
  function setDirInput(id, path) {
    const el = $(id);
    el.value = path || '';
    // 只有侧栏只读框可点击选择；主流程 outputDir 可编辑，不显示误导性提示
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

  // ------------------------------------------------------------ 解析
  async function doParse() {
    const url = $('urlInput').value.trim();
    if (!url) { showParseError({ code: 'EMPTY_URL', message: '请先输入视频网址' }); return; }

    state.parse = null;
    state.command = null;
    state.selected = [];
    $('resultCard').classList.add('hidden');
    $('outputCard').classList.add('hidden');
    $('commandCard').classList.add('hidden');
    $('parseError').classList.add('hidden');
    $('btnRetry').classList.add('hidden');
    $('btnParse').disabled = true;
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
      renderParseResult(d);
    } catch (e) {
      $('parseStatus').classList.add('hidden');
      showParseError(e.payload || { message: e.message });
    } finally {
      $('btnParse').disabled = false;
    }
  }

  function showParseError(p) {
    const code = p.code || 'ERROR';
    let html = `<div class="err-title">解析失败（${esc(code)}）</div><div>${esc(p.message || '未知错误')}</div>`;
    if (p.hint) html += `<div class="err-hint">建议：${esc(p.hint)}</div>`;
    if (p.auth_required) html += '<div class="err-hint">该内容可能需要登录或会员权限：可勾选「使用本机 Chrome 登录状态」后重试。</div>';
    if (code === 'TIMEOUT') html += '<div class="err-hint">这是超时提示，可在 .env 中调大 YTDLP_PARSE_TIMEOUT 后重启服务。</div>';
    if (code === 'COOKIE_LOCKED') html += '<div class="err-hint">应用不会自动重试，也不会读取或显示任何 Cookie / 认证数据。</div>';
    $('parseError').innerHTML = html;
    $('parseError').classList.remove('hidden');
    $('btnRetry').classList.remove('hidden');
  }

  function renderParseResult(d) {
    const v = d.video || {};
    const items = [
      ['来源网站', `${v.source || '未知'}${v.domain ? ` · ${v.domain}` : ''}`],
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

    const auth = d.auth || {};
    if (auth.required) {
      $('authBanner').innerHTML = `<strong>需要登录 / 可能需要会员</strong>：${esc(auth.hint || '')}` +
        `<br><span>判断依据：${esc(auth.source || 'yt-dlp 实际结果')}。未勾选 Chrome Cookie 时可勾选后重新解析。</span>`;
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

    $('resultCard').classList.remove('hidden');
    $('outputCard').classList.remove('hidden');
    $('commandCard').classList.remove('hidden');
    $('commandBox').classList.add('hidden');
    $('commandError').classList.add('hidden');

    resetSelectionForMedia();
    updateMediaTabs();
    renderFormats();
    syncOutputDir();
    updateCookieState();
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
    [...document.querySelectorAll('#mediaTabs .tab')].forEach((t) => {
      t.classList.toggle('active', t.dataset.media === state.mediaType);
    });
    const notes = {
      video_audio: '选择 1 个已含音视频的合并格式，或选择 1 个视频流 + 1 个音频流由 yt-dlp 合并。',
      audio: '仅列出 yt-dlp 实际返回的纯音频流（无视频轨）。',
      video: '仅列出 yt-dlp 实际返回的纯视频流（无音频轨），不会自动补音频。',
    };
    $('tabNote').textContent = notes[state.mediaType] || '';
    $('dirKindTag').textContent = state.mediaType === 'audio' ? '音频' : '视频';
  }

  // ------------------------------------------------------------ 格式渲染
  function fmtTitle(item) {
    if (item.kind === 'audio') {
      const br = item.abr || item.tbr || item.vbr;
      return `音频 ${br ? `${Math.round(br)} kbps` : '码率未知'} · ${item.ext || '未知容器'}`;
    }
    const quality = item.height ? `${item.height}p`
      : (item.width && item.height ? `${item.width}×${item.height}` : '分辨率未知');
    const fps = item.fps ? ` · ${Number(item.fps).toFixed(0)} fps` : '';
    const note = item.format_note ? ` · ${item.format_note}` : '';
    return `${quality}${fps}${note}${item.kind === 'muxed' ? ' · 已含音视频' : ''}`;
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
      ? `<div style="color:var(--warn);margin-top:4px">${esc(item.auth_note || '')}</div>` : '';
    return `<div class="fmt-detail">${text}${authLine}</div>`;
  }

  function singleFormatList(kind, selectedId) {
    const list = (state.parse && state.parse.formats[kind]) || [];
    if (!list.length) return '<div class="empty-note">本次解析结果中没有该类型的格式。</div>';
    return `<div class="format-list">${list.map((item) => {
      const checked = item.format_id === selectedId ? 'checked' : '';
      const cls = item.format_id === selectedId ? ' selected' : '';
      return `<label class="fmt-item${cls}">
        <div class="fmt-head">
          <input type="radio" name="fmt" data-kind="single" value="${esc(item.format_id)}" ${checked}>
          <div class="fmt-body">
            <div class="fmt-line">
              <span class="fmt-title">${esc(fmtTitle(item))}</span>
              <span class="fmt-id">ID ${esc(item.format_id)}</span>
              ${fmtBadges(item)}
              ${fmtSize(item)}
            </div>
            ${fmtDetail(item)}
          </div>
        </div>
      </label>`;
    }).join('')}</div>`;
  }

  function splitOptions(kind, selectedId) {
    const list = (state.parse && state.parse.formats[kind]) || [];
    return list.map((item) => {
      const sel = item.format_id === selectedId ? 'selected' : '';
      const size = item.size_kind === 'unknown' ? '大小未知'
        : `${item.size_kind === 'approx' ? '约 ' : ''}${humanSize(item.size_bytes)}${item.size_kind === 'approx' ? '（估算）' : ''}`;
      return `<option value="${esc(item.format_id)}" ${sel}>${esc(fmtTitle(item))} · ID ${esc(item.format_id)} · ${esc(size)}${item.best ? ' · 最高可用' : ''}</option>`;
    }).join('');
  }

  function renderFormats() {
    const area = $('formatArea');
    if (!state.parse) { area.innerHTML = ''; return; }

    if (state.mediaType !== 'video_audio') {
      area.innerHTML = singleFormatList(state.mediaType, state.singleId);
    } else {
      const canMuxed = ((state.parse.counts || {}).muxed || 0) > 0;
      const canSplit = ((state.parse.counts || {}).video || 0) > 0 && ((state.parse.counts || {}).audio || 0) > 0;
      if (state.mode === 'muxed' && !canMuxed) state.mode = 'split';
      if (state.mode === 'split' && !canSplit) state.mode = 'muxed';

      let html = '<div class="mode-switch">';
      html += `<label class="check"><input type="radio" name="fmtmode" data-kind="mode" value="muxed" ${state.mode === 'muxed' ? 'checked' : ''} ${canMuxed ? '' : 'disabled'}><span>单文件（已含音视频）${canMuxed ? '' : ' · 本次无此格式'}</span></label>`;
      html += `<label class="check"><input type="radio" name="fmtmode" data-kind="mode" value="split" ${state.mode === 'split' ? 'checked' : ''} ${canSplit ? '' : 'disabled'}><span>视频流 + 音频流合并${canSplit ? '' : ' · 本次无此组合'}</span></label>`;
      html += '</div>';

      if (state.mode === 'muxed') {
        html += singleFormatList('muxed', state.singleId);
      } else {
        html += `<div class="split-grid">
          <div class="split-col"><h4>视频流</h4>
            <select class="input" data-kind="split-video" id="splitVideo">${splitOptions('video', state.splitVideo)}</select>
            <span class="hint">按清晰度 / 码率排序，标注「最高可用」的是排序第一项。</span></div>
          <div class="split-col"><h4>音频流</h4>
            <select class="input" data-kind="split-audio" id="splitAudio">${splitOptions('audio', state.splitAudio)}</select>
            <span class="hint">合并容器由后端按实际编码自动判定：兼容 MP4 用 MP4，否则用 MKV。</span></div>
        </div>`;
        html += `<div class="tab-note" id="splitSummary"></div>`;
      }
      area.innerHTML = html;
      updateSplitSummary();
    }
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
      ? `将生成选择器 ${v.format_id}+${a.format_id}（视频 ${v.vcodec} / ${v.ext}，音频 ${a.acodec} / ${a.ext}），合并容器由后端按编码组合决定。`
      : '请选择一组视频流与音频流。';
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
    if (kind === 'split-video') { state.splitVideo = el.value; updateSplitSummary(); }
    if (kind === 'split-audio') { state.splitAudio = el.value; updateSplitSummary(); }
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
    if (!raw) { setDirStatus('请填写输出目录', 'bad'); updateGenerateState(); return; }
    setDirStatus('正在校验目录…', '');
    try {
      const r = await api('/api/check-dir', { method: 'POST', body: { path: raw } });
      state.dirValid = !!r.ok;
      state.dirPath = r.path || '';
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
      $('modalPath').textContent = r.path;
      $('modalRoots').textContent = `允许根目录：${(r.roots || []).join('  |  ')}`;
      $('btnParent').disabled = !r.parent;
      let list = (r.entries || []).length
        ? r.entries.map((x) => `<button class="modal-item" type="button" data-path="${esc(x.path)}">📁 ${esc(x.name)}</button>`).join('')
        : '<div class="empty-note">该目录下没有可选的子文件夹（隐藏目录与文件不会显示）。</div>';
      if (r.warning) list += `<div class="empty-note" style="border-color:#fde68a;color:#92400e">${esc(r.warning)}</div>`;
      $('modalList').innerHTML = list;
    } catch (e) {
      toast(`读取目录失败：${(e.payload && e.payload.message) || e.message}`);
    }
  }

  // 目录浏览弹窗服务于三个字段：主流程输出目录、侧栏音频目录、侧栏视频目录。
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
    $('dirModal').classList.remove('hidden');
    loadDirs(state.modalPath);
  }

  function closeDirModal() { $('dirModal').classList.add('hidden'); }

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

  // ------------------------------------------------------------ 设置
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

  function updateGenerateState() {
    const ok = canGenerate();
    $('btnGenerate').disabled = !ok;
    const missing = [];
    if (!state.parse) missing.push('先解析视频');
    if (state.parse && !state.selected.length) missing.push('选择格式');
    if (!state.dirValid) missing.push('输出目录有效');
    if (!$('filename').value.trim()) missing.push('文件名非空');
    $('generateHint').textContent = ok ? '全部条件已满足，可生成命令。' : `需满足：${missing.join('、')}`;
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
      renderCommand(r);
    } catch (e) {
      const p = e.payload || { message: e.message };
      $('commandError').innerHTML = `<div class="err-title">命令生成失败（${esc(p.code || 'ERROR')}）</div>` +
        `<div>${esc(p.message || '')}</div>` +
        (p.hint ? `<div class="err-hint">${esc(p.hint)}</div>` : '');
      $('commandError').classList.remove('hidden');
    } finally {
      updateGenerateState();
    }
  }

  function renderCommand(r) {
    $('commandText').textContent = r.command;   // textContent，避免任何注入
    const rows = [
      ['格式选择器', `-f ${r.selector}`],
      ['输出目录', `-P ${r.output_dir}`],
      ['输出模板', `-o ${r.output_template}`],
      ['合并容器', r.merge_container ? `--merge-output-format ${r.merge_container}` : '不需要（单格式）'],
      ['预计扩展名', `.${r.expected_ext}`],
    ];
    let html = rows.map(([k, v]) => `<div class="row"><span class="k">${esc(k)}</span><span>${esc(v)}</span></div>`).join('');
    if (r.container_reason) html += `<div class="row"><span class="k">容器判定依据</span><span>${esc(r.container_reason)}</span></div>`;
    $('commandDetail').innerHTML = html;
    $('commandNotes').innerHTML = `<ul>${(r.notes || []).map((n) => `<li>${esc(n)}</li>`).join('')}</ul>`;
    $('commandBox').classList.remove('hidden');
    $('btnCopy').textContent = '复制命令';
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
    $('btnCopy').textContent = '命令已复制';
    toast('命令已复制');
    setTimeout(() => { $('btnCopy').textContent = '复制命令'; }, 2200);
  }

  function updateCookieState() {
    const on = $('useCookies').checked;
    const profile = $('chromeProfile').value.trim();
    $('cookieState').textContent = on
      ? `当前：解析与生成的命令都会带上 --cookies-from-browser ${profile ? `chrome:${profile}` : 'chrome'}。Cookie 仅由本机 yt-dlp 读取，应用不接触其内容。`
      : '当前：未启用 Chrome Cookie。若视频需要登录/会员，可在上方勾选后重新解析。';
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

    $('formatArea').addEventListener('change', onFormatChange);
    $('formatArea').addEventListener('click', (e) => {
      // label 内的 radio 点击后由 change 事件处理 selected 样式
      if (e.target.matches('input[type=radio]')) return;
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
        // 侧栏目录只读，值来自服务端目录浏览；由「保存设置」统一持久化
        toast('已选择文件夹，点「保存设置」后重启仍保留');
      }
    });
    $('dirModal').addEventListener('click', (e) => { if (e.target === $('dirModal')) closeDirModal(); });

    $('btnGenerate').addEventListener('click', generateCommand);
    $('btnCopy').addEventListener('click', copyCommand);
    $('btnSaveSettings').addEventListener('click', saveAllSettings);
    $('btnRefreshTools').addEventListener('click', async () => {
      try {
        const d = await api('/api/tools?refresh=1');
        state.tools = d;
        renderTools(d);
        toast('已重新检查本机工具');
      } catch (e) { toast(`检查失败：${e.message}`); }
    });
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') closeDirModal();
    });
  }

  init();
})();
