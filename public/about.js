/* Krikbuzz Live - about page contact form */
(() => {
  'use strict';

  const KB = window.KB;
  const form = document.getElementById('contactForm');
  if (!form) return;

  const nameEl = document.getElementById('contactName');
  const emailEl = document.getElementById('contactEmail');
  const messageEl = document.getElementById('contactMessage');
  const statusEl = document.getElementById('contactStatus');
  const submitBtn = document.getElementById('contactSubmit');

  function setStatus(text, cls) {
    statusEl.textContent = text || '';
    statusEl.className = `form-note${cls ? ' ' + cls : ''}`;
  }

  function prefillFromUser() {
    const user = KB.getUser();
    if (!user) return;
    if (nameEl && !nameEl.value) nameEl.value = user.name || '';
    if (emailEl && !emailEl.value) emailEl.value = user.email || '';
  }

  prefillFromUser();
  document.addEventListener('kb:auth', prefillFromUser);

  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const name = nameEl.value.trim();
    const email = emailEl.value.trim();
    const message = messageEl.value.trim();

    if (!name) { setStatus('Please add your name.', 'err'); nameEl.focus(); return; }
    if (!email || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) { setStatus('Please enter a valid email address.', 'err'); emailEl.focus(); return; }
    if (message.length < 5) { setStatus('Your message needs at least 5 characters.', 'err'); messageEl.focus(); return; }

    submitBtn.disabled = true;
    submitBtn.textContent = 'Sending…';
    setStatus('Sending your message…', '');
    try {
      const data = await KB.api('/api/contact', {
        method: 'POST',
        body: JSON.stringify({ name, email, message }),
      });
      form.reset();
      prefillFromUser();
      setStatus(data.message || 'Thanks — your message has been received.', 'ok');
    } catch (err) {
      setStatus(err.message || 'Could not send your message. Please try again.', 'err');
    } finally {
      submitBtn.disabled = false;
      submitBtn.textContent = 'Send message';
    }
  });
})();
