import L from "leaflet";

const dialog = document.getElementById("detail-sesi-armada");
const konten = dialog?.querySelector("[data-konten-detail]");
const warnaAwal = "#147554";
const warnaAkhir = "#453985";
const warnaJeda = "#a85d0b";
let tombolPembuka;
let permintaan;
let peta;
let hentikanPlayback;

function tampilkanPesan(teks) {
  const pesan = document.createElement("p");
  pesan.className = "sesi-detail-pesan";
  pesan.setAttribute("role", "status");
  pesan.textContent = teks;
  konten.replaceChildren(pesan);
}

function isiPeta(wadah, segmen) {
  const semuaTitik = segmen.flat();
  const batas = L.latLngBounds(semuaTitik);
  peta = L.map(wadah, { preferCanvas: true, scrollWheelZoom: false });
  peta.fitBounds(batas, { padding: [24, 24], maxZoom: 16 });

  const statusPeta = konten.querySelector("[data-pesan-peta]");
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
    maxZoom: 19,
  }).on("tileerror", () => { statusPeta.hidden = false; }).addTo(peta);

  function tandai(titik, warna, label, radius = 6) {
    L.circleMarker(titik, { radius, color: "#fff", weight: 2, fillColor: warna, fillOpacity: 1 })
      .bindTooltip(label).addTo(peta);
  }

  for (const bagian of segmen) {
    L.polyline(bagian, { color: warnaAkhir, weight: 4 }).addTo(peta);
  }
  for (let i = 1; i < segmen.length; i += 1) {
    tandai(segmen[i - 1].at(-1), warnaJeda, "GPS terputus setelah titik ini", 9);
    tandai(segmen[i][0], warnaJeda, "GPS kembali tercatat di titik ini", 9);
  }
  if (semuaTitik.length === 1) {
    tandai(semuaTitik[0], warnaAwal, "Titik GPS tercatat");
  } else if (L.latLng(semuaTitik[0]).equals(L.latLng(semuaTitik.at(-1)))) {
    tandai(semuaTitik[0], warnaAwal, "Titik GPS pertama dan terakhir", 10);
    tandai(semuaTitik.at(-1), warnaAkhir, "Titik GPS pertama dan terakhir");
  } else {
    tandai(semuaTitik[0], warnaAwal, "Titik GPS pertama");
    tandai(semuaTitik.at(-1), warnaAkhir, "Titik GPS terakhir");
  }
}

function pasangPlayback(titikWaktu) {
  const panelPlayback = konten.querySelector("[data-playback-sesi]");
  if (!panelPlayback || !peta || !Array.isArray(titikWaktu) || titikWaktu.length < 2) return;

  const tombolToggle = panelPlayback.querySelector("[data-playback-toggle]");
  const slider = panelPlayback.querySelector("[data-playback-slider]");
  const tombolSpeed = panelPlayback.querySelector("[data-playback-speed]");
  const labelWaktu = panelPlayback.querySelector("[data-playback-waktu]");
  const labelKecepatan = panelPlayback.querySelector("[data-playback-kecepatan]");

  const daftarKecepatan = [1, 2, 4];
  let indeksKecepatan = 0;
  let posisiFloat = 0;
  let sedangPutar = false;
  let animId = null;
  let waktuFrameSebelumnya = 0;

  const elemenPin = document.createElement("div");
  elemenPin.className = "pin-playback-inti";
  const markerPlayback = L.marker([titikWaktu[0][0], titikWaktu[0][1]], {
    icon: L.divIcon({
      className: "pin-playback-truk",
      html: elemenPin,
      iconSize: [22, 22],
      iconAnchor: [11, 11],
    }),
    zIndexOffset: 900,
    interactive: false,
  }).addTo(peta);

  function perbaruiTampilan(indeksFloat) {
    const maks = titikWaktu.length - 1;
    const terkunci = Math.max(0, Math.min(maks, indeksFloat));
    const idxBawah = Math.floor(terkunci);
    const idxAtas = Math.min(maks, idxBawah + 1);
    const fraksi = terkunci - idxBawah;

    const a = titikWaktu[idxBawah];
    const b = titikWaktu[idxAtas];
    const lat = a[0] + (b[0] - a[0]) * fraksi;
    const lon = a[1] + (b[1] - a[1]) * fraksi;
    markerPlayback.setLatLng([lat, lon]);

    const idxBulat = Math.round(terkunci);
    const info = titikWaktu[idxBulat];
    slider.value = String(idxBulat);
    labelWaktu.textContent = `Pukul ${info[2]} WITA`;
    labelKecepatan.textContent = `${info[3]} km/j · Titik ${idxBulat + 1}/${titikWaktu.length}`;
  }

  function aturStatusPutar(putar) {
    sedangPutar = putar;
    tombolToggle.setAttribute("aria-pressed", String(putar));
    tombolToggle.textContent = putar ? "⏸ Jeda" : "▶ Putar";
    if (!putar && animId !== null) {
      window.cancelAnimationFrame(animId);
      animId = null;
    }
  }

  function langkahAnimasi(kini) {
    if (!sedangPutar) return;
    const dtDetik = Math.min(0.1, Math.max(0, (kini - waktuFrameSebelumnya) / 1000));
    waktuFrameSebelumnya = kini;
    // Kecepatan dasar ~8 titik/detik (sekitar 12-20 detik untuk satu rute penuh pada 1x).
    const lajuTitikPerDetik = Math.max(4, Math.min(24, titikWaktu.length / 18)) * daftarKecepatan[indeksKecepatan];
    posisiFloat += dtDetik * lajuTitikPerDetik;

    if (posisiFloat >= titikWaktu.length - 1) {
      posisiFloat = titikWaktu.length - 1;
      perbaruiTampilan(posisiFloat);
      aturStatusPutar(false);
      return;
    }
    perbaruiTampilan(posisiFloat);
    animId = window.requestAnimationFrame(langkahAnimasi);
  }

  tombolToggle.addEventListener("click", () => {
    if (sedangPutar) {
      aturStatusPutar(false);
      return;
    }
    if (posisiFloat >= titikWaktu.length - 1) {
      posisiFloat = 0;
      perbaruiTampilan(0);
    }
    aturStatusPutar(true);
    waktuFrameSebelumnya = performance.now();
    animId = window.requestAnimationFrame(langkahAnimasi);
  });

  slider.addEventListener("input", () => {
    posisiFloat = Number(slider.value) || 0;
    perbaruiTampilan(posisiFloat);
  });

  tombolSpeed.addEventListener("click", () => {
    indeksKecepatan = (indeksKecepatan + 1) % daftarKecepatan.length;
    tombolSpeed.textContent = `${daftarKecepatan[indeksKecepatan]}×`;
  });

  perbaruiTampilan(0);
  hentikanPlayback = () => {
    aturStatusPutar(false);
    markerPlayback.remove();
  };
}

async function bukaDetail(tombol) {
  tombolPembuka = tombol;
  const pengendali = new AbortController();
  permintaan = pengendali;
  dialog.showModal();
  tampilkanPesan("Memuat detail sesi…");
  konten.scrollTop = 0;

  let html;
  try {
    const respons = await fetch(tombol.dataset.detailSesi, { signal: pengendali.signal });
    if (!dialog.open || pengendali.signal.aborted) return;
    if (!respons.ok || respons.redirected) {
      tampilkanPesan("Detail sesi tidak tersedia. Tutup panel dan coba lagi.");
      return;
    }
    html = await respons.text();
  } catch {
    if (dialog.open && !pengendali.signal.aborted) {
      tampilkanPesan("Detail sesi gagal dimuat. Tutup panel dan coba lagi.");
    }
    return;
  }
  if (!dialog.open || pengendali.signal.aborted) return;

  hentikanPlayback?.();
  hentikanPlayback = undefined;
  peta?.remove();
  peta = undefined;
  konten.innerHTML = html;
  const wadah = konten.querySelector("[data-peta-sesi]");
  if (wadah) {
    try {
      isiPeta(wadah, JSON.parse(konten.querySelector("#data-jejak-sesi").textContent));
      const skripWaktu = konten.querySelector("#data-titik-waktu-sesi");
      if (skripWaktu) {
        pasangPlayback(JSON.parse(skripWaktu.textContent));
      }
    } catch {
      hentikanPlayback?.();
      hentikanPlayback = undefined;
      peta?.remove();
      peta = undefined;
      wadah.hidden = true;
      const panelPlayback = konten.querySelector("[data-playback-sesi]");
      if (panelPlayback) panelPlayback.hidden = true;
      const pesan = konten.querySelector("[data-pesan-peta]");
      pesan.textContent = "Peta jejak GPS gagal dimuat.";
      pesan.hidden = false;
      konten.querySelector(".sesi-detail-legenda").hidden = true;
    }
  }
}

function bukaDetailAktif(tombol) {
  tombolPembuka = tombol;
  permintaan?.abort();
  hentikanPlayback?.();
  hentikanPlayback = undefined;
  peta?.remove();
  peta = undefined;

  let data;
  try {
    data = JSON.parse(tombol.dataset.detailAktif || "{}");
  } catch {
    data = {};
  }

  dialog.showModal();
  konten.scrollTop = 0;

  const bungkus = document.createElement("div");

  const identitas = document.createElement("div");
  identitas.className = "sesi-detail-identitas";
  const barisAtas = document.createElement("div");
  barisAtas.className = "sesi-detail-badges";
  const lambung = document.createElement("span");
  lambung.className = "sesi-lambung";
  lambung.textContent = data.nomor || "-";
  const statusAktif = document.createElement("span");
  statusAktif.className = "sesi-live-pill";
  statusAktif.textContent = "Sesi Aktif";
  barisAtas.append(lambung, statusAktif);

  const namaSopir = document.createElement("h3");
  namaSopir.textContent = data.pengemudi || "-";
  const namaVendor = document.createElement("p");
  namaVendor.textContent = data.ekspeditur || "";
  identitas.append(barisAtas, namaSopir, namaVendor);

  const ringkasan = document.createElement("dl");
  ringkasan.className = "sesi-detail-ringkasan";
  const tambahItem = (judul, nilai) => {
    const kotak = document.createElement("div");
    const dt = document.createElement("dt");
    dt.textContent = judul;
    const dd = document.createElement("dd");
    dd.textContent = nilai;
    kotak.append(dt, dd);
    ringkasan.append(kotak);
  };
  tambahItem("Mulai", data.mulai || "-");
  tambahItem("Status", "Sedang beroperasi");
  tambahItem("Durasi berjalan", data.durasi || "0 j 00 m");
  tambahItem("Ritase sementara", `${Number(data.ritase) || 0} ret`);
  tambahItem("Estimasi muatan", `${Number(data.muatan) || 0} ton`);

  bungkus.append(identitas, ringkasan);

  if (data.p2h) {
    const p2h = document.createElement("p");
    p2h.className = "sesi-detail-p2h";
    const tebal = document.createElement("strong");
    tebal.textContent = "✓ Pemeriksaan K3 (P2H) terverifikasi. ";
    p2h.append(
      tebal,
      document.createTextNode(
        "Pengemudi telah mengonfirmasi kelayakan rem, ban, lampu, dan terpal sebelum jalan."
      )
    );
    bungkus.append(p2h);
  }

  const infoLive = document.createElement("div");
  infoLive.className = "sesi-detail-live-card";
  const ketLive = document.createElement("p");
  ketLive.textContent =
    "Unit ini sedang menjalankan sesi kerja aktif. Pantau pergerakan GPS, kecepatan, dan posisi terkininya secara langsung di peta Monitoring.";
  infoLive.append(ketLive);
  if (data.urlMonitoring) {
    const tautanPeta = document.createElement("a");
    tautanPeta.className = "button sesi-live-cta";
    tautanPeta.href = data.urlMonitoring;
    tautanPeta.textContent = "Buka Peta Monitoring Live →";
    infoLive.append(tautanPeta);
  }
  bungkus.append(infoLive);

  konten.replaceChildren(bungkus);
}

const wadahLaporan = document.querySelector(".fleet-reports");
if (dialog && konten && wadahLaporan) {
  wadahLaporan.addEventListener("click", (acara) => {
    const tombolSelesai = acara.target.closest("[data-detail-sesi]");
    if (tombolSelesai && !dialog.open) {
      bukaDetail(tombolSelesai);
      return;
    }
    const tombolAktif = acara.target.closest("[data-detail-aktif]");
    if (tombolAktif && !dialog.open) {
      bukaDetailAktif(tombolAktif);
    }
  });
  dialog.addEventListener("click", (acara) => {
    if (acara.target === dialog) dialog.close();
  });
  dialog.addEventListener("close", () => {
    permintaan?.abort();
    hentikanPlayback?.();
    hentikanPlayback = undefined;
    peta?.remove();
    peta = undefined;
    konten.replaceChildren();
    tombolPembuka?.focus({ preventScroll: true });
  });
}
