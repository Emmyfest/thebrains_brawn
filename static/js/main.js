// Header shadow on scroll
const header = document.getElementById('header');
const heroSlider = document.getElementById('slider');
const onScroll = () => {
  header.classList.toggle('scrolled', window.scrollY > 40);
  // White header over the hero, navy for the rest of the page
  header.classList.toggle('light', heroSlider.getBoundingClientRect().bottom > 61);
};
addEventListener('scroll', onScroll, { passive: true });
onScroll();

// Mobile menu
const nav = document.getElementById('nav');
const burger = document.getElementById('burger');
const setMenu = open => {
  nav.classList.toggle('open', open);
  burger.setAttribute('aria-expanded', open);
};
burger.addEventListener('click', () => setMenu(!nav.classList.contains('open')));
nav.addEventListener('click', e => { if (e.target.closest('a')) setMenu(false); });

// Draw the approach curve when it scrolls into view
if ('IntersectionObserver' in window) {
  document.documentElement.classList.add('js');
  const stages = document.getElementById('stages');
  new IntersectionObserver(([entry], observer) => {
    if (entry.isIntersecting) { stages.classList.add('drawn'); observer.disconnect(); }
  }, { threshold: 0.3 }).observe(stages);
}

// Enquiry form
const form = document.getElementById('enquiry');
const statusLine = document.getElementById('status');
const show = (text, error) => {
  statusLine.textContent = text;
  statusLine.classList.toggle('error', error);
};
form.addEventListener('submit', async e => {
  e.preventDefault();
  if (!form.reportValidity()) return;
  const button = form.querySelector('button');
  button.disabled = true;
  show('Sending…', false);
  try {
    const res = await fetch('/api/enquiry', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(Object.fromEntries(new FormData(form)))
    });
    const data = await res.json();
    show(data.message, !data.ok);
    if (data.ok) form.reset();
  } catch {
    show('Something went wrong. Please email or call us.', true);
  } finally {
    button.disabled = false;
  }
});

// Hero slider: auto-advance, arrows, dots, swipe
const slider = document.getElementById('slider');
const slides = slider.querySelectorAll('.slide');
const dots = slider.querySelectorAll('.dots button');
let current = 0, timer, startX = null;
const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)').matches;

function go(index) {
  current = (index + slides.length) % slides.length;
  slides.forEach((slide, i) => slide.classList.toggle('active', i === current));
  dots.forEach((dot, i) => dot.classList.toggle('on', i === current));
}
function play() {
  clearInterval(timer);
  if (!reducedMotion) timer = setInterval(() => go(current + 1), 5000);
}
const move = index => { go(index); play(); };
document.getElementById('prev').addEventListener('click', () => move(current - 1));
document.getElementById('next').addEventListener('click', () => move(current + 1));
dots.forEach((dot, i) => dot.addEventListener('click', () => move(i)));
slider.addEventListener('pointerdown', e => { if (e.target.closest('a, button')) return; startX = e.clientX; });
slider.addEventListener('pointerup', e => {
  if (startX !== null && Math.abs(e.clientX - startX) > 50) move(current + (e.clientX < startX ? 1 : -1));
  startX = null;
});
play();

// Service tabs under the hero
const tabs = document.querySelectorAll('[role="tab"]');
tabs.forEach(tab => tab.addEventListener('click', () => tabs.forEach(other => {
  const on = other === tab;
  other.setAttribute('aria-selected', on);
  document.getElementById(other.getAttribute('aria-controls')).hidden = !on;
})));
