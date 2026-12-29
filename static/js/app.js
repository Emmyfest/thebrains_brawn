const menu = document.getElementById('menu');
const sidebar = document.getElementById('sidebar');
menu.addEventListener('click', () => menu.setAttribute('aria-expanded', sidebar.classList.toggle('open')));

// Loading state: stop double submission
document.querySelectorAll('form[method="post"]').forEach(form => form.addEventListener('submit', event => {
  const button = event.submitter;
  if (button) { button.classList.add('busy'); setTimeout(() => { button.disabled = true; }); }
}));
document.querySelectorAll('input.copy').forEach(i => i.addEventListener('focus', () => i.select()));

// Ask before destructive actions; print certificates and reports
document.addEventListener('click', event => {
  const ask = event.target.closest('[data-confirm]');
  if (ask && !confirm(ask.dataset.confirm)) { event.preventDefault(); return; }
  if (event.target.closest('[data-print]')) window.print();
});

document.querySelectorAll('[data-theme-toggle]').forEach(button => button.addEventListener('click', () => {
  const dark = document.documentElement.dataset.theme !== 'dark';
  document.documentElement.dataset.theme = dark ? 'dark' : '';
  try { localStorage.setItem('bb-theme', dark ? 'dark' : 'light'); } catch (e) {}
  document.dispatchEvent(new Event('themechange'));
}));
// Close the "Add new" menu when clicking elsewhere
document.addEventListener('click', event => {
  document.querySelectorAll('.quick[open]').forEach(menu => { if (!menu.contains(event.target)) menu.open = false; });
});
