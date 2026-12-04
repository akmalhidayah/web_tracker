(() => {
  const KUNCI_TEMA = 'tracker-tonasa.tema';
  const daftarTombolTema = document.querySelectorAll('[data-toggle-tema]');
  const sinkronkanTombolTema = () => {
    const gelap = document.documentElement.dataset.tema === 'gelap';
    const label = gelap ? 'Aktifkan tema terang' : 'Aktifkan tema gelap';
    daftarTombolTema.forEach((btn) => {
      btn.setAttribute('aria-pressed', String(gelap));
      btn.setAttribute('aria-label', label);
      btn.title = label;
    });
  };
  if (daftarTombolTema.length > 0) {
    sinkronkanTombolTema();
    daftarTombolTema.forEach((btn) => {
      btn.addEventListener('click', () => {
        const baru = document.documentElement.dataset.tema === 'gelap' ? 'terang' : 'gelap';
        document.documentElement.dataset.tema = baru;
        try {
          window.localStorage.setItem(KUNCI_TEMA, baru);
        } catch {
          /* Tema tetap berlaku selama halaman terbuka. */
        }
        sinkronkanTombolTema();
      });
    });
  }

  const tombol = document.querySelector('.login-password-toggle');
  const kolom = tombol && document.getElementById(tombol.getAttribute('aria-controls'));
  if (kolom) {
    tombol.hidden = false;
    tombol.addEventListener('click', () => {
      const tampil = kolom.type === 'password';
      kolom.type = tampil ? 'text' : 'password';
      tombol.setAttribute('aria-pressed', String(tampil));
    });
  }

  const dialog = document.getElementById('dialog-unduh-apk');
  if (!dialog) return;

  const pemicu = document.querySelectorAll('[data-buka-apk]');
  const penutup = dialog.querySelectorAll('[data-tutup-apk]');
  const tombolSalin = dialog.querySelector('[data-salin-link]');

  pemicu.forEach((el) => {
    el.addEventListener('click', () => {
      if (typeof dialog.showModal === 'function') {
        dialog.showModal();
      } else {
        const tautan = dialog.querySelector('.apk-download-btn');
        if (tautan) window.location.href = tautan.href;
      }
    });
  });

  penutup.forEach((el) => {
    el.addEventListener('click', () => dialog.close());
  });

  dialog.addEventListener('click', (event) => {
    if (event.target === dialog) dialog.close();
  });

  if (tombolSalin && navigator.clipboard) {
    const labelAwal = tombolSalin.querySelector('span');
    const teksAsli = labelAwal ? labelAwal.textContent : '';
    let pengaturWaktu = null;

    tombolSalin.addEventListener('click', async () => {
      try {
        const urlLengkap = new URL(tombolSalin.getAttribute('data-salin-link'), window.location.origin).href;
        await navigator.clipboard.writeText(urlLengkap);
        if (labelAwal) labelAwal.textContent = 'Link unduhan berhasil disalin!';
        tombolSalin.classList.add('is-copied');
        window.clearTimeout(pengaturWaktu);
        pengaturWaktu = window.setTimeout(() => {
          if (labelAwal) labelAwal.textContent = teksAsli;
          tombolSalin.classList.remove('is-copied');
        }, 2200);
      } catch {
        /* Abaikan jika izin clipboard dibatasi browser. */
      }
    });
  }
})();
