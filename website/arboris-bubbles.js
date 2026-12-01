/* Arboris chat bubble profiles: builds the 3D body of every chat bubble
   and switches between profiles.

   Profiles: 'crystal', 'crystal-classic', 'pebble', 'lantern'.
   The choice is stored per browser and set as <html data-bubble="...">.

   Each .bubble inside the chat gets one <span class="ab-prism"> as its
   first child: 16 <i> slices plus 4 <b> corner edges. A MutationObserver
   puts it back whenever the app rewrites a bubble (textContent or
   innerHTML while streaming), so no change to the chat code is needed.

   API:  ArborisBubbles.set('pebble')   ArborisBubbles.get()   ArborisBubbles.list */
(function () {
  'use strict';
  var PROFILES = ['crystal', 'crystal-classic', 'pebble', 'lantern'];
  var DEFAULT = 'crystal-classic';
  var KEY = 'arboris-bubble-profile';
  var SLICES = 16;
  var CHAT_SELECTOR = '#chat';            /* the element that holds .turn / .mr rows */
  var root = document.documentElement;
  var ready = false;

  function build(bubble) {
    var first = bubble.firstElementChild;
    if (first && first.classList.contains('ab-prism')) return;
    var old = bubble.querySelector(':scope > .ab-prism');
    if (old) old.remove();
    var p = document.createElement('span');
    p.className = 'ab-prism';
    p.setAttribute('aria-hidden', 'true');
    for (var k = 1; k <= SLICES; k++) {
      var i = document.createElement('i');
      i.style.setProperty('--i', k);
      p.appendChild(i);
    }
    ['ab-e-tl', 'ab-e-tr', 'ab-e-bl', 'ab-e-br'].forEach(function (c) {
      var b = document.createElement('b');
      b.className = c;
      p.appendChild(b);
    });
    bubble.insertBefore(p, bubble.firstChild);
  }

  function isBubble(el) {
    return el && el.nodeType === 1 && el.classList.contains('bubble') && el.parentElement &&
      el.parentElement.classList.contains('mr');
  }

  function scan(node, animate) {
    if (!node || node.nodeType !== 1) return;
    if (isBubble(node)) {
      var isNew = !node.querySelector(':scope > .ab-prism');
      build(node);
      if (animate && isNew && !node.dataset.abSeen) {
        node.dataset.abSeen = '1';
        node.classList.add('ab-enter');
        node.addEventListener('animationend', function () { node.classList.remove('ab-enter'); }, { once: true });
      }
      node.dataset.abSeen = '1';
    }
    var list = node.querySelectorAll('.mr > .bubble');
    for (var n = 0; n < list.length; n++) scan(list[n], animate);
  }

  function watch(chat) {
    scan(chat, false);
    new MutationObserver(function (records) {
      for (var r = 0; r < records.length; r++) {
        var rec = records[r];
        /* A bubble's own content was replaced: rebuild its body. */
        if (isBubble(rec.target)) build(rec.target);
        for (var a = 0; a < rec.addedNodes.length; a++) scan(rec.addedNodes[a], ready);
      }
    }).observe(chat, { childList: true, subtree: true });
    ready = true;
  }

  function set(name) {
    if (PROFILES.indexOf(name) < 0) name = DEFAULT;
    root.setAttribute('data-bubble', name);
    try { localStorage.setItem(KEY, name); } catch (e) {}
    return name;
  }
  function get() { return root.getAttribute('data-bubble'); }

  var saved = null;
  try { saved = localStorage.getItem(KEY); } catch (e) {}
  set(saved || DEFAULT);

  function start() {
    var chat = document.querySelector(CHAT_SELECTOR) || document.body;
    watch(chat);
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();

  window.ArborisBubbles = { set: set, get: get, list: PROFILES.slice() };
})();
