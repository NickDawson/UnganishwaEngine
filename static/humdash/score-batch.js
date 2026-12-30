(() => {
  const button = document.getElementById('estimate-all');
  const status = document.getElementById('estimate-status');
  const forms = [...document.querySelectorAll('form[data-estimate]')];
  if (!forms.length) return;
  button.hidden = false;
  button.onclick = async () => {
    button.disabled = true;
    try {
      for (const [i, form] of forms.entries()) {
        status.textContent = `Checking match ${i+1} of ${forms.length}…`;
        const data = new FormData(form);
        data.set('fixture', form.elements.fixture.value);
        data.set('action', 'estimate-batch');
        const result = await fetch(form.action, {method:'POST',body:data,redirect:'error'});
        if (result.status !== 204) {
          const message = await result.json();
          status.textContent = message.error || 'Import stopped.';
          return;
        }
      }
      location.assign(forms[0].action);
    } catch {
      status.textContent = 'Import interrupted. Refresh to see saved predictions.';
    } finally {
      button.disabled = false;
    }
  };
})();
