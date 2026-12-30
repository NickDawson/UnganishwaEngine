// Poll only the server's stored match. The browser never calls the provider.
setInterval(async () => {
    const panel = document.querySelector('#match-panel');
    if (document.hidden || panel.contains(document.activeElement)) return;
    try {
        const response = await fetch(location.href, {
            cache: 'no-store', redirect: 'error', headers: {'X-Fixture-Poll': '1'}
        });
        if (!response.ok) return;
        const html = new DOMParser().parseFromString(await response.text(), 'text/html');
        const latest = html.querySelector('#match-panel');
        if (latest && !panel.contains(document.activeElement) && latest.innerHTML !== panel.innerHTML) {
            panel.replaceWith(latest);
        }
    } catch {
        // Keep the timestamped snapshot when the network is unavailable.
    }
}, 60000);
