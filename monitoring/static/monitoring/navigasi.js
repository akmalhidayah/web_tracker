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
          localStorage.setItem(KUNCI_TEMA, baru);
        } catch {
          // Tema tetap aktif selama sesi halaman ini.
        }
        sinkronkanTombolTema();
      });
    });
  }

  const pilihSumberGps = document.querySelector('select[name="sumber_gps"]');
  if (pilihSumberGps) {
    const formGps = pilihSumberGps.closest('form') || document;
    const barisField = (nama) => formGps.querySelector(`[name="${nama}"]`)?.closest('.form-row, .profile-field');
    const pilihAuthGps = formGps.querySelector('select[name="gps_mode_auth"]');
    const pilihEkspeditur = formGps.querySelector('select[name="ekspeditur"]');
    const adalahFormEkspeditur = Boolean(
      pilihAuthGps || formGps.querySelector('[name="gps_api_url"]') || formGps.querySelector('[name="token_api_baru"]'),
    );

    let petaModeEkspeditur = {};
    try {
      petaModeEkspeditur = JSON.parse(pilihSumberGps.dataset.petaModeEkspeditur || '{}') || {};
    } catch {
      petaModeEkspeditur = {};
    }

    const aturTampil = (el, tampil) => {
      if (el) el.hidden = !tampil;
    };

    const segarkanFormGps = () => {
      if (adalahFormEkspeditur) {
        const pakaiPerangkat = pilihSumberGps.value === 'perangkat';
        const modeAuth = pilihAuthGps?.value || 'token';
        for (const nama of ['gps_penyedia', 'gps_mode_auth', 'gps_api_url', 'token_webhook_baru', 'gps_api_aktif']) {
          aturTampil(barisField(nama), pakaiPerangkat);
        }
        aturTampil(barisField('token_api_baru'), pakaiPerangkat && modeAuth === 'token');
        aturTampil(barisField('gps_api_username'), pakaiPerangkat && modeAuth === 'akun');
        aturTampil(barisField('password_api_baru'), pakaiPerangkat && modeAuth === 'akun');
        document.querySelectorAll('[data-khusus-gps-perangkat]').forEach((el) => {
          el.hidden = !pakaiPerangkat;
        });
        return;
      }

      let pakaiPerangkatTruk = pilihSumberGps.value === 'perangkat';
      if (pilihSumberGps.value === 'ikuti') {
        const idEksp = pilihEkspeditur?.value || '';
        const modeInduk = (idEksp && petaModeEkspeditur[idEksp]) || pilihSumberGps.dataset.modeEkspeditur || 'aplikasi';
        pakaiPerangkatTruk = modeInduk === 'perangkat';
      }
      aturTampil(barisField('id_gps_eksternal'), pakaiPerangkatTruk);
      aturTampil(barisField('pengemudi_tetap'), pakaiPerangkatTruk);
    };

    segarkanFormGps();
    pilihSumberGps.addEventListener('change', segarkanFormGps);
    pilihAuthGps?.addEventListener('change', segarkanFormGps);
    pilihEkspeditur?.addEventListener('change', segarkanFormGps);
  }

  const tombol = document.querySelector('.sidebar-toggle');
  const sidebar = document.getElementById('sidebar-utama');
  if (!tombol || !sidebar) return;

  const root = document.documentElement;
  const layarKecil = window.matchMedia('(max-width: 870px)');
  const kunci = 'tracker-tonasa.sidebar-desktop';
  const profil = document.querySelector('.profile-menu');
  const notif = document.querySelector('.notif-menu');
  const kunciNotif = `tracker-tonasa.notif-dibaca.${notif?.dataset.notifUser || 'umum'}`;
  const lencanaNotif = notif?.querySelector('.notif-badge');
  const daftarNotif = notif?.querySelector('.notif-list');
  const kosongNotif = notif?.querySelector('.notif-empty');
  const tombolBacaNotif = notif?.querySelector('.notif-mark-read');
  const header = tombol.closest('.topbar');
  const latar = document.createElement('div');
  latar.className = 'sidebar-backdrop';
  latar.setAttribute('aria-hidden', 'true');
  sidebar.before(latar);
  const konten = document.querySelectorAll('.workspace > main, .tonasa-admin #main, .skip-link');
  const dinonaktifkan = new Set();
  let desktopTerbuka = true;
  try {
    desktopTerbuka = localStorage.getItem(kunci) !== 'tertutup';
  } catch {
    // Navigasi tetap bekerja jika browser memblokir penyimpanan.
  }

  function tampilkan(terbuka) {
    const label = terbuka ? 'Ringkas menu navigasi' : 'Perluas menu navigasi';
    root.dataset.sidebar = terbuka ? 'terbuka' : 'tertutup';
    tombol.setAttribute('aria-expanded', String(terbuka));
    tombol.setAttribute('aria-label', label);
    tombol.title = label;
    if (terbuka && layarKecil.matches) {
      for (const bagian of konten) {
        if (bagian.hasAttribute('inert')) continue;
        bagian.setAttribute('inert', '');
        dinonaktifkan.add(bagian);
      }
    } else {
      dinonaktifkan.forEach((bagian) => bagian.removeAttribute('inert'));
      dinonaktifkan.clear();
    }
  }

  function ukurHeader() {
    if (header) root.style.setProperty('--drawer-top', `${header.getBoundingClientRect().height}px`);
  }

  function sesuaikanLayar() {
    if (layarKecil.matches && sidebar.contains(document.activeElement)) tombol.focus({ preventScroll: true });
    tampilkan(!layarKecil.matches && desktopTerbuka);
  }

  tombol.hidden = false;
  sesuaikanLayar();
  ukurHeader();
  if (header) new ResizeObserver(ukurHeader).observe(header);
  layarKecil.addEventListener('change', sesuaikanLayar);

  tombol.addEventListener('click', (event) => {
    const terbuka = root.dataset.sidebar !== 'terbuka';
    tampilkan(terbuka);
    if (!layarKecil.matches) {
      desktopTerbuka = terbuka;
      try {
        localStorage.setItem(kunci, terbuka ? 'terbuka' : 'tertutup');
      } catch {
        // Pilihan tetap dipakai selama halaman ini terbuka.
      }
    }
    if (terbuka) {
      if (profil && layarKecil.matches) profil.open = false;
      if (notif && layarKecil.matches) notif.open = false;
      if (event.detail === 0) sidebar.querySelector('nav a')?.focus({ preventScroll: true });
    }
  });

  function ambilSetDibaca() {
    try {
      const mentah = localStorage.getItem(kunciNotif);
      const daftar = mentah ? JSON.parse(mentah) : [];
      return new Set(Array.isArray(daftar) ? daftar : []);
    } catch {
      return new Set();
    }
  }

  function simpanSetDibaca(setIds) {
    try {
      const batas = Array.from(setIds).slice(-120);
      localStorage.setItem(kunciNotif, JSON.stringify(batas));
    } catch {
      // Status tetap aktif di memori halaman.
    }
  }

  const sudahDibaca = ambilSetDibaca();

  function segarkanLencanaNotif() {
    if (!notif || !daftarNotif) return;
    const semuaItem = Array.from(daftarNotif.querySelectorAll('.notif-item[data-notif-id]'));
    let belumDibaca = 0;
    for (const el of semuaItem) {
      const baru = !sudahDibaca.has(el.dataset.notifId);
      el.classList.toggle('is-unread', baru);
      if (baru) belumDibaca += 1;
    }
    const adaItem = semuaItem.length > 0;
    daftarNotif.hidden = !adaItem;
    if (kosongNotif) kosongNotif.hidden = adaItem;
    if (lencanaNotif) {
      lencanaNotif.hidden = belumDibaca === 0;
      lencanaNotif.textContent = belumDibaca > 9 ? '9+' : String(belumDibaca);
    }
    if (tombolBacaNotif) {
      tombolBacaNotif.hidden = !adaItem;
      tombolBacaNotif.disabled = belumDibaca === 0;
      tombolBacaNotif.textContent = belumDibaca === 0 ? 'Sudah dibaca' : 'Tandai dibaca';
    }
  }

  function renderDaftarNotif(items) {
    if (!daftarNotif) return;
    daftarNotif.replaceChildren(
      ...items.map((item) => {
        const li = document.createElement('li');
        li.className = 'notif-item';
        li.dataset.notifId = item.id;

        const tautan = document.createElement('a');
        tautan.className = 'notif-link';
        tautan.href = item.url;

        const jenisValid = item.jenis === 'laporan' || item.jenis === 'pengingat' ? item.jenis : 'mulai';
        const titik = document.createElement('span');
        titik.className = `notif-bullet notif-bullet-${jenisValid}`;
        titik.setAttribute('aria-hidden', 'true');

        const isi = document.createElement('span');
        isi.className = 'notif-body';
        const judul = document.createElement('strong');
        judul.textContent = item.judul;
        const pesan = document.createElement('span');
        pesan.className = 'notif-message';
        pesan.textContent = item.pesan;
        const waktu = document.createElement('small');
        waktu.textContent = item.waktu;
        isi.append(judul, pesan, waktu);

        tautan.append(titik, isi);
        li.append(tautan);
        return li;
      }),
    );
    segarkanLencanaNotif();
  }

  segarkanLencanaNotif();

  daftarNotif?.addEventListener('click', (event) => {
    const baris = event.target.closest('.notif-item[data-notif-id]');
    if (!baris) return;
    sudahDibaca.add(baris.dataset.notifId);
    simpanSetDibaca(sudahDibaca);
    segarkanLencanaNotif();
  });

  tombolBacaNotif?.addEventListener('click', () => {
    if (!daftarNotif) return;
    daftarNotif.querySelectorAll('.notif-item[data-notif-id]').forEach((el) => {
      sudahDibaca.add(el.dataset.notifId);
    });
    simpanSetDibaca(sudahDibaca);
    segarkanLencanaNotif();
  });

  if (notif?.dataset.notifUrl) {
    const urlNotif = notif.dataset.notifUrl;
    const muatNotif = async () => {
      if (document.hidden) return;
      try {
        const respons = await window.fetch(urlNotif, {
          headers: { Accept: 'application/json' },
          credentials: 'same-origin',
          cache: 'no-store',
        });
        if (
          respons.ok &&
          !respons.redirected &&
          respons.headers.get('content-type')?.includes('application/json')
        ) {
          const data = await respons.json();
          if (Array.isArray(data.item)) renderDaftarNotif(data.item);
        }
      } catch {
        // Pertahankan daftar pemberitahuan terakhir bila koneksi sementara terputus.
      }
    };
    window.setInterval(muatNotif, 30_000);
    window.addEventListener('armada:diperbarui', muatNotif);
    document.addEventListener('visibilitychange', () => {
      if (!document.hidden) muatNotif();
    });
  }

  notif?.addEventListener('toggle', () => {
    if (notif.open && profil) profil.open = false;
  });
  profil?.addEventListener('toggle', () => {
    if (profil.open && notif) notif.open = false;
  });

  document.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape') return;
    if (notif?.open) {
      notif.open = false;
      notif.querySelector('summary')?.focus({ preventScroll: true });
      return;
    }
    if (profil?.open) {
      profil.open = false;
      profil.querySelector('summary')?.focus({ preventScroll: true });
      return;
    }
    if (!layarKecil.matches || root.dataset.sidebar !== 'terbuka') return;
    tampilkan(false);
    tombol.focus({ preventScroll: true });
  });

  document.addEventListener('click', (event) => {
    if (notif?.open && !notif.contains(event.target)) notif.open = false;
    if (profil?.open && !profil.contains(event.target)) profil.open = false;
    if (!layarKecil.matches || root.dataset.sidebar !== 'terbuka') return;
    if (sidebar.contains(event.target) || tombol.contains(event.target)) return;
    if (sidebar.contains(document.activeElement)) tombol.focus({ preventScroll: true });
    tampilkan(false);
  });

  const tombolIsiGps = document.querySelector('[data-isi-otomatis-gps]');
  if (tombolIsiGps) {
    tombolIsiGps.addEventListener('click', () => {
      const form = document.querySelector('.report-entry-form');
      if (!form) return;
      const bacaAngka = (mentah) => Math.max(0, Math.round(Number(String(mentah || '0').replace(/\./g, '').replace(',', '.')) || 0));
      const operasi = bacaAngka(tombolIsiGps.dataset.operasi);
      const ready = Math.max(operasi, bacaAngka(tombolIsiGps.dataset.ready));
      const ritase = bacaAngka(tombolIsiGps.dataset.ritase);
      const volume = bacaAngka(tombolIsiGps.dataset.volume);

      const aturNilai = (nama, nilai, hanyaJikaKosong = false) => {
        const input = form.querySelector(`[name="${nama}"]`);
        if (!input) return;
        if (hanyaJikaKosong && input.value.trim() !== '') return;
        input.value = String(nilai);
        input.classList.add('is-autofilled');
        window.setTimeout(() => input.classList.remove('is-autofilled'), 1200);
      };

      aturNilai('ready', ready);
      aturNilai('operasi', operasi);
      aturNilai('ritase', ritase);
      aturNilai('volume', volume);
      aturNilai('target_operasi', ready, true);
      aturNilai('target_ritase', ritase, true);
      aturNilai('target_volume', volume, true);

      const status = document.querySelector('[data-status-isi-gps]');
      if (status) {
        status.textContent = 'Angka rekap GPS berhasil disalin ke formulir.';
        status.hidden = false;
      }
    });
  }

  const inputCariKartu = document.querySelector('[data-cari-kartu-armada]');
  if (inputCariKartu) {
    const formCari = inputCariKartu.closest('[data-form-cari-armada]');
    const tombolCari = formCari?.querySelector('[data-tombol-cari-armada]');
    const daftarKartu = Array.from(document.querySelectorAll('.fleet-unit-card[data-kata-cari]'));
    const pesanKosong = document.querySelector('[data-kosong-filter-kartu]');
    const saringKartu = () => {
      if (daftarKartu.length === 0) return;
      const kata = inputCariKartu.value.trim().toLowerCase();
      let tampil = 0;
      for (const kartu of daftarKartu) {
        const cocok = !kata || (kartu.dataset.kataCari || '').includes(kata);
        kartu.hidden = !cocok;
        if (cocok) tampil += 1;
      }
      if (pesanKosong) pesanKosong.hidden = tampil > 0;
    };
    inputCariKartu.addEventListener('input', saringKartu);

    if (formCari && tombolCari) {
      tombolCari.addEventListener('click', (event) => {
        if (!formCari.classList.contains('is-expanded')) {
          event.preventDefault();
          formCari.classList.add('is-expanded');
          window.requestAnimationFrame(() => inputCariKartu.focus());
          return;
        }
        if (inputCariKartu.value.trim() === '') {
          event.preventDefault();
          formCari.classList.remove('is-expanded');
          inputCariKartu.blur();
        }
      });

      inputCariKartu.addEventListener('keydown', (event) => {
        if (event.key === 'Escape' && inputCariKartu.value.trim() === '') {
          formCari.classList.remove('is-expanded');
          inputCariKartu.blur();
        }
      });

      document.addEventListener('click', (event) => {
        if (
          formCari.classList.contains('is-expanded') &&
          !formCari.contains(event.target) &&
          inputCariKartu.value.trim() === ''
        ) {
          formCari.classList.remove('is-expanded');
        }
      });
    }
  }
})();
