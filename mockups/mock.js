const pick = v => { document.querySelectorAll('[data-pick]').forEach(b => b.setAttribute('aria-pressed', b.dataset.pick === v));
  document.querySelectorAll('[data-v]').forEach(d => d.hidden = d.dataset.v !== v); document.body.dataset.ver = v; };
document.querySelectorAll('[data-pick]').forEach(b => b.addEventListener('click', () => pick(b.dataset.pick)));
document.body.dataset.ver = 'global';
