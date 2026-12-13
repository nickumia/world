// "One Year Later" calendar and day panel (plain list if the CSS is missing). Data: /one-year-later.json
// (web/pages/one-year-later.json.ts). Talks to the route map iframe #oyl-map.
(function () {
  var app = document.getElementById('oyl-app');
  if (!app) return;
  var MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
  var WD = { Sun: 'Sunday', Mon: 'Monday', Tue: 'Tuesday', Wed: 'Wednesday', Thu: 'Thursday', Fri: 'Friday', Sat: 'Saturday' };

  function esc(s) {
    return String(s).replace(/[&<>"]/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]; });
  }
  function parts(iso) { var p = iso.split('-').map(Number); return { y: p[0], m: p[1] - 1, d: p[2] }; }
  function longDate(x) { var p = parts(x.date); return WD[x.wd] + ', ' + MONTHS[p.m] + ' ' + p.d + ', ' + p.y; }
  function shortDate(x) { var p = parts(x.date); return MONTHS[p.m].slice(0, 3) + ' ' + p.d + ', ' + p.y; }
  function name(x) { return x.day ? 'Day ' + x.day : 'Side Quest ' + x.sq + (x.sqPart ? ' (day ' + x.sqPart.replace('/', ' of ') + ')' : ''); }

  fetch('/one-year-later.json', { cache: 'no-cache' })
    .then(function (r) { return r.json(); })
    .then(render)
    .catch(function () { app.innerHTML = '<p>Couldn’t load the trip calendar. Try refreshing, or find each day’s reflection on the <a href="/">home page</a>.</p>'; });

  function render(data) {
    var days = data.days, posted = {}, byDate = {};
    data.posted.forEach(function (n) { posted[n] = true; });
    days.forEach(function (x, i) { x.i = i; byDate[x.date] = x; });
    function vids(x) { return x.sq ? (data.sideQuests[x.sq] || { videos: [] }).videos : x.videos; }
    function kind(x) {
      if (x.sq) return 'sq';
      if (posted[x.day]) return 'posted';
      return x.videos.length ? 'videos' : 'quiet';
    }

    // Plain table of every day: what the page shows if public/one-year-later.css
    // didn't load (an unstyled graph would just be a pile of blank buttons).
    function listHtml() {
      return '<table class="oyl-table"><thead><tr><th>Day</th><th>Date</th><th>Where</th><th>Videos</th></tr></thead><tbody>' +
        days.filter(function (x) { return x.day || x.sqPart === null || /^1\//.test(x.sqPart || ''); }).map(function (x) {
          var label = x.day ? (posted[x.day] ? '<a href="/spiritualtech/' + x.day + '">Day ' + x.day + '</a>' : 'Day ' + x.day) : 'Side Quest ' + x.sq;
          var when = shortDate(x);
          if (x.sq && x.sqPart) {
            var end = days[x.i + Number(x.sqPart.split('/')[1]) - 1];
            when += ' – ' + shortDate(end);
          }
          return '<tr' + (x.sq ? ' class="side-quest"' : '') + '><td>' + label + '</td><td>' + when + '</td><td>' + esc(x.places.split(' | ')[0] || x.state) +
            '</td><td>' + vids(x).map(function (v) { return '<a href="https://youtu.be/' + v[0] + '" target="_blank" rel="noopener">' + esc(v[1]) + '</a>'; }).join('') + '</td></tr>';
        }).join('') + '</tbody></table>';
    }

    if (!getComputedStyle(app).getPropertyValue('--oyl-posted').trim()) {
      app.innerHTML = listHtml();
      return;
    }

    var now = new Date();
    var md = String(now.getMonth() + 1).padStart(2, '0') + '-' + String(now.getDate()).padStart(2, '0');
    var today = days.filter(function (x) { return x.date.slice(5) === md; })[0];
    var initial = byDate[location.hash.slice(1)] || today || days[0];

    // ---- summary + legend
    var tripDays = days.filter(function (x) { return x.day; }).length;
    var nPosted = data.posted.filter(function (n) { return n >= 1 && n <= tripDays; }).length;
    var html = '<div class="oyl-summary">' +
      (today ? '<p class="oyl-today-line">On this date: <a href="#" data-date="' + today.date + '">' + esc(name(today)) + '</a> · ' + esc(longDate(today)) + '</p>' : '') +
      '<p class="oyl-progress"><b>' + nPosted + '</b> of ' + tripDays + ' days reflected on</p>' +
      '<div class="oyl-bar"><span style="width:' + (100 * nPosted / tripDays).toFixed(1) + '%"></span></div>' +
      '</div>';
    var legend = '<ul class="oyl-legend">' +
      '<li><i class="k-posted"></i>Reflection posted</li><li><i class="k-videos"></i>Videos</li>' +
      '<li><i class="k-quiet"></i>No videos</li><li><i class="k-sq"></i>Side quest (not a trip day)</li>' +
      '<li><i class="k-today"></i>Today, a year (or two) later</li><li><i class="k-sel"></i>Selected</li></ul>';
    function first0() { return parts(days[0].date); }

    // ---- contribution-style graph: one column per week, Sun..Sat down
    var start = new Date(first0().y, first0().m, first0().d - new Date(first0().y, first0().m, first0().d).getDay());
    var lastP = parts(days[days.length - 1].date);
    var end = new Date(lastP.y, lastP.m, lastP.d + (6 - new Date(lastP.y, lastP.m, lastP.d).getDay()));
    var cells = '', labels = '', week = 0, seenMonth = -1;
    for (var t = new Date(start); t <= end; t.setDate(t.getDate() + 1)) {
      var iso = t.getFullYear() + '-' + String(t.getMonth() + 1).padStart(2, '0') + '-' + String(t.getDate()).padStart(2, '0');
      if (t.getDay() === 0 && t > start) week++;
      var x = byDate[iso];
      if (x && (x.date.slice(8) <= '07' || x.i === 0) && t.getMonth() !== seenMonth) {
        // label the week that holds the 1st (or the trip's first day) of each month
        seenMonth = t.getMonth();
        labels += '<span style="grid-column:' + (week + 1) + '">' + MONTHS[seenMonth].slice(0, 3) + (seenMonth === 0 || !labels ? ' ’' + String(t.getFullYear()).slice(2) : '') + '</span>';
      }
      cells += x
        ? '<button type="button" class="c-' + kind(x) + (x === today ? ' is-today' : '') + '" data-date="' + iso + '" aria-label="' + esc(name(x) + ', ' + shortDate(x)) + '" title="' + esc(name(x) + ' · ' + shortDate(x) + (x.places ? ' · ' + x.places.split(' | ')[0] : '')) + '"></button>'
        : '<span></span>';
    }
    var weeks = week + 1;
    html += '<div class="oyl-graph-wrap" id="oyl-graph-wrap"><div class="oyl-graph" style="--weeks:' + weeks + '">' +
      '<div class="oyl-mlabels">' + labels + '</div>' +
      '<div class="oyl-dlabels"><span></span><span>Mon</span><span></span><span>Wed</span><span></span><span>Fri</span><span></span></div>' +
      '<div class="oyl-cells" id="oyl-cells" tabindex="0" aria-label="Trip days; arrow keys move between days">' + cells + '</div>' +
      '</div></div>';
    html += legend;

    // ---- day panel + map
    html += '<div class="oyl-split"><article class="oyl-panel" id="oyl-panel" aria-live="polite"></article>' +
      '<div class="oyl-map"><iframe id="oyl-map" src="/map/road-trip?date=' + initial.date + '" title="Road trip route map" loading="lazy"></iframe></div></div>';
    app.innerHTML = html;

    var panel = document.getElementById('oyl-panel');
    var graph = document.getElementById('oyl-cells');
    var wrap = document.getElementById('oyl-graph-wrap');
    var frame = document.getElementById('oyl-map');
    var current = null;
    var previews = {};
    // On phones the panel sits above the map. While the map's slider is
    // driving, every day it passes re-renders the panel (and its preview
    // loads in later), which would push the slider out from under the
    // finger; so the page scrolls by however much the map moved.
    var stacked = matchMedia('(max-width: 800px)');
    var pinMap = false;
    function keepMap(fn) {
      if (!pinMap || !stacked.matches) return fn();
      var top = frame.getBoundingClientRect().top;
      fn();
      var moved = frame.getBoundingClientRect().top - top;
      if (moved) scrollBy(0, moved);
    }

    // Opening of a posted reflection: its first paragraphs as text (no
    // video embeds; the panel already shows those), cut at ~450 chars.
    function loadPreview(x) {
      var box = document.getElementById('oyl-preview');
      if (!box) return;
      function show(html) { if (current === x) keepMap(function () { box.innerHTML = html; }); }
      if (previews[x.day]) return show(previews[x.day]);
      fetch('/spiritualtech/' + x.day)
        .then(function (r) { if (!r.ok) throw new Error(r.status); return r.text(); })
        .then(function (page) {
          var doc = new DOMParser().parseFromString(page, 'text/html');
          var body = doc.querySelector('.post-content');
          var out = [], used = 0;
          if (body) {
            body.querySelectorAll('p, li').forEach(function (el) {
              if (used >= 450 || el.closest('.trailer-box')) return;
              var text = el.textContent.replace(/\s+/g, ' ').trim();
              if (!text) return;
              if (used + text.length > 450) text = text.slice(0, Math.max(80, 450 - used)).replace(/\s+\S*$/, '') + '\u2026';
              used += text.length;
              out.push((el.tagName === 'LI' ? '\u2022 ' : '') + esc(text));
            });
          }
          previews[x.day] = out.length ? '<p>' + out.join('</p><p>') + '</p>' : '<p class="oyl-soon">This one is mostly videos.</p>';
          show(previews[x.day]);
        })
        .catch(function () { show('<p class="oyl-soon">Couldn\u2019t load a preview.</p>'); });
    }

    function select(x, fromMap) {
      current = x;
      var was = graph.querySelector('.is-sel');
      if (was) was.classList.remove('is-sel');
      var cell = graph.querySelector('[data-date="' + x.date + '"]');
      if (cell) {
        cell.classList.add('is-sel');
        // keep the selected week in view when the graph scrolls sideways (phones)
        var l = cell.offsetLeft, w = wrap.clientWidth;
        if (l < wrap.scrollLeft + 40 || l > wrap.scrollLeft + w - 40) wrap.scrollLeft = l - w / 2;
      }
      var v = vids(x);
      var places = x.places ? x.places.split(' | ') : [];
      if (x.where && places.join(' ').indexOf(x.where.split(',')[0]) < 0) places.push(x.where);
      panel.innerHTML =
        '<header><p class="oyl-kicker">' + esc(x.state || '') + '</p><h3>' + esc(name(x)) + '</h3><p class="oyl-date">' + esc(longDate(x)) + '</p></header>' +
        '<ul class="oyl-places">' + (places.length ? places.map(function (p) { return '<li>' + esc(p) + '</li>'; }).join('') : '<li class="none">No location noted</li>') + '</ul>' +
        (x.day && posted[x.day] ? '<div class="oyl-preview" id="oyl-preview"><p class="oyl-soon">Loading the reflection\u2026</p></div>' +
          '<a class="oyl-read" href="/spiritualtech/' + x.day + '">Keep reading &amp; comment \u2192</a>'
          : x.day ? '<p class="oyl-soon">Reflection not posted yet.</p>' : '<p class="oyl-soon">Side-quest days didn’t count as trip days.</p>') +
        (v.length ? '<div class="oyl-thumbs">' + v.map(function (t) {
          return '<a href="https://youtu.be/' + t[0] + '" target="_blank" rel="noopener"><img loading="lazy" alt="" src="https://i.ytimg.com/vi/' + t[0] + '/mqdefault.jpg"><span>' + esc(t[1]) + '</span></a>';
        }).join('') + '</div>' : (x.day ? '<p class="oyl-soon">No videos published for this day.</p>' : '')) +
        '<nav class="oyl-nav"><button type="button" data-step="-1">‹ Previous</button><button type="button" data-step="1">Next ›</button></nav>';
      if (x.day && posted[x.day]) loadPreview(x);
      panel.classList.remove('oyl-flash');
      void panel.offsetWidth;
      panel.classList.add('oyl-flash');
      if (!fromMap && frame && frame.contentWindow) frame.contentWindow.postMessage({ type: 'oyl-date', date: x.date }, location.origin);
      try { history.replaceState(null, '', '#' + x.date); } catch (e) { /* ignore */ }
    }

    function step(n) {
      if (current) select(days[Math.min(Math.max(current.i + n, 0), days.length - 1)]);
    }
    app.addEventListener('click', function (e) {
      var t = e.target.closest('[data-date],[data-step]');
      if (!t) return;
      e.preventDefault();
      pinMap = false;
      if (t.dataset.date) select(byDate[t.dataset.date]);
      else step(Number(t.dataset.step));
    });
    graph.addEventListener('keydown', function (e) {
      var n = { ArrowLeft: -7, ArrowRight: 7, ArrowUp: -1, ArrowDown: 1 }[e.key];
      if (!n) return;
      e.preventDefault();
      pinMap = false;
      step(n);
    });
    addEventListener('message', function (e) {
      if (e.origin === location.origin && e.data && e.data.type === 'oyl-select' && byDate[e.data.date]) {
        pinMap = true;
        keepMap(function () { select(byDate[e.data.date], true); });
      }
    });

    select(initial, true);
  }
})();
