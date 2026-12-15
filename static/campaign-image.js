document.querySelectorAll('[data-campaign-image]').forEach(image => {
  const frame = image.closest('.campaign-image-frame');
  const fallback = frame && frame.querySelector('[data-campaign-image-fallback]');
  if (!fallback) return;
  const showFallback = () => { image.hidden = true; fallback.hidden = false; };
  const showImage = () => { fallback.hidden = true; image.hidden = false; };
  image.addEventListener('load', showImage, { once: true });
  image.addEventListener('error', showFallback, { once: true });
  if (image.complete) {
    if (image.naturalWidth > 0) showImage();
    else showFallback();
  }
});
