// The phone number math trick post (content/posts/phone-number-trick.html).
// Everything runs here in the browser; nothing is sent anywhere.
(function () {
  var $ = function (id) { return document.getElementById(id); };
  var fmt = function (n) { return n.toLocaleString('en-US'); };
  var pad = function (n, w) { return String(n).padStart(w, '0'); };
  var phone = function (x, L) { return pad(x, 3) + '-' + pad(L, 4); };

  function el(tag, text, cls) {
    var e = document.createElement(tag);
    if (text != null) e.textContent = text;
    if (cls) e.className = cls;
    return e;
  }

  // Keep the number fields to digits only.
  function digitsOnly(input) {
    input.addEventListener('input', function () {
      var clean = input.value.replace(/\D/g, '');
      if (clean !== input.value) input.value = clean;
    });
  }

  // Run a recipe: [{ text, op }] where op maps the running value to the next.
  function run(recipe, start) {
    var v = start;
    return recipe.map(function (step) {
      v = step.op ? step.op(v) : v;
      return { text: step.text, value: v };
    });
  }

  function stepItem(step) {
    var li = el('li'), row = el('div', null, 'pt-row');
    row.appendChild(el('span', step.text));
    row.appendChild(el('span', fmt(step.value), 'pt-value'));
    li.appendChild(row);
    return li;
  }

  // ---- 1. Try it ----
  var first = $('pt-first'), last = $('pt-last');
  var stepsEl = $('pt-steps'), resultEl = $('pt-result'), errorEl = $('pt-error');
  var nextBtn = $('pt-next'), allBtn = $('pt-all'), resetBtn = $('pt-reset');
  var shown = 0;

  function digits() {
    if (!/^\d{3}$/.test(first.value) || !/^\d{4}$/.test(last.value)) return null;
    return { x: Number(first.value), L: Number(last.value) };
  }

  function classicSteps(d) {
    return run([
      { text: 'Type in the first three digits of your number' },
      { text: 'Multiply by 80', op: function (v) { return v * 80; } },
      { text: 'Add 1', op: function (v) { return v + 1; } },
      { text: 'Multiply by 250', op: function (v) { return v * 250; } },
      { text: 'Add the last four digits', op: function (v) { return v + d.L; } },
      { text: 'Add the last four digits again', op: function (v) { return v + d.L; } },
      { text: 'Subtract 250', op: function (v) { return v - 250; } },
      { text: 'Divide by 2', op: function (v) { return v / 2; } },
    ], d.x);
  }

  function renderTry() {
    var d = digits();
    stepsEl.replaceChildren();
    resultEl.textContent = '';
    errorEl.hidden = !!d;
    errorEl.textContent = d ? '' : 'Enter exactly 3 digits and then 4 digits.';
    nextBtn.disabled = allBtn.disabled = !d;
    if (!d) return;
    var steps = classicSteps(d);
    steps.slice(0, shown).forEach(function (s) { stepsEl.appendChild(stepItem(s)); });
    if (shown >= steps.length) {
      var end = steps[steps.length - 1].value;
      resultEl.textContent = 'Look familiar? ' + fmt(end) + ' → ' + phone(d.x, d.L) + ' ✨';
      nextBtn.disabled = allBtn.disabled = true;
    }
  }

  nextBtn.addEventListener('click', function () { shown += 1; renderTry(); renderWhy(); });
  allBtn.addEventListener('click', function () { shown = 99; renderTry(); renderWhy(); });
  resetBtn.addEventListener('click', function () { shown = 0; renderTry(); renderWhy(); });

  // ---- 2. Why it works (with the reader's digits, once the trick is revealed) ----
  var whyEl = $('pt-why');
  function renderWhy() {
    var d = digits();
    whyEl.replaceChildren();
    if (!d || shown < 8) return;
    var lines = [
      'With your digits, x = ' + pad(d.x, 3) + ' and L = ' + pad(d.L, 4) + ':',
      pad(d.x, 3) + ' × 80 × 250 = ' + fmt(d.x * 20000) + '   (that\'s ' + pad(d.x, 3) + ' × 20,000)',
      '+ 1 × 250 − 250 = 0   (the decoy cancels itself)',
      '+ ' + fmt(d.L) + ' + ' + fmt(d.L) + ' = ' + fmt(2 * d.L),
      '÷ 2 → ' + fmt(d.x * 10000) + ' + ' + fmt(d.L) + ' = ' + fmt(d.x * 10000 + d.L) + ' → ' + phone(d.x, d.L),
    ];
    lines.forEach(function (t) { whyEl.appendChild(el('p', t)); });
  }

  // ---- 3. Make your own ----
  var aIn = $('pt-a'), jIn = $('pt-j');
  var recipeEl = $('pt-recipe'), customResult = $('pt-custom-result'), customError = $('pt-custom-error');

  function renderCustom() {
    recipeEl.replaceChildren();
    customResult.textContent = '';
    var A = Number(aIn.value), J = Number(jIn.value);
    var problem = '';
    if (!aIn.value || A < 1 || A > 20000) problem = 'Pick a first multiplier between 1 and 20,000.';
    else if (20000 % A !== 0) problem = '20,000 ÷ ' + fmt(A) + ' isn\'t a whole number, so the second multiplier would need a fraction. Try one from the list.';
    else if (!jIn.value) problem = 'Pick any whole number as the decoy.';
    customError.hidden = !problem;
    customError.textContent = problem;
    if (problem) return;

    var B = 20000 / A;
    var d = digits() || { x: 555, L: 123 };
    var steps = run([
      { text: 'Type in the first three digits of your number' },
      { text: 'Multiply by ' + fmt(A), op: function (v) { return v * A; } },
      { text: 'Add ' + fmt(J), op: function (v) { return v + J; } },
      { text: 'Multiply by ' + fmt(B), op: function (v) { return v * B; } },
      { text: 'Add the last four digits', op: function (v) { return v + d.L; } },
      { text: 'Add the last four digits again', op: function (v) { return v + d.L; } },
      { text: 'Subtract ' + fmt(J * B), op: function (v) { return v - J * B; } },
      { text: 'Divide by 2', op: function (v) { return v / 2; } },
    ], d.x);
    steps.forEach(function (s) { recipeEl.appendChild(stepItem(s)); });
    var end = steps[steps.length - 1].value;
    customResult.textContent = fmt(end) + ' → ' + phone(d.x, d.L) +
      (end === d.x * 10000 + d.L ? ' ✓ still works' : ' ✗');
  }

  [first, last, aIn, jIn].forEach(digitsOnly);
  [first, last].forEach(function (i) {
    i.addEventListener('input', function () { shown = 0; renderTry(); renderWhy(); renderCustom(); });
  });
  [aIn, jIn].forEach(function (i) { i.addEventListener('input', renderCustom); });

  renderTry();
  renderWhy();
  renderCustom();
})();
