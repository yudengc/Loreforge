/* Homepage interactions: live local stats, reveal animations, sticky header state. */
document.documentElement.classList.add('js');

const $h = (id) => document.getElementById(id);
const reducedMotion = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

function setText(id, value) { const el = $h(id); if (el) el.textContent = value; }

async function loadLive() {
  try {
    const res = await fetch('/api/stats');
    if (!res.ok) return;
    const s = await res.json();
    setText('live-sources', s.sources);
    setText('live-chunks', s.chunks);
    setText('live-knowledge', s.knowledge_items);
    setText('live-version', s.current_version_id ? 'v' + s.current_version_id : '—');
    setText('live-llm', s.llm_configured ? (s.llm_model || '已配置') : '证据模式');
  } catch (e) { /* keep em dashes when server is unavailable */ }
}

function initReveal() {
  const els = Array.from(document.querySelectorAll('.reveal'));
  if (!els.length) return;
  if (reducedMotion || !('IntersectionObserver' in window)) {
    els.forEach((el) => el.classList.add('in'));
    return;
  }
  const io = new IntersectionObserver((entries) => {
    entries.forEach((entry) => {
      if (entry.isIntersecting) {
        entry.target.classList.add('in');
        io.unobserve(entry.target);
      }
    });
  }, { threshold: 0.12, rootMargin: '0px 0px -40px 0px' });
  els.forEach((el) => io.observe(el));
}

function initHeader() {
  const header = $h('home-header');
  if (!header) return;
  const onScroll = () => header.classList.toggle('scrolled', window.scrollY > 12);
  onScroll();
  window.addEventListener('scroll', onScroll, { passive: true });
}

loadLive();
initReveal();
initHeader();
