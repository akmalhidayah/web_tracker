import L from "leaflet";

const dialog = document.getElementById("detail-sesi-armada");
const konten = dialog.querySelector("[data-konten-detail]");
const warnaAwal = "#147554";
const warnaAkhir = "#453985";
const warnaJeda = "#a85d0b";
let tombolPembuka;
let permintaan;
let peta;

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

  konten.innerHTML = html;
  const wadah = konten.querySelector("[data-peta-sesi]");
  if (wadah) {
    try {
      isiPeta(wadah, JSON.parse(konten.querySelector("#data-jejak-sesi").textContent));
    } catch {
      peta?.remove();
      peta = undefined;
      wadah.hidden = true;
      const pesan = konten.querySelector("[data-pesan-peta]");
      pesan.textContent = "Peta jejak GPS gagal dimuat.";
      pesan.hidden = false;
      konten.querySelector(".sesi-detail-legenda").hidden = true;
    }
  }
}

document.querySelector(".fleet-reports").addEventListener("click", (acara) => {
  const tombol = acara.target.closest("[data-detail-sesi]");
  if (tombol && !dialog.open) bukaDetail(tombol);
});
dialog.addEventListener("click", (acara) => {
  if (acara.target === dialog) dialog.close();
});
dialog.addEventListener("close", () => {
  permintaan?.abort();
  peta?.remove();
  peta = undefined;
  konten.replaceChildren();
  tombolPembuka?.focus({ preventScroll: true });
});
