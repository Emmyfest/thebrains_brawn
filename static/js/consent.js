// Ask before counting page views. Nothing is sent unless the visitor accepts.
(() => {
  const KEY = 'bb-consent';
  const read = () => { try { return localStorage.getItem(KEY); } catch { return null; } };
  const write = value => { try { value ? localStorage.setItem(KEY, value) : localStorage.removeItem(KEY); } catch { /* private mode */ } };
  const count = () => fetch('/api/pageview', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ path: location.pathname })
  }).catch(() => {});

  function ask() {
    const bar = document.createElement('div');
    bar.className = 'consent';
    bar.setAttribute('role', 'region');
    bar.setAttribute('aria-label', 'Cookie choice');
    bar.innerHTML = '<p>We use a cookie the site needs to work. May we also count page views? ' +
      '<a href="/cookies">Cookie notice</a></p><button type="button" data-choice="no">Decline</button>' +
      '<button type="button" data-choice="yes">Accept</button>';
    bar.addEventListener('click', e => {
      const choice = e.target.dataset.choice;
      if (!choice) return;
      write(choice);
      bar.remove();
      if (choice === 'yes') count();
    });
    document.body.append(bar);
  }

  document.querySelectorAll('[data-consent-reset]').forEach(el => el.addEventListener('click', () => { write(null); ask(); }));
  if (read() === 'yes') count();
  else if (read() !== 'no') ask();
})();
