// Submit the booking date picker as soon as a choice changes
document.querySelectorAll('[data-autosubmit]').forEach(el => el.addEventListener('change', () => el.form.submit()));
document.addEventListener('click', event => {
  const ask = event.target.closest('[data-confirm]');
  if (ask && !confirm(ask.dataset.confirm)) event.preventDefault();
});
