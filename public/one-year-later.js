// "One Year Later" calendar, day panel and list. Data: /one-year-later.json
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
    .catch(function () { app.innerHTML = '<p>Couldn’t load the trip calendar. Try refreshing.</p>'; });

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

    var now = new Date();
    var md = String(now.getMonth() + 1).padStart(2, '0') + '-' + String(now.getDate()).padStart(2, '0');
    var today = days.filter(function (x) { return x.date.slice(5) === md; })[0];
    var initial = byDate[location.hash.slice(1)] || today || days[0];
    var startDay = initial.day || (days.slice(0, initial.i).reverse().filter(function (x) { return x.day; })[0] || days[0]).day;

    // ---- summary + legend
    var tripDays = days.filter(function (x) { return x.day; }).length;
    var nPosted = data.posted.filter(function (n) { return n >= 1 && n <= tripDays; }).length;
    var html = '<div class="oyl-summary">' +
      (today ? '<p class="oyl-today-line">On this date: <a href="#" data-date="' + today.date + '">' + esc(name(today)) + '</a> · ' + esc(longDate(today)) + '</p>' : '') +
      '<p class="oyl-progress"><b>' + nPosted + '</b> of ' + tripDays + ' days reflected on</p>' +
      '<div class="oyl-bar"><span style="width:' + (100 * nPosted / tripDays).toFixed(1) + '%"></span></div>' +
      '<ul class="oyl-legend">' +
      '<li><i class="k-posted"></i>Reflection posted</li><li><i class="k-videos"></i>Videos</li>' +
      '<li><i class="k-quiet"></i>No videos</li><li><i class="k-sq"></i>Side quest (not a trip day)</li>' +
      '<li><i class="k-today"></i>Today, a year (or two) on</li></ul></div>';

    // ---- condensed strip (always) + full year (on demand)
    html += '<div class="oyl-stripbar"><button type="button" class="oyl-wkjump" data-step="-7" aria-label="Back a week">«</button>' +
      '<div class="oyl-strip" id="oyl-strip"></div>' +
      '<button type="button" class="oyl-wkjump" data-step="7" aria-label="Forward a week">»</button></div>' +
      '<button type="button" class="oyl-toggle" id="oyl-toggle" aria-expanded="false">Show the whole year ▾</button>';
    // ---- months
    html += '<div class="oyl-months" id="oyl-months" hidden>';
    var first = parts(days[0].date), last = parts(days[days.length - 1].date);
    for (var y = first.y, m = first.m; y < last.y || (y === last.y && m <= last.m); m === 11 ? (m = 0, y++) : m++) {
      html += '<section class="oyl-month"><h4>' + MONTHS[m] + ' <span>' + y + '</span></h4><div class="oyl-wk">' +
        'SMTWTFS'.split('').map(function (c) { return '<b>' + c + '</b>'; }).join('') + '</div><div class="oyl-cells">';
      var lead = new Date(y, m, 1).getDay(), n = new Date(y, m + 1, 0).getDate();
      for (var k = 0; k < lead; k++) html += '<span></span>';
      for (var d = 1; d <= n; d++) {
        var iso = y + '-' + String(m + 1).padStart(2, '0') + '-' + String(d).padStart(2, '0');
        var x = byDate[iso];
        if (!x) { html += '<span class="off">' + d + '</span>'; continue; }
        var tag = x.day ? x.day : x.sq;
        html += '<button type="button" class="c-' + kind(x) + (x === today ? ' is-today' : '') + '" data-date="' + iso + '" ' +
          'title="' + esc(name(x) + ' · ' + shortDate(x)) + '"><em>' + d + '</em><small>' + tag + '</small></button>';
      }
      html += '</div></section>';
    }
    html += '</div>';

    // ---- day panel + map
    html += '<div class="oyl-split"><article class="oyl-panel" id="oyl-panel" aria-live="polite"></article>' +
      '<div class="oyl-map"><iframe id="oyl-map" src="/map/road-trip?day=' + startDay + '" title="Road trip route map" loading="lazy"></iframe></div></div>';
    app.innerHTML = html;

    // ---- list (all days)
    var list = document.getElementById('oyl-table');
    if (list) {
      list.innerHTML = '<table class="oyl-table"><thead><tr><th>Day</th><th>Date</th><th>Where</th><th>Videos</th></tr></thead><tbody>' +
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

    var panel = document.getElementById('oyl-panel');
    var strip = document.getElementById('oyl-strip');
    var months = document.getElementById('oyl-months');
    var toggle = document.getElementById('oyl-toggle');
    function expand(open) {
      months.hidden = !open;
      toggle.setAttribute('aria-expanded', String(open));
      toggle.textContent = open ? 'Hide the whole year ▴' : 'Show the whole year ▾';
    }
    function drawStrip(x) {
      var lo = Math.max(0, Math.min(x.i - 7, days.length - 15)), out = '', lastM = -1;
      for (var j = lo; j < Math.min(days.length, lo + 15); j++) {
        var y = days[j], p = parts(y.date);
        out += '<button type="button" class="c-' + kind(y) + (y === today ? ' is-today' : '') + (y === x ? ' is-sel' : '') + '" data-date="' + y.date + '" title="' + esc(name(y) + ' · ' + shortDate(y)) + '">' +
          '<i>' + (p.m !== lastM ? MONTHS[p.m].slice(0, 3) + ' ' : '') + p.d + '</i><small>' + (y.day || y.sq) + '</small><b>' + y.wd.slice(0, 2) + '</b></button>';
        lastM = p.m;
      }
      strip.innerHTML = out;
    }
    var frame = document.getElementById('oyl-map');
    var current = null;
    var previews = {};

    // Opening of a posted reflection: its first paragraphs as text (no
    // video embeds; the panel already shows those), cut at ~450 chars.
    function loadPreview(x) {
      var box = document.getElementById('oyl-preview');
      if (!box) return;
      function show(html) { if (current === x) box.innerHTML = html; }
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
      drawStrip(x);
      app.querySelectorAll('.oyl-cells .is-sel').forEach(function (b) { b.classList.remove('is-sel'); });
      var cell = app.querySelector('.oyl-cells [data-date="' + x.date + '"]');
      if (cell) cell.classList.add('is-sel');
      var v = vids(x);
      var places = x.places ? x.places.split(' | ') : [];
      panel.innerHTML =
        '<header><p class="oyl-kicker">' + esc(x.state || '') + '</p><h3>' + esc(name(x)) + '</h3><p class="oyl-date">' + esc(longDate(x)) + '</p></header>' +
        (places.length ? '<ul class="oyl-places">' + places.map(function (p) { return '<li>' + esc(p) + '</li>'; }).join('') + '</ul>' : '') +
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
      if (!fromMap && x.day && frame && frame.contentWindow) frame.contentWindow.postMessage({ type: 'oyl-day', day: x.day }, location.origin);
      try { history.replaceState(null, '', '#' + x.date); } catch (e) { /* ignore */ }
    }

    app.addEventListener('click', function (e) {
      if (e.target.closest('#oyl-toggle')) { expand(months.hidden); return; }
      var t = e.target.closest('[data-date],[data-step]');
      if (!t) return;
      e.preventDefault();
      var fromYear = !!t.closest('#oyl-months') || !!t.closest('.oyl-today-line');
      if (t.dataset.date) select(byDate[t.dataset.date]);
      else if (current) select(days[Math.min(Math.max(current.i + Number(t.dataset.step), 0), days.length - 1)]);
      if (fromYear) {
        expand(false);
        strip.parentNode.scrollIntoView({ behavior: 'smooth', block: 'start' });
      }
    });
    addEventListener('message', function (e) {
      if (e.origin === location.origin && e.data && e.data.type === 'oyl-select' && byDate[e.data.date]) select(byDate[e.data.date], true);
    });

    select(initial, true);
  }
})();
