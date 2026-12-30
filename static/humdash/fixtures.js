// Refresh the local snapshot only. The scheduled worker owns provider requests.
const board = document.querySelector('[data-fixture-board]');
async function refreshFixtures() {
    if (document.hidden || board.querySelector('input:focus,select:focus')) return;
    try {
        const response = await fetch(location.href, {cache: 'no-store', redirect: 'error', headers: {'X-Fixture-Poll': '1'}});
        if (!response.ok) return;
        const page = new DOMParser().parseFromString(await response.text(), 'text/html');
        const latest = page.querySelector('#fixture-results');
        const results = document.querySelector('#fixture-results');
        if (!latest) return;
        const usage = page.querySelector('#fixture-usage');
        if (usage) document.querySelector('#fixture-usage').replaceWith(usage);
        board.querySelector('button').disabled = page.querySelector('[data-fixture-board] button').disabled;
        const select = board.querySelector('select');
        if (select.value === '' && !select.matches(':focus')) select.replaceWith(page.querySelector('[data-fixture-board] select'));
        if (!results.contains(document.activeElement) && latest.innerHTML !== results.innerHTML) {
            results.replaceWith(latest);
        }
    } catch {
        // Keep the last timestamped snapshot if offline.
    }
}
setInterval(refreshFixtures, 60000);
