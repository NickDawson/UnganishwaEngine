(() => {
  const form = document.querySelector('#all-leagues');
  const date = document.querySelector('#score-date [name=day]');
  const button = form.querySelector('button');
  const status = form.querySelector('[role=status]');
  const marker = day => 'international-fixtures:' + day;
  async function request(day, sport) {
    const body = new FormData(form);
    body.set('day', day);
    if (sport) body.set('sport', sport);
    const response = await fetch(form.action, {method:'POST', body, redirect:'error'});
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || 'Could not load the schedule.');
    return data;
  }
  async function load() {
    if (!date.reportValidity() || button.disabled) return;
    const day = date.value;
    if (day < form.dataset.today) {
      status.textContent = 'Select today or a future date.';
      return;
    }
    button.disabled = true;
    let busy = false;
    const interact = () => { busy = true; };
    document.addEventListener('input', interact);
    document.addEventListener('click', interact, true);
    status.textContent = 'Checking active football leagues…';
    try {
      const {leagues} = await request(day);
      let count = 0, failed = 0, message = '';
      for (const [index, sport] of leagues.entries()) {
        status.textContent = 'Checking league ' + (index+1) + ' of ' + leagues.length + ' · ' + count + ' matches';
        try {
          count += (await request(day, sport)).count;
        } catch (error) {
          message = error.message;
          failed++;
          if (failed >= 3 || /HTTP (401|403|429)/.test(message)) {
            failed += leagues.length-index-1;
            break;
          }
        }
        await new Promise(resolve => setTimeout(resolve, 250));
      }
      const summary = day + ' EAT · ' + count + ' matches across ' + (leagues.length-failed) +
        ' leagues checked.' + (failed ? ' ' + failed + ' leagues unavailable. ' + message : '');
      status.textContent = summary;
      const link = document.createElement('a');
      link.href = form.dataset.results + '?day=' + day;
      link.textContent = 'View matches';
      if (count) status.append(' ', link);
      try {
        sessionStorage.setItem(marker(day), JSON.stringify({time:Date.now(),summary}));
      } catch { return; }
      if (count && !busy && date.value === day) location.replace(link.href);
    } catch (error) {
      status.textContent = 'Schedule unavailable. ' + error.message;
    } finally {
      document.removeEventListener('input', interact);
      document.removeEventListener('click', interact, true);
      button.disabled = false;
    }
  }
  button.onclick = load;
  const day = form.dataset.day;
  try {
    const previous = JSON.parse(sessionStorage.getItem(marker(day)));
    if (previous && Date.now()-previous.time < 1800000) status.textContent = previous.summary;
    else if (day === form.dataset.today && !location.search.includes('mode=')) load();
  } catch { /* Manual refresh remains available without session storage. */ }
})();
