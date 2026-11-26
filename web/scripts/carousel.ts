// Minimal replacement for Bootstrap's carousel JS, so post HTML that was
// written against Bootstrap keeps working without loading Bootstrap.
//
// Understands both Bootstrap 5 attributes (data-bs-target / data-bs-slide /
// data-bs-slide-to) and the Bootstrap 4 ones some older posts use
// (href="#id" / data-slide / data-target / data-slide-to).
// Carousels never auto-advance.

function show(carousel: Element, next: number) {
  const items = carousel.querySelectorAll<HTMLElement>(':scope > .carousel-inner > .carousel-item');
  if (!items.length) return;
  const index = (next + items.length) % items.length;
  items.forEach((item, i) => item.classList.toggle('active', i === index));
  carousel
    .querySelectorAll(':scope > .carousel-indicators > *')
    .forEach((dot, i) => {
      dot.classList.toggle('active', i === index);
      if (i === index) dot.setAttribute('aria-current', 'true');
      else dot.removeAttribute('aria-current');
    });
}

function current(carousel: Element): number {
  const items = Array.from(carousel.querySelectorAll(':scope > .carousel-inner > .carousel-item'));
  return Math.max(0, items.findIndex((item) => item.classList.contains('active')));
}

document.addEventListener('click', (event) => {
  const trigger = (event.target as Element).closest<HTMLElement>(
    '[data-bs-slide], [data-slide], [data-bs-slide-to], [data-slide-to]',
  );
  if (!trigger) return;

  const selector =
    trigger.dataset.bsTarget ?? trigger.dataset.target ?? trigger.getAttribute('href') ?? '';
  const carousel =
    (selector.startsWith('#') && document.querySelector(selector)) || trigger.closest('.carousel');
  if (!carousel) return;
  event.preventDefault();

  const to = trigger.dataset.bsSlideTo ?? trigger.dataset.slideTo;
  if (to !== undefined) {
    show(carousel, Number(to));
    return;
  }
  const dir = trigger.dataset.bsSlide ?? trigger.dataset.slide;
  show(carousel, current(carousel) + (dir === 'prev' ? -1 : 1));
});
