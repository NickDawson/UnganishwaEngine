document.querySelectorAll('[data-campaign-view]').forEach(image => {
  const observe = () => {
    if (!image.naturalWidth) return;
    const observer = new IntersectionObserver(([entry]) => {
      if (entry.intersectionRatio >= 0.5) {
        observer.disconnect();
        fetch(image.dataset.campaignView, {method: 'POST', keepalive: true}).catch(() => {});
      }
    }, {threshold: 0.5});
    observer.observe(image);
  };
  if (image.complete) observe();
  else image.addEventListener('load', observe, {once: true});
});
