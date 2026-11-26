// From static/src/offline/template.html: fill any #starfield element with
// twinkling stars (styled by vedic-knowledge.css), and mark .section
// elements visible as they scroll into view.
//
// The old version polled for #starfield because React rendered the page
// after load; with static HTML it already exists, so no polling.

const field = document.getElementById('starfield');
if (field) {
  for (let i = 0; i < 180; i++) {
    const star = document.createElement('div');
    star.className = 'star';
    const size = Math.random() < 0.85 ? Math.random() * 1.5 + 0.5 : Math.random() * 3 + 1.5;
    star.style.cssText =
      `width:${size}px;height:${size}px;top:${Math.random() * 100}%;left:${Math.random() * 100}%;` +
      `--d:${Math.random() * 5 + 3}s;--delay:${Math.random() * 6}s;--max-op:${Math.random() * 0.5 + 0.1};`;
    field.appendChild(star);
  }
}

const sections = document.querySelectorAll('.section');
if (sections.length) {
  const observer = new IntersectionObserver(
    (entries) =>
      entries.forEach((entry) => {
        if (entry.isIntersecting) entry.target.classList.add('visible');
      }),
    { threshold: 0.1 },
  );
  sections.forEach((section) => observer.observe(section));
}
