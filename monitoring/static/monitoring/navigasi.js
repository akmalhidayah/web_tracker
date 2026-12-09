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

  const goMenu = document.querySelector('[data-go-menu]');
  if (goMenu) {
    const goTrigger = goMenu.querySelector('[data-go-trigger]');
    const goForm = goMenu.querySelector('[data-go-form]');
    const tombolSet = Array.from(goMenu.querySelectorAll('[data-go-set]'));
    const kotakLink = goMenu.querySelector('[data-go-link-box]');
    const tombolSalin = goMenu.querySelector('[data-go-copy]');
    const labelSalin = goMenu.querySelector('[data-go-copy-label]');
    let timerSalin = 0;
    let sedangSimpanGo = false;

    const resetLabelSalin = () => {
      if (timerSalin) {
        window.clearTimeout(timerSalin);
        timerSalin = 0;
      }
      tombolSalin?.classList.remove('is-copied');
      if (labelSalin) labelSalin.textContent = 'Salin Link Token';
    };

    const terapkanStatusGo = (aktif, urlToken) => {
      goMenu.classList.toggle('is-active', aktif);
      const statusTeks = aktif ? 'ON' : 'OFF';
      if (goTrigger) {
        goTrigger.setAttribute('aria-label', `Akses Web Darurat (/go/): ${statusTeks}`);
        goTrigger.title = `Akses Web Darurat (/go/) — ${statusTeks}`;
      }
      for (const btn of tombolSet) {
        const dipilih = (btn.dataset.goSet === 'on') === aktif;
        btn.classList.toggle('is-selected', dipilih);
        btn.setAttribute('aria-pressed', String(dipilih));
      }
      if (kotakLink) kotakLink.hidden = !aktif || !urlToken;
      if (tombolSalin) tombolSalin.dataset.urlToken = aktif ? (urlToken || '') : '';
      resetLabelSalin();
    };

    const ubahStatusGo = async (aktifTarget) => {
      if (sedangSimpanGo) return;
      const urlAtur = goMenu.dataset.goUrl || goForm?.getAttribute('action') || '';
      const csrf = goForm?.querySelector('[name="csrfmiddlewaretoken"]')?.value || '';
      if (!urlAtur || !csrf) return;
      sedangSimpanGo = true;
      tombolSet.forEach((btn) => { btn.disabled = true; });
      try {
        const respons = await window.fetch(urlAtur, {
          method: 'POST',
          credentials: 'same-origin',
          headers: {
            Accept: 'application/json',
            'Content-Type': 'application/json',
            'X-CSRFToken': csrf,
          },
          body: JSON.stringify({ aktif: aktifTarget }),
        });
        if (respons.ok && respons.headers.get('content-type')?.includes('application/json')) {
          const data = await respons.json();
          if (data && data.ok) {
            terapkanStatusGo(Boolean(data.aktif), String(data.url_token || ''));
          }
        }
      } catch {
        // Biarkan kondisi visual sebelumnya bila jaringan terputus sementara.
      } finally {
        sedangSimpanGo = false;
        tombolSet.forEach((btn) => { btn.disabled = false; });
      }
    };

    tombolSet.forEach((btn) => {
      btn.addEventListener('click', () => {
        const targetAktif = btn.dataset.goSet === 'on';
        const sedangAktif = goMenu.classList.contains('is-active');
        if (targetAktif === sedangAktif) return;
        ubahStatusGo(targetAktif);
      });
    });

    tombolSalin?.addEventListener('click', async () => {
      const tautan = (tombolSalin.dataset.urlToken || '').trim();
      if (!tautan) return;
      let tersalin = false;
      try {
        if (navigator.clipboard?.writeText) {
          await navigator.clipboard.writeText(tautan);
          tersalin = true;
        }
      } catch {
        tersalin = false;
      }
      if (!tersalin) {
        const area = document.createElement('textarea');
        area.value = tautan;
        area.setAttribute('readonly', '');
        area.style.position = 'fixed';
        area.style.opacity = '0';
        document.body.append(area);
        area.select();
        try {
          tersalin = document.execCommand('copy');
        } catch {
          tersalin = false;
        }
        area.remove();
      }
      if (tersalin) {
        tombolSalin.classList.add('is-copied');
        if (labelSalin) labelSalin.textContent = 'Link Tersalin';
        if (timerSalin) window.clearTimeout(timerSalin);
        timerSalin = window.setTimeout(resetLabelSalin, 1800);
      }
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

  // Filter dinamis Peran -> Ekspeditur pada User Panel
  const pilihPeranUser = document.querySelector('select[name="peran"]');
  if (pilihPeranUser) {
    const formUser = pilihPeranUser.closest('form') || document;
    const barisEkspUser = formUser.querySelector('[name="ekspeditur"]')?.closest('.form-row, .profile-field');
    const segarkanPeran = () => {
      if (barisEkspUser) barisEkspUser.hidden = pilihPeranUser.value === 'admin';
    };
    segarkanPeran();
    pilihPeranUser.addEventListener('change', segarkanPeran);
  }

  // Filter dinamis Ekspeditur -> Pengemudi utama pada form Truk
  const pilihSopirTetap = document.querySelector('select[name="pengemudi_tetap"][data-peta-sopir-ekspeditur]');
  if (pilihSopirTetap) {
    const formTruk = pilihSopirTetap.closest('form') || document;
    const pilihEkspTruk = formTruk.querySelector('select[name="ekspeditur"]');
    let petaSopir = {};
    try {
      petaSopir = JSON.parse(pilihSopirTetap.dataset.petaSopirEkspeditur || '{}') || {};
    } catch {
      petaSopir = {};
    }
    if (pilihEkspTruk) {
      const saringOpsiSopir = () => {
        const ekspId = pilihEkspTruk.value || '';
        for (const opt of pilihSopirTetap.options) {
          if (!opt.value) {
            opt.hidden = false;
            opt.disabled = false;
            continue;
          }
          const cocok = Boolean(ekspId && petaSopir[opt.value] === ekspId);
          opt.hidden = !cocok;
          opt.disabled = !cocok;
          if (!cocok && opt.selected) pilihSopirTetap.value = '';
        }
      };
      saringOpsiSopir();
      pilihEkspTruk.addEventListener('change', saringOpsiSopir);
    }
  }

  // Pemilih nomor lambung modern yang tersaring otomatis per Ekspeditur
  document.querySelectorAll('[data-pemilih-truk]').forEach((picker) => {
    const formInduk = picker.closest('form') || document;
    const pilihEksp = formInduk.querySelector('select[name="ekspeditur"]');
    const terkunci = picker.dataset.ekspediturTerkunci === '1';
    const daftarKartu = Array.from(picker.querySelectorAll('[data-kartu-truk]'));
    const labelHitung = picker.querySelector('[data-hitung-truk]');
    const chipVendor = picker.querySelector('[data-chip-vendor-truk]');
    const dotVendor = picker.querySelector('[data-dot-vendor-truk]');
    const namaVendor = picker.querySelector('[data-nama-vendor-truk]');
    const kontrol = picker.querySelector('[data-kontrol-truk]');
    const inputCari = picker.querySelector('[data-cari-truk-picker]');
    const pesanPilihEksp = picker.querySelector('[data-pesan-pilih-ekspeditur]');
    const pesanKosong = picker.querySelector('[data-pesan-truk-kosong]');
    const grid = picker.querySelector('[data-grid-truk]');
    const btnPilihSemua = picker.querySelector('[data-pilih-semua-truk]');
    const btnReset = picker.querySelector('[data-reset-truk]');

    let petaInfoEksp = {};
    try {
      petaInfoEksp = JSON.parse(pilihEksp?.dataset.petaInfoEkspeditur || '{}') || {};
    } catch {
      petaInfoEksp = {};
    }

    const segarkanPicker = (hapusLuarVendor = false) => {
      const ekspId = terkunci ? (picker.dataset.ekspediturAwal || '') : (pilihEksp?.value || '');
      const kata = (inputCari?.value || '').trim().toLowerCase();
      let jmlMilikVendor = 0;
      let jmlTampil = 0;
      let jmlTerpilih = 0;
      let contohNama = '';
      let contohWarna = '';

      for (const kartu of daftarKartu) {
        const cb = kartu.querySelector('input[type="checkbox"]');
        const cocokVendor = terkunci || (ekspId !== '' && kartu.dataset.ekspediturId === ekspId);
        if (!cocokVendor && hapusLuarVendor && cb) {
          cb.checked = false;
        }
        if (cocokVendor) {
          jmlMilikVendor += 1;
          if (!contohNama) {
            contohNama = kartu.dataset.ekspediturNama || '';
            contohWarna = kartu.dataset.ekspediturWarna || '';
          }
        }
        const cocokCari = !kata || (kartu.dataset.kataCari || '').includes(kata);
        const tampil = cocokVendor && cocokCari;
        kartu.hidden = !tampil;
        if (tampil) jmlTampil += 1;
        const aktifCentang = Boolean(cb?.checked && cocokVendor);
        kartu.classList.toggle('is-selected', aktifCentang);
        if (aktifCentang) jmlTerpilih += 1;
      }

      if (labelHitung) {
        labelHitung.textContent = jmlTerpilih > 0 ? `${jmlTerpilih} unit dipilih` : 'Belum ada unit dipilih';
        labelHitung.classList.toggle('has-selection', jmlTerpilih > 0);
      }

      const infoVendor = (ekspId && petaInfoEksp[ekspId]) || (contohNama ? { nama: contohNama, warna: contohWarna } : null);
      if (chipVendor) {
        chipVendor.hidden = !infoVendor;
        if (infoVendor) {
          if (namaVendor) namaVendor.textContent = infoVendor.nama;
          if (dotVendor) dotVendor.style.background = infoVendor.warna || '#475569';
        }
      }

      const sudahPilihVendor = terkunci || ekspId !== '';
      if (pesanPilihEksp) pesanPilihEksp.hidden = sudahPilihVendor;
      if (kontrol) kontrol.hidden = !sudahPilihVendor || jmlMilikVendor === 0;
      if (grid) grid.hidden = !sudahPilihVendor || jmlTampil === 0;
      if (pesanKosong) pesanKosong.hidden = !sudahPilihVendor || jmlTampil > 0;
    };

    picker.addEventListener('change', (ev) => {
      if (ev.target.matches('input[type="checkbox"]')) segarkanPicker(false);
    });
    inputCari?.addEventListener('input', () => segarkanPicker(false));
    pilihEksp?.addEventListener('change', () => {
      if (inputCari) inputCari.value = '';
      segarkanPicker(true);
    });
    btnPilihSemua?.addEventListener('click', () => {
      for (const kartu of daftarKartu) {
        if (!kartu.hidden) {
          const cb = kartu.querySelector('input[type="checkbox"]');
          if (cb) cb.checked = true;
        }
      }
      segarkanPicker(false);
    });
    btnReset?.addEventListener('click', () => {
      for (const kartu of daftarKartu) {
        const cb = kartu.querySelector('input[type="checkbox"]');
        if (cb) cb.checked = false;
      }
      segarkanPicker(false);
    });

    segarkanPicker(false);
  });

  // Pratinjau instan unggah foto profil pengemudi
  document.querySelectorAll('[data-input-foto-profil]').forEach((wadah) => {
    const inputBerkas = wadah.querySelector('input[type="file"]');
    const pratinjau = wadah.querySelector('[data-pratinjau-foto]');
    const labelNama = wadah.querySelector('[data-nama-berkas-foto]');
    if (!inputBerkas) return;
    inputBerkas.addEventListener('change', () => {
      const berkas = inputBerkas.files?.[0];
      if (!berkas) return;
      if (labelNama) labelNama.textContent = berkas.name;
      if (pratinjau && berkas.type.startsWith('image/')) {
        const img = document.createElement('img');
        img.src = URL.createObjectURL(berkas);
        img.alt = '';
        img.width = 68;
        img.height = 68;
        img.addEventListener('load', () => URL.revokeObjectURL(img.src), { once: true });
        pratinjau.replaceChildren(img);
      }
    });
  });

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
      if (goMenu && layarKecil.matches) goMenu.open = false;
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

  goMenu?.addEventListener('toggle', () => {
    if (!goMenu.open) return;
    if (notif) notif.open = false;
    if (profil) profil.open = false;
  });
  notif?.addEventListener('toggle', () => {
    if (!notif.open) return;
    if (profil) profil.open = false;
    if (goMenu) goMenu.open = false;
  });
  profil?.addEventListener('toggle', () => {
    if (!profil.open) return;
    if (notif) notif.open = false;
    if (goMenu) goMenu.open = false;
  });

  document.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape') return;
    if (goMenu?.open) {
      goMenu.open = false;
      goMenu.querySelector('summary')?.focus({ preventScroll: true });
      return;
    }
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
    if (goMenu?.open && !goMenu.contains(event.target)) goMenu.open = false;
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
