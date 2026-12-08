/*
  make-task pages: the light/dark choice. `mt init` writes this file next to theme.css; each page loads it in
  <head>, before paint. The choice (auto, light or dark) lives in localStorage["mt-theme"]; auto follows the
  system. Applying it sets data-theme on <html> (removed for auto), which theme.css reads, relabels every
  [data-theme-cycle] element and sets each <meta name="theme-color"> to the background in use. The storage
  event applies a choice made in another open page. Every storage access is in try/catch: storage may throw
  under file:// or in private mode, and the page then stays on auto.
  window.mtTheme: get() → the choice; cycle() → the next choice (auto → light → dark → auto), stored and
  applied; button() → the toggle's HTML, which a page draws only outside agterm and whose click calls cycle().
  A page opened as a home-screen web app gets data-standalone on <html> (navigator.standalone on iOS and iPadOS,
  where `display-mode: standalone` does not match; the media query elsewhere): theme.css then starts the page
  below iPadOS's window controls.
*/
(function () {
  'use strict';
  var KEY = 'mt-theme';
  var ORDER = ['auto', 'light', 'dark'];
  var BG = { light: '#ffffff', dark: '#16181d' };
  var choice = 'auto';

  function valid(v) { return ORDER.indexOf(v) >= 0 ? v : 'auto'; }
  function read() {
    try { return valid(window.localStorage.getItem(KEY)); } catch (e) { return 'auto'; }
  }
  function store(v) {
    try { window.localStorage.setItem(KEY, v); } catch (e) { /* not kept; applied for this page only */ }
  }
  function label() { return 'Theme: ' + choice; }
  function hint() { return 'Colour theme: ' + choice + ' (click for ' + ORDER[(ORDER.indexOf(choice) + 1) % ORDER.length] + ')'; }

  function apply() {
    var root = document.documentElement;
    if (choice === 'auto') root.removeAttribute('data-theme');
    else root.setAttribute('data-theme', choice);
    var buttons = document.querySelectorAll('[data-theme-cycle]');
    for (var i = 0; i < buttons.length; i++) {
      buttons[i].textContent = label();
      buttons[i].title = hint();
    }
    // the light and dark metas each carry a media query: auto keeps each on its own background, a stored
    // choice sets both to the chosen one, so the browser's bar matches whatever the system prefers
    var metas = document.querySelectorAll('meta[name="theme-color"]');
    for (var j = 0; j < metas.length; j++) {
      var media = metas[j].getAttribute('media') || '';
      var own = media.indexOf('dark') >= 0 ? 'dark' : 'light';
      metas[j].setAttribute('content', BG[choice === 'auto' ? own : choice]);
    }
  }

  function standalone() {
    try {
      if (window.navigator && window.navigator.standalone === true) return true;
      return !!(window.matchMedia && window.matchMedia('(display-mode: standalone)').matches);
    } catch (e) { return false; }
  }

  function set(v) {
    choice = valid(v);
    apply();
  }

  window.mtTheme = {
    get: function () { return choice; },
    cycle: function () {
      var next = ORDER[(ORDER.indexOf(choice) + 1) % ORDER.length];
      store(next);
      set(next);
      return choice;
    },
    button: function () {
      return '<button type="button" class="theme" data-theme-cycle="1" title="' + hint() + '">' + label() + '</button>';
    },
  };

  window.addEventListener('storage', function (e) {
    if (e.key === KEY || e.key === null) set(read());
  });

  if (standalone()) document.documentElement.setAttribute('data-standalone', '1');
  set(read());
})();
