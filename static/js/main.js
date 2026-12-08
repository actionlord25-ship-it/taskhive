/* TaskHive front-end. Vanilla JS.
   NOTE: theme is saved in the database through POST /api/save-theme.
   No browser storage APIs or cookies are used for the theme (or anything else) here. */
(function () {
  'use strict';
  var $ = function (s, r) { return (r || document).querySelector(s); };
  var $$ = function (s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); };
  var csrfToken = function () { var m = $('meta[name="csrf-token"]'); return m ? m.getAttribute('content') : ''; };
  var fmt = function (n) { return '₦' + Math.round(n).toLocaleString('en-NG'); };

  /* ---------------- Toasts (no alert()) ---------------- */
  var ICON_OK = '<svg class="ic" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"/><polyline points="22 4 12 14.01 9 11.01"/></svg>';
  var ICON_ERR = '<svg class="ic" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg>';
  function toast(message, type) {
    var root = $('#toast-root'); if (!root) return;
    type = type === 'error' ? 'error' : 'success';
    var t = document.createElement('div');
    t.className = 'toast ' + type; t.setAttribute('role', type === 'error' ? 'alert' : 'status');
    t.innerHTML = type === 'error' ? ICON_ERR : ICON_OK;
    var span = document.createElement('span'); span.textContent = message; t.appendChild(span);
    var x = document.createElement('button'); x.className = 'toast-x'; x.type = 'button'; x.setAttribute('aria-label', 'Dismiss'); x.textContent = '×'; t.appendChild(x);
    root.appendChild(t);
    var close = function () { if (!t.parentNode) return; t.classList.add('out'); setTimeout(function () { t.remove(); }, 260); };
    x.addEventListener('click', close); setTimeout(close, 3500);
  }
  window.toast = toast;
  (window.__FLASH || []).forEach(function (f) { toast(f[1], f[0] === 'error' ? 'error' : 'success'); });

  /* ---------------- Theme (DB-backed) ---------------- */
  document.addEventListener('click', function (e) {
    var btn = e.target.closest('.js-theme-toggle'); if (!btn) return;
    e.preventDefault();
    var root = document.documentElement;
    var newTheme = root.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
    fetch('/api/save-theme', {
      method: 'POST', credentials: 'same-origin',
      headers: {'Content-Type': 'application/json', 'X-CSRFToken': csrfToken()},
      body: JSON.stringify({theme: newTheme})
    }).then(function (res) { return res.json(); }).then(function (data) {
      if (data && data.success) {
        root.setAttribute('data-theme', newTheme); document.body.className = 'theme-' + newTheme;
        var cur = $('#theme-current'); if (cur) cur.textContent = newTheme.charAt(0).toUpperCase() + newTheme.slice(1);
        toast('Theme saved'); buildCharts();
      } else { toast('Could not save your theme. Please try again.', 'error'); }
    }).catch(function () { toast('Network error. Theme not saved.', 'error'); });
  });

  /* ---------------- Modals + confirm dialog ---------------- */
  function openModal(modal, trigger) {
    if (!modal) return;
    if (trigger) {
      var form = $('form', modal);
      if (trigger.dataset.action && form) form.setAttribute('action', trigger.dataset.action);
      if (trigger.dataset.fill) {
        var data = {}; try { data = JSON.parse(trigger.dataset.fill); } catch (e) {}
        Object.keys(data).forEach(function (k) {
          $$('[name="' + k + '"]', modal).forEach(function (el) { el.value = data[k] == null ? '' : data[k]; });
          $$('[data-bind="' + k + '"]', modal).forEach(function (el) { el.textContent = data[k]; });
        });
      }
    }
    modal.hidden = false; document.body.style.overflow = 'hidden';
    var f = $('input:not([type=hidden]),textarea,select', modal); if (f) setTimeout(function () { f.focus(); }, 30);
  }
  function closeModal(modal) { if (!modal) return; modal.hidden = true; if (!$('.modal:not([hidden])')) document.body.style.overflow = ''; }
  document.addEventListener('click', function (e) {
    var op = e.target.closest('[data-modal-open]');
    if (op) { e.preventDefault(); openModal(document.getElementById(op.dataset.modalOpen), op); return; }
    if (e.target.closest('[data-modal-close]')) { closeModal(e.target.closest('.modal')); return; }
    if (e.target.classList && e.target.classList.contains('modal')) closeModal(e.target);
  });
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') { $$('.modal:not([hidden])').forEach(closeModal); var lb = $('.lightbox'); if (lb) lb.remove(); $$('.dropdown.open').forEach(function (d) { d.classList.remove('open'); }); }
  });

  function confirmDialog(message) {
    return new Promise(function (resolve) {
      var m = document.createElement('div'); m.className = 'modal'; m.setAttribute('role', 'alertdialog');
      m.innerHTML = '<div class="modal-card"><h3>Please confirm</h3><p class="muted"></p><div class="row-gap"><button type="button" class="btn btn-ghost" data-no>Cancel</button><button type="button" class="btn btn-primary" data-yes>Confirm</button></div></div>';
      $('p', m).textContent = message; document.body.appendChild(m); document.body.style.overflow = 'hidden';
      var done = function (v) { m.remove(); if (!$('.modal:not([hidden])')) document.body.style.overflow = ''; resolve(v); };
      $('[data-yes]', m).addEventListener('click', function () { done(true); });
      $('[data-no]', m).addEventListener('click', function () { done(false); });
      m.addEventListener('click', function (e) { if (e.target === m) done(false); });
      $('[data-yes]', m).focus();
    });
  }
  document.addEventListener('submit', function (e) {
    var form = e.target;
    if (form.dataset && form.dataset.confirm && form.dataset.confirmed !== '1') {
      e.preventDefault();
      confirmDialog(form.dataset.confirm).then(function (ok) { if (ok) { form.dataset.confirmed = '1'; form.submit(); } });
      return;
    }
    if (form.hasAttribute && form.hasAttribute('data-submit-once')) {
      setTimeout(function () { if (!e.defaultPrevented) $$('button[type=submit]', form).forEach(function (b) { b.disabled = true; }); }, 0);
    }
  });
  window.addEventListener('pageshow', function () { $$('form[data-submit-once] button[type=submit]').forEach(function (b) { b.disabled = false; }); });

  /* ---------------- Dropdowns, sidebar, nav ---------------- */
  document.addEventListener('click', function (e) {
    var tg = e.target.closest('[data-dropdown-toggle]');
    $$('.dropdown.open').forEach(function (d) { if (!tg || !d.contains(tg)) d.classList.remove('open'); });
    if (tg) {
      var dd = tg.closest('[data-dropdown]'); dd.classList.toggle('open');
      if (dd.classList.contains('open') && tg.hasAttribute('data-notif-toggle') && $('#bell-count')) {
        fetch('/api/notifications/read', {method: 'POST', credentials: 'same-origin', headers: {'X-CSRFToken': csrfToken()}})
          .then(function () { setTimeout(function () { var b = $('#bell-count'); if (b) b.remove(); $$('.notif.unread').forEach(function (n) { n.classList.remove('unread'); }); }, 1200); });
      }
    }
    var st = e.target.closest('[data-sidebar-toggle]');
    if (st) { var shell = $('#app-shell'); if (window.innerWidth <= 900) shell.classList.toggle('sb-open'); else shell.classList.toggle('collapsed'); }
    if (e.target.closest('[data-sidebar-close]')) $('#app-shell').classList.remove('sb-open');
    if (e.target.closest('[data-nav-toggle]')) $('#pub-links').classList.toggle('open');
    var pw = e.target.closest('[data-pw-toggle]');
    if (pw) { var inp = $('input', pw.parentNode); inp.type = inp.type === 'password' ? 'text' : 'password'; }
  });

  /* ---------------- Tabs ---------------- */
  $$('[data-tabs]').forEach(function (bar) {
    var tabs = $$('[data-tab]', bar), panes = $$('[data-pane]');
    function activate(name) {
      var ok = tabs.some(function (t) { return t.dataset.tab === name; }); if (!ok) name = tabs[0].dataset.tab;
      tabs.forEach(function (t) { t.classList.toggle('on', t.dataset.tab === name); });
      panes.forEach(function (p) { p.hidden = p.dataset.pane !== name; });
    }
    tabs.forEach(function (t) { t.addEventListener('click', function () { activate(t.dataset.tab); history.replaceState(null, '', '#' + t.dataset.tab); }); });
    activate((location.hash || '').replace('#', '') || tabs[0].dataset.tab);
    window.addEventListener('hashchange', function () { activate((location.hash || '').replace('#', '')); });
  });
  $$('[data-role-tabs]').forEach(function (bar) {
    var input = $('#role-input');
    $$('[data-role]', bar).forEach(function (b) { b.addEventListener('click', function () {
      $$('[data-role]', bar).forEach(function (x) { x.classList.toggle('on', x === b); }); if (input) input.value = b.dataset.role; }); });
  });

  /* ---------------- Copy ---------------- */
  document.addEventListener('click', function (e) {
    var b = e.target.closest('[data-copy]'); if (!b) return;
    var text = b.dataset.copy;
    var ok = function () { toast('Copied to clipboard'); };
    if (navigator.clipboard && window.isSecureContext) { navigator.clipboard.writeText(text).then(ok, function () { toast('Copy failed', 'error'); }); }
    else { var ta = document.createElement('textarea'); ta.value = text; ta.style.position = 'fixed'; ta.style.opacity = '0'; document.body.appendChild(ta); ta.select();
      try { document.execCommand('copy'); ok(); } catch (err) { toast('Copy failed', 'error'); } ta.remove(); }
  });

  /* ---------------- Image dropzones with preview ---------------- */
  var MAX_BYTES = 5 * 1024 * 1024;
  $$('[data-dropzone]').forEach(function (zone) {
    var input = $('input[type=file]', zone), img = $('.dz-preview', zone), empty = $('.dz-empty', zone);
    function show(file) {
      if (!file) return;
      if (['image/jpeg', 'image/png'].indexOf(file.type) === -1) { toast('Only JPG or PNG images are allowed.', 'error'); input.value = ''; return; }
      if (file.size > MAX_BYTES) { toast('Image is too large. Maximum size is 5MB.', 'error'); input.value = ''; return; }
      img.src = URL.createObjectURL(file); img.hidden = false; if (empty) empty.hidden = true;
    }
    input.addEventListener('change', function () { show(input.files[0]); });
    ['dragenter', 'dragover'].forEach(function (ev) { zone.addEventListener(ev, function (e) { e.preventDefault(); zone.classList.add('drag'); }); });
    ['dragleave', 'drop'].forEach(function (ev) { zone.addEventListener(ev, function (e) { e.preventDefault(); zone.classList.remove('drag'); }); });
    zone.addEventListener('drop', function (e) {
      if (e.dataTransfer && e.dataTransfer.files.length) { try { input.files = e.dataTransfer.files; show(input.files[0]); } catch (err) { toast('Drag & drop is not supported here. Tap to choose a file.', 'error'); } }
    });
  });
  $$('form[data-autosubmit-file] input[type=file]').forEach(function (inp) { inp.addEventListener('change', function () {
    var f = inp.files[0]; if (!f) return;
    if (['image/jpeg', 'image/png'].indexOf(f.type) === -1 || f.size > MAX_BYTES) { toast('Choose a JPG or PNG image up to 5MB.', 'error'); inp.value = ''; return; }
    inp.form.submit(); }); });
  $$('select[data-autosubmit]').forEach(function (s) { s.addEventListener('change', function () { s.form.submit(); }); });

  /* ---------------- Lightbox ---------------- */
  document.addEventListener('click', function (e) {
    var im = e.target.closest('img[data-lightbox]'); if (!im) return;
    var lb = document.createElement('div'); lb.className = 'lightbox'; var big = document.createElement('img'); big.src = im.src; big.alt = im.alt || 'Preview';
    lb.appendChild(big); lb.addEventListener('click', function () { lb.remove(); }); document.body.appendChild(lb);
  });

  /* ---------------- Animated counters ---------------- */
  var reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  function countUp(el) {
    var target = parseInt(el.dataset.count, 10) || 0, prefix = el.dataset.prefix || '', start = null, dur = 1300;
    if (reduce || target === 0) { el.textContent = prefix + target.toLocaleString('en-NG'); return; }
    function step(ts) { if (!start) start = ts; var p = Math.min((ts - start) / dur, 1), eased = 1 - Math.pow(1 - p, 3);
      el.textContent = prefix + Math.round(target * eased).toLocaleString('en-NG'); if (p < 1) requestAnimationFrame(step); }
    requestAnimationFrame(step);
  }
  var counters = $$('[data-count]');
  if ('IntersectionObserver' in window) {
    var io = new IntersectionObserver(function (entries) { entries.forEach(function (en) { if (en.isIntersecting) { countUp(en.target); io.unobserve(en.target); } }); }, {threshold: .4});
    counters.forEach(function (c) { io.observe(c); });
  } else { counters.forEach(countUp); }

  /* ---------------- Charts (Chart.js) ---------------- */
  var charts = [], PALETTE = ['#0F6CFF', '#FF8C42', '#00C853', '#7C5CFF', '#E53935', '#14B8A6', '#F59E0B', '#64748B'];
  function css(v) { return getComputedStyle(document.documentElement).getPropertyValue(v).trim(); }
  function buildCharts() {
    if (typeof Chart === 'undefined') return;
    charts.forEach(function (c) { c.destroy(); }); charts = [];
    var muted = css('--muted') || '#64748B', grid = css('--border') || '#E2E8F0', surface = css('--surface') || '#fff';
    $$('canvas[data-chart]').forEach(function (cv) {
      var srcEl = document.getElementById(cv.dataset.source); if (!srcEl) return;
      var data; try { data = JSON.parse(srcEl.textContent); } catch (e) { return; }
      var type = cv.dataset.chart, isDough = type === 'doughnut', hasY1 = false;
      data.datasets.forEach(function (ds, i) {
        var color = ds.color || PALETTE[i % PALETTE.length], t = ds.type || type;
        if (isDough) { ds.backgroundColor = data.labels.map(function (_, k) { return PALETTE[k % PALETTE.length]; }); ds.borderColor = surface; ds.borderWidth = 3; }
        else if (t === 'line') { ds.borderColor = color; ds.backgroundColor = color + '22'; ds.fill = !ds.type; ds.tension = .35; ds.pointRadius = 3; ds.borderWidth = 2.5; }
        else { ds.backgroundColor = color; ds.borderRadius = 6; ds.maxBarThickness = 38; }
        if (ds.yAxisID === 'y1') hasY1 = true;
      });
      var scales = isDough ? {} : {
        x: {grid: {display: false}, ticks: {color: muted, maxRotation: 0, autoSkip: true, maxTicksLimit: 8}},
        y: {beginAtZero: true, grid: {color: grid}, ticks: {color: muted, precision: 0}}
      };
      if (hasY1) scales.y1 = {beginAtZero: true, position: 'right', grid: {display: false}, ticks: {color: muted, precision: 0}};
      charts.push(new Chart(cv.getContext('2d'), {type: type, data: data, options: {
        responsive: true, maintainAspectRatio: false, interaction: {mode: 'index', intersect: false},
        plugins: {legend: {display: isDough || data.datasets.length > 1, position: 'bottom', labels: {color: muted, usePointStyle: true}}}, scales: scales}}));
    });
  }
  if (document.readyState === 'complete') buildCharts(); else window.addEventListener('load', buildCharts);

  /* ---------------- Post-task live calculator ---------------- */
  $$('form[data-post-task]').forEach(function (form) {
    var comm = parseFloat(form.dataset.commission) || 0, balance = parseFloat(form.dataset.balance) || 0;
    var r = $('[name=reward]', form), w = $('[name=workers]', form), warn = $('#calc-warn');
    function calc() {
      var reward = parseInt(r.value, 10) || 0, workers = parseInt(w.value, 10) || 0;
      var total = reward * workers, fee = Math.round(total * comm / 100), grand = total + fee;
      $('#calc-total').textContent = fmt(total); $('#calc-fee').textContent = fmt(fee); $('#calc-grand').textContent = fmt(grand);
      if (warn) warn.hidden = !(grand > balance && grand > 0);
    }
    r.addEventListener('input', calc); w.addEventListener('input', calc); calc();
    $$('[data-counter]', form).forEach(function (inp) {
      var out = inp.parentNode.querySelector('.counter'), max = inp.dataset.counter;
      var upd = function () { if (out) out.textContent = inp.value.length + '/' + max; }; inp.addEventListener('input', upd); upd(); });
  });

  /* ---------------- Withdraw modal ---------------- */
  $$('form[data-withdraw]').forEach(function (form) {
    var fee = parseInt(form.dataset.fee, 10) || 0, min = parseInt(form.dataset.min, 10) || 0, bal = parseInt(form.dataset.balance, 10) || 0;
    var amt = $('[name=amount]', form), net = $('#wd-net'), err = $('#wd-error');
    function check() {
      var v = parseInt(amt.value, 10) || 0; net.textContent = fmt(Math.max(0, v - fee)); var msg = '';
      if (v && v < min) msg = 'Minimum withdrawal is ' + fmt(min) + '.'; else if (v > bal) msg = 'Amount is more than your balance.';
      err.hidden = !msg; err.textContent = msg; return !msg && v >= min;
    }
    amt.addEventListener('input', check);
    form.addEventListener('submit', function (e) { if (!check()) { e.preventDefault(); toast('Enter a valid withdrawal amount.', 'error'); } });
  });
  if (/[?&]withdraw=1/.test(location.search) && $('#withdraw-modal')) openModal($('#withdraw-modal'));

  /* ---------------- Paystack deposit (returns authorization_url) ---------------- */
  $$('form[data-paystack-form]').forEach(function (form) {
    form.addEventListener('submit', function (e) {
      e.preventDefault();
      var btn = $('button[type=submit]', form), amount = parseInt($('[name=amount]', form).value, 10);
      if (!amount) { toast('Enter a deposit amount.', 'error'); return; }
      var label = btn.textContent; btn.disabled = true; btn.textContent = 'Connecting to Paystack…';
      fetch(form.getAttribute('action'), {method: 'POST', credentials: 'same-origin',
        headers: {'Content-Type': 'application/json', 'Accept': 'application/json', 'X-CSRFToken': csrfToken()}, body: JSON.stringify({amount: amount})})
        .then(function (r) { return r.json(); })
        .then(function (d) { if (d.success && d.authorization_url) { window.location.href = d.authorization_url; } else { throw new Error(d.message || 'Payment could not start.'); } })
        .catch(function (err) { toast(err.message || 'Network error. Please try again.', 'error'); btn.disabled = false; btn.textContent = label; });
    });
  });

  /* ---------------- Admin: bulk proof actions ---------------- */
  var bulk = $('#bulk-form');
  if (bulk) {
    var checks = function () { return $$('.row-check'); };
    var update = function () { var n = checks().filter(function (c) { return c.checked; }).length; var el = $('[data-selected-count]'); if (el) el.textContent = n; };
    var all = $('[data-select-all]'); if (all) all.addEventListener('change', function () { checks().forEach(function (c) { c.checked = all.checked; }); update(); });
    document.addEventListener('change', function (e) { if (e.target.classList && e.target.classList.contains('row-check')) update(); });
    var submitBulk = function (action, reason) {
      $$('input[name=ids]', bulk).forEach(function (i) { i.remove(); });
      checks().filter(function (c) { return c.checked; }).forEach(function (c) { var h = document.createElement('input'); h.type = 'hidden'; h.name = 'ids'; h.value = c.value; bulk.appendChild(h); });
      $('[name=action]', bulk).value = action; $('[name=reason]', bulk).value = reason || ''; bulk.submit();
    };
    $$('[data-bulk-action]').forEach(function (b) { b.addEventListener('click', function () {
      var n = checks().filter(function (c) { return c.checked; }).length; if (!n) { toast('Select at least one proof first.', 'error'); return; }
      if (b.dataset.bulkAction === 'approve') confirmDialog('Approve ' + n + ' proof(s) and pay the workers?').then(function (ok) { if (ok) submitBulk('approve'); });
      else openModal($('#bulk-reject-modal')); }); });
    var bc = $('[data-bulk-confirm]'); if (bc) bc.addEventListener('click', function () {
      var reason = $('#bulk-reason').value.trim(); if (reason.length < 3) { toast('Please give a reason for rejecting.', 'error'); return; } submitBulk('reject', reason); });
  }

  /* ---------------- Admin: user quick view ---------------- */
  document.addEventListener('click', function (e) {
    var b = e.target.closest('[data-user-view]'); if (!b) return;
    var modal = $('#user-view'), body = $('#user-view-body'); body.innerHTML = '<p class="muted">Loading…</p>'; openModal(modal);
    fetch(b.dataset.url, {credentials: 'same-origin', headers: {'Accept': 'application/json'}}).then(function (r) { return r.json(); }).then(function (u) {
      var rows = [['Name', u.name], ['Username', '@' + u.username], ['Email', u.email], ['Phone', u.phone || '—'], ['Role', u.role], ['Earner balance', '₦' + u.balance], ['Advertiser balance', '₦' + u.advertiser_balance],
        ['Total earned', '₦' + u.total_earned], ['Referral code', u.referral_code], ['Bank', u.bank], ['Theme', u.theme], ['Proofs (approved)', u.proofs + ' (' + u.approved + ')'], ['Tasks posted', u.tasks],
        ['Withdrawals', u.withdrawals], ['Joined', u.created], ['Last login', u.last_login], ['Status', u.banned ? 'Banned: ' + (u.ban_reason || '') : 'Active']];
      body.innerHTML = ''; rows.forEach(function (r) { var d = document.createElement('div'), dt = document.createElement('dt'), dd = document.createElement('dd'); dt.textContent = r[0]; dd.textContent = r[1]; d.appendChild(dt); d.appendChild(dd); body.appendChild(d); });
    }).catch(function () { body.innerHTML = '<p class="neg">Could not load user details.</p>'; });
  });
})();
