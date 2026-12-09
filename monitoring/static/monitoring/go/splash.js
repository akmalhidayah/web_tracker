window.addEventListener('flutter-first-frame', function () {
  var el = document.getElementById('go-splash');
  if (!el) return;
  el.classList.add('selesai');
  setTimeout(function () {
    if (el.parentNode) el.parentNode.removeChild(el);
  }, 320);
});
