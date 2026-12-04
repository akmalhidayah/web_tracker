(() => {
  try {
    const tersimpan = window.localStorage.getItem('tracker-tonasa.tema');
    document.documentElement.dataset.tema = tersimpan === 'gelap' ? 'gelap' : 'terang';
  } catch {
    document.documentElement.dataset.tema = 'terang';
  }
})();
