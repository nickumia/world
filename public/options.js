// Stock options post (content/posts/stock-options.html): profit/loss at
// expiration for the four basic positions, drawn as an inline SVG.
(function () {
  var NS = 'http://www.w3.org/2000/svg';
  // Drawn at the container's real width (not scaled) so text stays 12px on phones.
  var W, H, PW, PH, M = { l: 56, r: 16, t: 24, b: 36 };

  var POS = {
    'long-call':  { name: 'Long call',  outlook: 'Bullish',           call: true,  long: true },
    'long-put':   { name: 'Long put',   outlook: 'Bearish',           call: false, long: true },
    'short-call': { name: 'Short call', outlook: 'Neutral ~ bearish', call: true,  long: false },
    'short-put':  { name: 'Short put',  outlook: 'Neutral ~ bullish', call: false, long: false },
  };

  var $ = function (id) { return document.getElementById(id); };
  var chart = $('op-chart'), readout = $('op-readout'), title = $('op-chart-title');
  var strikeIn = $('op-strike'), premIn = $('op-premium'), errorEl = $('op-error');

  function money(n, signed) {
    var s = '$' + Math.abs(n).toLocaleString('en-US', { minimumFractionDigits: n % 1 ? 2 : 0, maximumFractionDigits: 2 });
    if (n < 0) return '−' + s;
    return signed && n > 0 ? '+' + s : s;
  }

  function svgEl(tag, attrs, parent) {
    var e = document.createElementNS(NS, tag);
    for (var k in attrs) e.setAttribute(k, attrs[k]);
    if (parent) parent.appendChild(e);
    return e;
  }

  function text(parent, x, y, str, anchor) {
    var t = svgEl('text', { x: x, y: y, 'text-anchor': anchor || 'start' }, parent);
    t.textContent = str;
    return t;
  }

  // Profit/loss per share at expiration with the stock at s.
  function payoff(p, K, prem, s) {
    var intrinsic = p.call ? Math.max(s - K, 0) : Math.max(K - s, 0);
    return p.long ? intrinsic - prem : prem - intrinsic;
  }

  function niceStep(range) {
    var raw = range / 5, mag = Math.pow(10, Math.floor(Math.log10(raw)));
    var f = raw / mag;
    return (f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10) * mag;
  }

  function current() {
    var checked = document.querySelector('input[name="op-pos"]:checked');
    return { key: checked ? checked.value : 'long-call', K: Number(strikeIn.value), prem: Number(premIn.value) };
  }

  function draw() {
    var c = current(), p = POS[c.key], K = c.K, prem = c.prem;
    var problem = '';
    if (!(K > 0 && K <= 10000)) problem = 'Pick a strike price between $1 and $10,000.';
    else if (!(prem >= 0 && prem < K)) problem = 'Pick a premium of at least $0 and less than the strike price.';
    errorEl.hidden = !problem;
    errorEl.textContent = problem;
    chart.replaceChildren();
    readout.replaceChildren();
    W = Math.max(280, chart.clientWidth || 640);
    H = Math.round(Math.min(320, Math.max(220, W * 0.55)));
    PW = W - M.l - M.r;
    PH = H - M.t - M.b;
    title.textContent = '';
    if (problem) return;

    var xMax = 2 * K;
    var pts = [0, K, xMax].map(function (s) { return [s, payoff(p, K, prem, s)]; });
    var ys = pts.map(function (d) { return d[1]; }).concat([0]);
    var lo = Math.min.apply(null, ys), hi = Math.max.apply(null, ys);
    var step = niceStep(hi - lo || 1);
    lo = Math.floor(lo / step) * step;
    hi = Math.ceil(hi / step) * step;
    if (lo === hi) hi = lo + step;

    var x = function (s) { return M.l + (s / xMax) * PW; };
    var y = function (v) { return M.t + (1 - (v - lo) / (hi - lo)) * PH; };
    var be = p.call ? K + prem : K - prem;

    title.textContent = p.name + ', ' + money(K) + ' strike, ' + money(prem) + ' premium: profit / loss per share';
    var svg = svgEl('svg', { viewBox: '0 0 ' + W + ' ' + H, width: W, height: H, role: 'img',
      'aria-label': title.textContent + '. Breakeven at ' + money(be) + ' stock price.' }, chart);

    // Grid + y axis labels.
    for (var v = lo; v <= hi + 1e-9; v += step) {
      svgEl('line', { x1: M.l, x2: W - M.r, y1: y(v), y2: y(v), class: v === 0 ? 'op-zero' : 'op-grid' }, svg);
      text(svg, M.l - 8, y(v) + 4, money(v, true), 'end');
    }
    // X axis labels: stock price at expiration.
    [0, 0.5, 1, 1.5, 2].forEach(function (f) {
      text(svg, x(f * K), H - M.b + 18, money(f * K), f === 0 ? 'start' : f === 2 ? 'end' : 'middle');
    });
    text(svg, M.l + PW / 2, H - 2, 'Stock price at expiration', 'middle');
    if (hi > 0) text(svg, M.l + 6, M.t + 12, 'profit ↑');
    if (lo < 0) text(svg, M.l + 6, M.t + PH - 6, 'loss ↓');

    // Strike marker.
    svgEl('line', { x1: x(K), x2: x(K), y1: M.t, y2: M.t + PH, class: 'op-strike' }, svg);
    text(svg, x(K), M.t - 8, 'strike ' + money(K), 'middle');

    // Payoff line (piecewise linear, kink at the strike).
    svgEl('polyline', { class: 'op-line', points: pts.map(function (d) { return x(d[0]) + ',' + y(d[1]); }).join(' ') }, svg);

    // Breakeven point.
    if (be > 0 && be < xMax) {
      svgEl('circle', { cx: x(be), cy: y(0), r: 5, class: 'op-be' }, svg);
      var right = x(be) < M.l + PW * 0.75;
      text(svg, x(be) + (right ? 8 : -8), y(0) - 8, 'breakeven ' + money(be), right ? 'start' : 'end');
    }

    // Hover / drag: crosshair, dot and tooltip.
    var cross = svgEl('line', { y1: M.t, y2: M.t + PH, class: 'op-cross', visibility: 'hidden' }, svg);
    var dot = svgEl('circle', { r: 5, class: 'op-dot', visibility: 'hidden' }, svg);
    var tip = document.createElement('div');
    tip.className = 'op-tip';
    tip.hidden = true;
    chart.appendChild(tip);
    var hit = svgEl('rect', { x: M.l, y: 0, width: PW, height: H, fill: 'transparent' }, svg);

    function show(ev) {
      var box = svg.getBoundingClientRect();
      var sx = (ev.clientX - box.left) * (W / box.width);
      var s = Math.round(Math.min(Math.max((sx - M.l) / PW, 0), 1) * xMax * 100) / 100;
      var pl = payoff(p, K, prem, s);
      cross.setAttribute('x1', x(s)); cross.setAttribute('x2', x(s));
      dot.setAttribute('cx', x(s)); dot.setAttribute('cy', y(pl));
      cross.setAttribute('visibility', 'visible'); dot.setAttribute('visibility', 'visible');
      tip.replaceChildren();
      [['Stock at ', money(s)], ['', money(pl, true) + ' per share'], ['', money(pl * 100, true) + ' per contract']]
        .forEach(function (row, i) {
          var line = document.createElement('div');
          line.textContent = row[0] + row[1];
          if (i === 1) line.style.fontWeight = '600';
          tip.appendChild(line);
        });
      tip.hidden = false;
      var px = x(s) * (box.width / W), tw = tip.offsetWidth;
      tip.style.left = (px + 12 + tw > box.width ? px - 12 - tw : px + 12) + 'px';
    }
    function hide() {
      cross.setAttribute('visibility', 'hidden'); dot.setAttribute('visibility', 'hidden');
      tip.hidden = true;
    }
    hit.addEventListener('pointermove', show);
    hit.addEventListener('pointerdown', show);
    hit.addEventListener('pointerleave', hide);

    // Readout: the key numbers as text (the table view of the chart).
    var maxLoss = p.long ? money(prem) : p.call ? 'Unlimited ♾️' : money(K - prem);
    var maxGain = p.long ? (p.call ? 'Unlimited ♾️' : money(K - prem)) : money(prem);
    [['Outlook', p.outlook], ['Most you can lose', maxLoss], ['Most you can make', maxGain], ['Breakeven stock price', money(be)]]
      .forEach(function (kv) {
        var d = document.createElement('div');
        var dt = document.createElement('dt'); dt.textContent = kv[0];
        var dd = document.createElement('dd'); dd.textContent = kv[1];
        d.appendChild(dt); d.appendChild(dd); readout.appendChild(d);
      });
  }

  document.querySelectorAll('input[name="op-pos"]').forEach(function (r) { r.addEventListener('change', draw); });
  [strikeIn, premIn].forEach(function (i) { i.addEventListener('input', draw); });
  var lastWidth = chart.clientWidth, timer;
  window.addEventListener('resize', function () {
    clearTimeout(timer);
    timer = setTimeout(function () {
      if (chart.clientWidth !== lastWidth) { lastWidth = chart.clientWidth; draw(); }
    }, 150);
  });
  draw();
})();
