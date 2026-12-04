// Stock options post: LONG/SHORT + CALL/PUT builder.
// Reads the matching row of "The four basic positions" table, so the table
// is the one source of truth, and highlights that row.
(() => {
  const builder = document.querySelector('[data-builder]');
  if (!builder) return;
  const out = (k) => builder.querySelector(`[data-out="${k}"]`);
  const state = { side: 'LONG', type: 'CALL' };

  function render() {
    const pos = `${state.side} ${state.type}`;
    builder.querySelectorAll('button[data-side]').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.side === state.side)));
    builder.querySelectorAll('button[data-type]').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.type === state.type)));
    document.querySelectorAll('tr[data-pos]').forEach((tr) => tr.classList.toggle('op-active', tr.dataset.pos === pos));
    const row = document.querySelector(`tr[data-pos="${pos}"]`);
    if (!row) return;
    const cells = row.querySelectorAll('td');
    out('name').textContent = pos;
    out('outlook').textContent = cells[2].textContent;
    out('risk').textContent = cells[3].textContent;
    out('reward').textContent = cells[4].textContent;
    out('how').innerHTML = cells[5].innerHTML;
  }

  builder.addEventListener('click', (e) => {
    const b = e.target.closest('button');
    if (!b) return;
    if (b.dataset.side) state.side = b.dataset.side;
    if (b.dataset.type) state.type = b.dataset.type;
    render();
  });
  render();
})();
