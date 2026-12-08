/* TaskHive AdSense controller.
   - Slots are hidden by CSS and by inline !important styles (templates/components/adsense_slot.html).
   - Nothing is shown unless a valid client id (ca-pub-...) is present: zero space, zero layout shift.
   - If Google leaves a slot unfilled, the slot is hidden again so no blank gap remains. */
(function () {
  'use strict';
  var meta = document.querySelector('meta[name="ads-client"]');
  var clientId = meta ? (meta.getAttribute('content') || '').trim() : '';
  var wrappers = document.querySelectorAll('.adsense-slot-wrapper');
  if (!wrappers.length) return;

  function hide(w) {
    w.classList.remove('ads-loaded');
    var s = {display: 'none', height: '0', 'min-height': '0', overflow: 'hidden', margin: '0', padding: '0', border: '0', 'line-height': '0'};
    Object.keys(s).forEach(function (k) { w.style.setProperty(k, s[k], 'important'); });
  }
  function show(w) {
    ['display', 'height', 'min-height', 'overflow', 'margin', 'padding', 'border', 'line-height'].forEach(function (k) { w.style.removeProperty(k); });
    w.classList.add('ads-loaded');
  }

  var valid = clientId.length >= 10 && /^ca-pub-\d+$/.test(clientId) && clientId.indexOf('xxxx') === -1;
  if (!valid) { wrappers.forEach(hide); return; }          // keep everything collapsed

  wrappers.forEach(function (w) {
    var ins = w.querySelector('ins.adsbygoogle');
    var slotId = ins ? (ins.getAttribute('data-ad-slot') || '') : '';
    if (!ins || !/^\d{6,20}$/.test(slotId)) { hide(w); return; }   // slot without an id never shows
    show(w);
    try { (window.adsbygoogle = window.adsbygoogle || []).push({}); } catch (e) { hide(w); return; }

    var observer = new MutationObserver(function () {
      var status = ins.getAttribute('data-ad-status');
      if (status === 'unfilled') { hide(w); observer.disconnect(); }
      else if (status === 'filled') { observer.disconnect(); }
    });
    observer.observe(ins, {attributes: true, attributeFilter: ['data-ad-status']});

    setTimeout(function () {                                  // still empty after 4s => collapse again
      var filled = ins.getAttribute('data-ad-status') === 'filled' || ins.childNodes.length > 0 && ins.offsetHeight > 10;
      if (!filled) { hide(w); observer.disconnect(); }
    }, 4000);
  });
})();
