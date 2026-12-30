document.querySelectorAll('[data-slider]').forEach(root => {
  const options = JSON.parse(root.dataset.slider);
  const controls = root.querySelector('.ad-controls');
  const fallback = root.querySelector('.ad-fallback');
  let slides = [...root.querySelectorAll('.ad-slide')];
  let current, observer, timer, expiryTimer, touch;
  let visible = false, counted = false, hovered = false, paused = false;

  function sync() {
    clearTimeout(timer);
    if (!current || !visible || document.hidden) return;
    const image = current.querySelector('img');
    if (!image.complete || !image.naturalWidth) return;
    if (!counted) {
      counted = true;
      fetch(image.dataset.campaignView, {method: 'POST', keepalive: true}).catch(() => {});
    }
    if (slides.length > 1 && options.autoplay && !hovered && !paused &&
        !current.contains(document.activeElement)) {
      timer = setTimeout(() => step(1), options.seconds * 1000);
    }
  }

  function select(slide) {
    if (!slide || Number(slide.dataset.expires) <= Date.now()) return refresh();
    if (current === slide) return sync();
    observer?.disconnect();
    clearTimeout(timer);
    if (current) current.hidden = true;
    current = slide;
    visible = counted = false;
    current.hidden = false;
    controls.querySelectorAll('.ad-dot').forEach((dot, i) => {
      dot.setAttribute('aria-current', String(slides[i] === current));
    });
    const image = slide.querySelector('img');
    image.loading = 'eager';
    observer = new IntersectionObserver(([entry]) => {
      if (current !== slide) return;
      visible = entry.intersectionRatio >= 0.5 && entry.isIntersecting;
      sync();
    }, {threshold: 0.5});
    observer.observe(image);
  }

  function step(direction) {
    if (slides.length > 1) select(slides[(slides.indexOf(current) + direction + slides.length) % slides.length]);
  }

  function button(label, text, handler) {
    const element = document.createElement('button');
    element.type = 'button';
    element.setAttribute('aria-label', label);
    element.textContent = text;
    element.addEventListener('click', handler);
    controls.append(element);
    return element;
  }

  function renderControls() {
    controls.replaceChildren();
    controls.hidden = slides.length < 2;
    if (controls.hidden) return;
    if (options.dots) {
      slides.forEach((slide, i) => {
        const dot = button('Show advertisement ' + (i + 1), '', () => select(slide));
        dot.className = 'ad-dot';
        dot.setAttribute('aria-current', String(slide === current));
      });
    } else {
      button('Previous advertisement', '‹', () => step(-1));
      button('Next advertisement', '›', () => step(1));
    }
    if (options.autoplay) {
      const toggle = button('', '', () => {
        paused = !paused;
        update();
        sync();
      });
      function update() {
        toggle.textContent = paused ? '▶' : 'Ⅱ';
        toggle.setAttribute('aria-label', paused ? 'Resume advertisements' : 'Pause advertisements');
      }
      update();
    }
  }

  function refresh() {
    clearTimeout(expiryTimer);
    const now = Date.now();
    const remaining = slides.filter(slide => Number(slide.dataset.expires) > now && !slide.dataset.failed);
    if (remaining.length !== slides.length || !current) {
      for (const slide of slides) if (!remaining.includes(slide)) slide.remove();
      slides = remaining;
      renderControls();
      if (!slides.includes(current)) {
        observer?.disconnect();
        clearTimeout(timer);
        current = null;
        if (slides.length) select(slides[0]);
      }
    }
    fallback.hidden = slides.length > 0;
    if (!slides.length) return;
    const nextExpiry = Math.min(...slides.map(slide => Number(slide.dataset.expires)));
    expiryTimer = setTimeout(refresh, Math.min(86400000, nextExpiry - now));
    sync();
  }

  for (const slide of slides) {
    const image = slide.querySelector('img');
    image.addEventListener('load', () => { if (slide === current) sync(); });
    image.addEventListener('error', () => { slide.dataset.failed = '1'; refresh(); });
    if (image.complete && !image.naturalWidth) slide.dataset.failed = '1';
  }
  if (options.hover) {
    root.addEventListener('pointerenter', event => {
      if (event.pointerType === 'mouse') { hovered = true; sync(); }
    });
    root.addEventListener('pointerleave', () => { hovered = false; sync(); });
  }
  root.addEventListener('focusin', sync);
  root.addEventListener('focusout', () => queueMicrotask(sync));
  root.addEventListener('touchstart', event => {
    touch = event.touches.length === 1 ? event.touches[0] : null;
  }, {passive: true});
  root.addEventListener('touchend', event => {
    if (!touch || slides.length < 2) return;
    const dx = event.changedTouches[0].clientX - touch.clientX;
    const dy = event.changedTouches[0].clientY - touch.clientY;
    touch = null;
    if (Math.abs(dx) > 40 && Math.abs(dx) > Math.abs(dy)) {
      if (event.cancelable) event.preventDefault();
      step(dx < 0 ? 1 : -1);
    }
  }, {passive: false});
  document.addEventListener('visibilitychange', refresh);
  window.addEventListener('pageshow', refresh);
  refresh();
});
