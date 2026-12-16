import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { Boxes, Calendar, ChevronDown, ChevronRight, ChevronUp, LocateFixed, Maximize, Minimize, PanelRightClose, PanelRightOpen, Route, Search, TriangleAlert, Truck, X } from "lucide-react";
import L from "leaflet";
import "leaflet/dist/leaflet.css";

import { buatLintasan, gerakkanTruk } from "./gerak_armada.js";
import { buatPetaRingkas } from "./peta_ringkas.js";

const STATUS = {
  kosong: "Kosong",
  muat: "Muat",
  bermuatan: "Bermuatan",
  bongkar: "Bongkar",
  terlambat: "Data terlambat",
  selesai: "Sesi selesai",
  "tanpa-data": "Belum ada posisi",
};
const ZONA_WITA = "Asia/Makassar";
const JAM_WITA = new Intl.DateTimeFormat("id-ID", {
  timeZone: ZONA_WITA,
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});
const TANGGAL_SINGKAT_WITA = new Intl.DateTimeFormat("id-ID", {
  timeZone: ZONA_WITA,
  day: "numeric",
  month: "short",
});
const ISO_TANGGAL_WITA = new Intl.DateTimeFormat("en-CA", {
  timeZone: ZONA_WITA,
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
});
const HARI_KALENDER = new Intl.DateTimeFormat("id-ID", { weekday: "short", timeZone: "UTC" });
const TANGGAL_KALENDER = new Intl.DateTimeFormat("id-ID", { dateStyle: "full", timeZone: "UTC" });
const TANGGAL_WITA = new Intl.DateTimeFormat("id-ID", { dateStyle: "full", timeZone: ZONA_WITA });
const JAM_LENGKAP_WITA = new Intl.DateTimeFormat("id-ID", {
  hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false, timeZone: ZONA_WITA,
});
const MILIDETIK_PER_HARI = 86_400_000;
const BATAS_TERLAMBAT_MENIT = 10;
const KUERI_KURANGI_GERAK = "(prefers-reduced-motion: reduce)";
const normalisasi = (teks) => teks.trim().toUpperCase().replace(/[\s-]/g, "");

function formatWaktuRingkas(isoWaktu, hariIni) {
  if (!isoWaktu) return null;
  const tgl = new Date(isoWaktu);
  if (Number.isNaN(tgl.getTime())) return null;
  const jam = JAM_WITA.format(tgl);
  if (hariIni && ISO_TANGGAL_WITA.format(tgl) !== hariIni) {
    return `${TANGGAL_SINGKAT_WITA.format(tgl)} · ${jam}`;
  }
  return `${jam} WITA`;
}

function formatRentangSesi(mulaiIso, selesaiIso, hariIni) {
  if (!selesaiIso) return formatWaktuRingkas(mulaiIso, hariIni);
  const akhir = new Date(selesaiIso);
  if (Number.isNaN(akhir.getTime())) return null;
  if (!mulaiIso) return formatWaktuRingkas(selesaiIso, hariIni);
  const awal = new Date(mulaiIso);
  if (Number.isNaN(awal.getTime())) return formatWaktuRingkas(selesaiIso, hariIni);
  const jamAwal = JAM_WITA.format(awal);
  const jamAkhir = JAM_WITA.format(akhir);
  if (hariIni && ISO_TANGGAL_WITA.format(akhir) !== hariIni) {
    return `${TANGGAL_SINGKAT_WITA.format(akhir)} · ${jamAwal}–${jamAkhir}`;
  }
  return `${jamAwal}–${jamAkhir} WITA`;
}

function prioritasUrutArmada(unit) {
  if (unit.kendala) return -1;
  if (unit.status === "terlambat") return 0;
  if (unit.sesiAktif) return 1;
  if (unit.status === "selesai") return 2;
  return 3;
}

function kendalaBersifatInfo(kode) {
  return kode === "issue_queue" || kode === "driver_rest";
}

function gayaEkspeditur(ekspeditur) {
  const warna = ekspeditur.warna ?? "#475569";
  return { "--vendor-ink": warna, "--vendor-tint": `${warna}18` };
}

function RingkasanArmada({ truk, operasional }) {
  if (!operasional) {
    const tepatWaktuSim = truk.filter((unit) => unit.posisi && unit.status !== "terlambat");
    const perjalananSim = tepatWaktuSim.filter(({ tahap }) => tahap === "kosong" || tahap === "bermuatan");
    const metrikSim = [
      { label: "Armada aktif", nilai: `${truk.length}`, ikon: Truck, warna: "jingga" },
      { label: "Dalam perjalanan", nilai: `${perjalananSim.length}`, ikon: Route, warna: "ungu" },
      { label: "Muat atau bongkar", nilai: `${tepatWaktuSim.length - perjalananSim.length}`, ikon: Boxes, warna: "toska" },
      { label: "Data terlambat", nilai: `${truk.filter((unit) => unit.status === "terlambat").length}`, ikon: TriangleAlert, warna: "merah-muda" },
    ];
    return (
      <dl className="metrics monitor-metrics" aria-label="Ringkasan seluruh armada simulasi">
        {metrikSim.map(({ label, nilai, ikon: Ikon, warna }) => (
          <div className={`metric monitor-metric monitor-metric-${warna}`} key={label}>
            <dt><span className="tile-icon"><Ikon size={19} aria-hidden="true" /></span>{label}</dt>
            <dd>{nilai} <small>unit</small></dd>
          </div>
        ))}
      </dl>
    );
  }

  const aktif = truk.filter((unit) => unit.sesiAktif);
  const tepatWaktu = aktif.filter((unit) => unit.posisi && unit.status !== "terlambat");
  const perjalanan = tepatWaktu.filter(({ tahap }) => tahap === "kosong" || tahap === "bermuatan");
  const muatBongkar = tepatWaktu.filter(({ tahap }) => tahap === "muat" || tahap === "bongkar");
  const terlambat = aktif.filter((unit) => unit.status === "terlambat");
  const metrik = [
    { label: "Armada beroperasi", nilai: `${aktif.length} / ${truk.length}`, ikon: Truck, warna: "jingga" },
    { label: "Dalam perjalanan", nilai: `${perjalanan.length}`, ikon: Route, warna: "ungu" },
    { label: "Muat atau bongkar", nilai: `${muatBongkar.length}`, ikon: Boxes, warna: "toska" },
    { label: "Data terlambat", nilai: `${terlambat.length}`, ikon: TriangleAlert, warna: "merah-muda" },
  ];
  return (
    <dl className="metrics monitor-metrics" aria-label="Ringkasan seluruh armada operasional">
      {metrik.map(({ label, nilai, ikon: Ikon, warna }) => (
        <div className={`metric monitor-metric monitor-metric-${warna}`} key={label}>
          <dt><span className="tile-icon"><Ikon size={19} aria-hidden="true" /></span>{label}</dt>
          <dd>{nilai} <small>unit</small></dd>
        </div>
      ))}
    </dl>
  );
}

function StatusWaktuCuacaPeta({ operasional, sedangLive, tanggal, cuaca }) {
  const [sekarang, aturSekarang] = useState(() => new Date());

  useEffect(() => {
    const interval = window.setInterval(() => aturSekarang(new Date()), 1000);
    return () => window.clearInterval(interval);
  }, []);

  const adaCuaca = Boolean(cuaca?.tersedia && cuaca.muat && cuaca.bongkar);

  return (
    <div className="map-status-stack">
      <div className="map-status-top">
        {operasional && sedangLive ? (
          <span className="map-live-pill" title="Pemantauan posisi langsung aktif">
            <span className="map-live-dot" aria-hidden="true" />
            LIVE
          </span>
        ) : (
          <span className="map-history-pill">
            {sedangLive ? "SIMULASI" : `RIWAYAT · ${TANGGAL_SINGKAT_WITA.format(new Date(`${tanggal}T00:00:00Z`))}`}
          </span>
        )}
        <h2 className="map-clock">
          <time dateTime={sekarang.toISOString()}>{TANGGAL_WITA.format(sekarang)}</time>
        </h2>
      </div>
      <div className="map-status-meta">
        <time className="map-clock-time" dateTime={sekarang.toISOString()}>
          {JAM_LENGKAP_WITA.format(sekarang)} WITA
        </time>
        {adaCuaca && <span className="map-meta-sep" aria-hidden="true">·</span>}
        <LencanaCuacaRute cuaca={cuaca} />
      </div>
    </div>
  );
}

function IkonCuacaMini({ kategori }) {
  if (kategori === "cerah") {
    return (
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden="true">
        <circle cx="12" cy="12" r="5.2" fill="#fbbf24" />
        <path d="M12 2.5v2.3M12 19.2v2.3M4.9 4.9l1.6 1.6M17.5 17.5l1.6 1.6M2.5 12h2.3M19.2 12h2.3M4.9 19.1l1.6-1.6M17.5 6.5l1.6-1.6" stroke="#f59e0b" strokeWidth="2" strokeLinecap="round" />
      </svg>
    );
  }
  if (kategori === "petir") {
    return (
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden="true">
        <path d="M7.2 15.5h9.8a3.6 3.6 0 0 0 .4-7.2A5.2 5.2 0 0 0 7.3 7a4.1 4.1 0 0 0-.1 8.5Z" fill="#94a3b8" />
        <path d="m12.6 12.5-2.1 3.8h2.2l-1.1 3.7 3.5-4.7h-2.2l1.2-2.8Z" fill="#f59e0b" />
      </svg>
    );
  }
  if (kategori === "hujan" || kategori === "hujan_lebat" || kategori === "gerimis") {
    return (
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden="true">
        <circle cx="8" cy="7.5" r="3.4" fill="#fbbf24" />
        <path d="M7.6 16h9.6a3.4 3.4 0 0 0 .3-6.8A4.8 4.8 0 0 0 8.2 8a3.8 3.8 0 0 0-.6 8Z" fill="#cbd5e1" />
        <path d="m8.8 18.2-1 2.2M12.4 18.2l-1 2.2M16 18.2l-1 2.2" stroke="#38bdf8" strokeWidth="1.9" strokeLinecap="round" />
      </svg>
    );
  }
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <circle cx="8.2" cy="8.5" r="3.6" fill="#fbbf24" />
      <path d="M7.8 17.5h9.6a3.5 3.5 0 0 0 .3-7A5 5 0 0 0 8.3 9.2a3.9 3.9 0 0 0-.5 8.3Z" fill="#cbd5e1" />
    </svg>
  );
}

function LencanaCuacaRute({ cuaca }) {
  const menuRef = useRef(null);

  useEffect(() => {
    const tutupLuar = (event) => {
      if (menuRef.current?.open && !menuRef.current.contains(event.target)) {
        menuRef.current.open = false;
      }
    };
    const tutupEsc = (event) => {
      if (event.key === "Escape" && menuRef.current?.open) {
        menuRef.current.open = false;
      }
    };
    document.addEventListener("click", tutupLuar);
    document.addEventListener("keydown", tutupEsc);
    return () => {
      document.removeEventListener("click", tutupLuar);
      document.removeEventListener("keydown", tutupEsc);
    };
  }, []);

  if (!cuaca?.tersedia || !cuaca.muat || !cuaca.bongkar) return null;
  const { muat, bongkar, tingkat = "normal", pesan_k3: pesanK3, diperbarui } = cuaca;
  const kategoriUtama =
    tingkat === "bahaya" || muat.kategori.includes("hujan") || muat.kategori === "gerimis" || muat.kategori === "petir"
      ? muat.kategori
      : bongkar.kategori.includes("hujan") || bongkar.kategori === "gerimis" || bongkar.kategori === "petir"
        ? bongkar.kategori
        : muat.kategori;

  return (
    <details className="map-weather-menu" ref={menuRef}>
      <summary
        className={`map-weather-pill is-${tingkat}`}
        title="Lihat rincian cuaca koridor Tambang Tonasa & Dermaga Biringkassi"
      >
        <IkonCuacaMini kategori={kategoriUtama} />
        <span>Tambang {muat.suhu_c}° · Dermaga {bongkar.suhu_c}°</span>
      </summary>
      <div className="map-weather-popover" role="region" aria-label="Cuaca koridor rute hauling">
        <div className="map-weather-head">
          <strong>Cuaca Koridor Rute</strong>
          {diperbarui && <small>{diperbarui}</small>}
        </div>
        <div className="map-weather-grid">
          <div className="map-weather-point">
            <span className="map-weather-tag">Area Muat</span>
            <strong>{muat.nama}</strong>
            <span className="map-weather-temp">{muat.suhu_c}°C · {muat.kondisi}</span>
            <small>Peluang hujan {muat.peluang_hujan}% · Angin {muat.angin_kmh} km/j</small>
          </div>
          <div className="map-weather-point">
            <span className="map-weather-tag">Area Bongkar</span>
            <strong>{bongkar.nama}</strong>
            <span className="map-weather-temp">{bongkar.suhu_c}°C · {bongkar.kondisi}</span>
            <small>Peluang hujan {bongkar.peluang_hujan}% · Angin {bongkar.angin_kmh} km/j</small>
          </div>
        </div>
        {pesanK3 && (
          <p className={`map-weather-k3 is-${tingkat}`}>{pesanK3}</p>
        )}
      </div>
    </details>
  );
}

function KalenderPeta({ tanggal, tanggalPeta, hariIni, pilihTanggal, operasional, kalenderTerbuka, cuaca, children }) {
  const terpilih = new Date(tanggal);
  const geser = (hari) => new Date(terpilih.getTime() + hari * MILIDETIK_PER_HARI);
  const awal = (terpilih.getUTCDay() + 6) % 7;
  const pekan = Array.from({ length: 7 }, (_, indeks) => geser(indeks - awal));
  const iso = (hari) => hari.toISOString().slice(0, 10);
  const sedangLive = tanggal === tanggalPeta;
  const tampilkanPekan = kalenderTerbuka || !sedangLive;

  return (
    <div className="map-calendar">
      <div className="map-calendar-heading">
        <StatusWaktuCuacaPeta
          operasional={operasional}
          sedangLive={sedangLive}
          tanggal={tanggal}
          cuaca={cuaca}
        />
        {children}
      </div>
      {tampilkanPekan && (
        <div className="map-week-days" role="group" aria-label="Tanggal data peta">
          {pekan.map((hari) => {
            const nilai = iso(hari);
            const punyaPosisi = nilai === tanggalPeta;
            const label = TANGGAL_KALENDER.format(hari);

            return (
              <button
                className="map-day" type="button" key={nilai} disabled={nilai > hariIni}
                aria-label={punyaPosisi ? `${label}, ${operasional ? "data posisi tersedia" : "data simulasi tersedia"}` : label}
                aria-pressed={nilai === tanggal} aria-current={nilai === hariIni ? "date" : undefined}
                onClick={() => pilihTanggal(nilai)}
              >
                <span>{HARI_KALENDER.format(hari)}</span>
                <time dateTime={nilai}>{hari.getUTCDate()}</time>
                {punyaPosisi && <span className="map-day-dot" aria-hidden="true" />}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}

function buatLabel(teks, kelas) {
  const label = document.createElement("span");
  label.textContent = teks;
  if (kelas) label.className = kelas;
  return label;
}

function buatLabelLokasi(nama, jenis) {
  const label = document.createElement("div");
  label.className = `isi-label-lokasi tone-${jenis}`;
  const barisAtas = document.createElement("div");
  barisAtas.className = "baris-jenis-lokasi";
  const badge = buatLabel("0 unit", "antrean-lokasi");
  barisAtas.append(buatLabel(STATUS[jenis], "jenis-lokasi"), badge);
  label.append(
    barisAtas,
    buatLabel(nama.replace(/^(Muat|Bongkar)\s*·\s*/, ""), "nama-lokasi"),
  );
  return { elemen: label, badge };
}

function titikDalamPoligon(posisi, poligon) {
  if (!Array.isArray(posisi) || !Array.isArray(poligon) || poligon.length < 3) return false;
  const [lat, lon] = posisi;
  let diDalam = false;
  for (let i = 0, j = poligon.length - 1; i < poligon.length; j = i++) {
    const [yi, xi] = poligon[i];
    const [yj, xj] = poligon[j];
    if ((yi > lat) !== (yj > lat)) {
      const batasX = ((xj - xi) * (lat - yi)) / (yj - yi) + xi;
      if (lon < batasX) diDalam = !diDalam;
    }
  }
  return diDalam;
}

function LegendaPeta({ ekspeditur, truk }) {
  const [terbuka, setTerbuka] = useState(() => {
    try {
      const simpanan = window.localStorage.getItem("tracker-tonasa.legenda-peta");
      if (simpanan === "tertutup") return false;
      if (simpanan === "terbuka") return true;
    } catch {
      /* Gunakan bawaan menurut ukuran layar. */
    }
    return !window.matchMedia("(max-width: 680px)").matches;
  });

  const ubahTerbuka = () => {
    setTerbuka((lama) => {
      const baru = !lama;
      try {
        window.localStorage.setItem("tracker-tonasa.legenda-peta", baru ? "terbuka" : "tertutup");
      } catch {
        /* Abaikan bila penyimpanan dibatasi browser. */
      }
      return baru;
    });
  };

  const ringkasanVendor = useMemo(() => {
    const peta = {};
    for (const unit of truk) {
      const entri = (peta[unit.ekspeditur] ??= { aktif: 0, total: 0 });
      entri.total += 1;
      if (unit.sesiAktif) entri.aktif += 1;
    }
    return peta;
  }, [truk]);

  return (
    <aside className={`map-legend${terbuka ? "" : " is-collapsed"}`} aria-label="Legenda peta">
      <button
        type="button"
        className="map-legend-toggle"
        aria-expanded={terbuka}
        onClick={ubahTerbuka}
        title={terbuka ? "Ciutkan legenda peta" : "Tampilkan legenda peta"}
      >
        <span>Legenda peta</span>
        {terbuka ? <ChevronDown size={15} aria-hidden="true" /> : <ChevronUp size={15} aria-hidden="true" />}
      </button>
      {terbuka && (
        <div className="map-legend-body">
          <div className="legend-group">
            <h3>Ekspeditur</h3>
            <ul className="legend" aria-label="Warna ikon truk dan jumlah aktif per ekspeditur">
              {ekspeditur.map((vendor) => {
                const hitung = ringkasanVendor[vendor.id];
                const aktif = hitung ? hitung.aktif : (vendor.aktif ?? 0);
                const total = hitung ? hitung.total : (vendor.total ?? 0);
                return (
                  <li
                    key={vendor.id}
                    style={gayaEkspeditur(vendor)}
                    title={`${vendor.nama}: ${aktif} aktif dari ${total} armada`}
                  >
                    <Truck size={14} className="legend-truck" aria-hidden="true" />
                    <span className="legend-vendor-label">{vendor.singkat}</span>
                    <span className="legend-count">({aktif}/{total})</span>
                  </li>
                );
              })}
            </ul>
          </div>
          <div className="legend-group">
            <h3>Status truk</h3>
            <ul className="legend" aria-label="Warna titik status">
              {Object.entries(STATUS).map(([id, label]) => (
                <li key={id} title={id === "terlambat" ? "Data lebih dari 10 menit" : undefined}>
                  <span className={`status-dot tone-${id}`} />{label}
                </li>
              ))}
            </ul>
          </div>
        </div>
      )}
    </aside>
  );
}

function PetaArmada({ data, semuaTruk, ekspeditur, truk, terpilih, pilihTruk, modeWallboard, ubahWallboard, hariIni, cuaca }) {
  const operasional = data.mode === "operasional";
  const tanggalPeta = data.waktu.slice(0, 10);
  const [tanggal, pilihTanggal] = useState(tanggalPeta);
  const tanggalPetaSebelumnya = useRef(tanggalPeta);
  const adaPosisi = tanggal === tanggalPeta;
  const wadah = useRef(null);
  const panel = useRef(null);
  const tombolLayarPenuh = useRef(null);
  const elemen = useRef(null);
  const peta = useRef(null);
  const geometriAwal = useRef({ rute: data.rute, cabangRute: data.cabangRute ?? [], area: data.area });
  const trukTerbaruRef = useRef(truk);
  trukTerbaruRef.current = truk;
  const pilihTrukRef = useRef(pilihTruk);
  pilihTrukRef.current = pilihTruk;
  const terpilihRef = useRef(terpilih);
  terpilihRef.current = terpilih;
  const nomorTerpilihSebelumnya = useRef(null);
  const sudahAutoFitNyata = useRef(false);
  const marker = useRef(new Map());
  const badgeAreaRef = useRef([]);
  const trukBerjalan = useRef([]);
  const waktuGerak = useRef({ detik: 0 });
  const lintasan = useMemo(() => buatLintasan(data.rute), [data.rute]);
  const [gayaPeta, setGayaPeta] = useState(() => {
    try {
      const simpanan = window.localStorage.getItem("tracker-tonasa.gaya-peta");
      if (simpanan === "jalan" || simpanan === "satelit" || simpanan === "ringkas") return simpanan;
    } catch {
      /* Gunakan peta ringkas sebagai bawaan. */
    }
    return "ringkas";
  });
  const gayaPetaAwalRef = useRef(gayaPeta);
  const [kalenderTerbuka, setKalenderTerbuka] = useState(false);
  const [ringkasGagal, setRingkasGagal] = useState(false);
  const [petaDasarTidakLengkap, setPetaDasarTidakLengkap] = useState(false);
  const [kurangiGerak, setKurangiGerak] = useState(() => window.matchMedia(KUERI_KURANGI_GERAK).matches);
  const [layarPenuh, setLayarPenuh] = useState(null);

  const pilihGayaPeta = (modeBaru) => {
    setGayaPeta(modeBaru);
    peta.current?.aturGayaPeta(modeBaru);
    try {
      window.localStorage.setItem("tracker-tonasa.gaya-peta", modeBaru);
    } catch {
      /* Abaikan jika penyimpanan dibatasi browser. */
    }
  };

  useEffect(() => {
    if (tanggalPetaSebelumnya.current !== tanggalPeta) {
      const sedangIkutPeta = tanggal === tanggalPetaSebelumnya.current;
      tanggalPetaSebelumnya.current = tanggalPeta;
      if (sedangIkutPeta) pilihTanggal(tanggalPeta);
    }
  }, [tanggal, tanggalPeta]);

  useEffect(() => {
    const sinkronkanLayarPenuh = () => {
      if (document.fullscreenElement === panel.current) setLayarPenuh("native");
      else setLayarPenuh((mode) => mode === "native" ? null : mode);
    };
    document.addEventListener("fullscreenchange", sinkronkanLayarPenuh);
    return () => document.removeEventListener("fullscreenchange", sinkronkanLayarPenuh);
  }, []);

  useLayoutEffect(() => {
    if (!layarPenuh) wadah.current.style.minHeight = "";
    if (layarPenuh !== "jendela") return;

    // Saat fullscreen native tidak tersedia, batasi interaksi ke panel yang memenuhi jendela.
    const luarPeta = [];
    for (let node = panel.current; node !== document.body; node = node.parentElement) {
      for (const saudara of node.parentElement.children) {
        if (saudara !== node && !saudara.hasAttribute("inert")) {
          saudara.setAttribute("inert", "");
          luarPeta.push(saudara);
        }
      }
    }
    const root = document.documentElement;
    const overflow = root.style.overflow;
    root.style.overflow = "hidden";
    tombolLayarPenuh.current.focus({ preventScroll: true });
    const keluar = (event) => {
      if (event.key === "Escape") setLayarPenuh(null);
    };
    document.addEventListener("keydown", keluar);
    return () => {
      document.removeEventListener("keydown", keluar);
      luarPeta.forEach((node) => node.removeAttribute("inert"));
      root.style.overflow = overflow;
      tombolLayarPenuh.current?.focus({ preventScroll: true });
    };
  }, [layarPenuh]);

  async function ubahLayarPenuh() {
    if (layarPenuh === "jendela") {
      setLayarPenuh(null);
      return;
    }
    if (document.fullscreenElement === panel.current) {
      await document.exitFullscreen().catch(() => {});
      return;
    }
    const panelPeta = panel.current;
    wadah.current.style.minHeight = `${panelPeta.offsetHeight}px`;
    if (document.fullscreenEnabled && panelPeta.requestFullscreen) {
      try {
        await panelPeta.requestFullscreen();
        return;
      } catch { /* Gunakan seluruh jendela browser sebagai cadangan. */ }
    }
    if (panel.current === panelPeta) setLayarPenuh("jendela");
  }

  useEffect(() => {
    const preferensi = window.matchMedia(KUERI_KURANGI_GERAK);
    const ikutiPreferensi = (event) => setKurangiGerak(event.matches);
    preferensi.addEventListener("change", ikutiPreferensi);
    return () => preferensi.removeEventListener("change", ikutiPreferensi);
  }, []);

  useEffect(() => {
    const { rute, cabangRute, area } = geometriAwal.current;
    const semuaJalur = [rute, ...cabangRute];
    const map = L.map(elemen.current, {
      zoomControl: false,
      scrollWheelZoom: false,
      zoomSnap: 0.5,
    });
    const lihatRute = () => {
      const batas = L.latLngBounds(rute);
      cabangRute.forEach((cabang) => cabang.forEach((titik) => batas.extend(titik)));
      area.forEach(({ posisi, poligon }) => {
        batas.extend(posisi);
        if (Array.isArray(poligon)) poligon.forEach((titik) => batas.extend(titik));
      });
      trukTerbaruRef.current.forEach((unit) => {
        if (unit.nyata && unit.tampilAktif && unit.posisi) batas.extend(unit.posisi);
      });
      map.fitBounds(batas, { padding: [60, 66], maxZoom: 16, animate: false });
    };
    lihatRute();

    const standar = L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19,
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors · <a href="https://www.openstreetmap.org/fixthemap">Koreksi peta</a>',
    });
    const satelit = L.tileLayer("https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}", {
      maxNativeZoom: 18,
      maxZoom: 19,
      attribution: "Citra satelit &copy; Esri, Maxar, Earthstar Geographics",
    });
    const kontrol = new AbortController();
    let layerAktif;
    let ringkas;
    let modeGaya = gayaPetaAwalRef.current;
    const pasang = (layer) => {
      if (layerAktif === layer) return;
      layerAktif?.remove();
      layerAktif = layer;
      setPetaDasarTidakLengkap(false);
      layer.addTo(map);
    };
    const aturGayaPeta = (mode) => {
      modeGaya = mode;
      if (mode === "satelit") pasang(satelit);
      else if (mode === "jalan") pasang(standar);
      else if (ringkas) pasang(ringkas);
      else pasang(standar);
    };
    const gunakanCadangan = () => {
      setRingkasGagal(true);
      if (modeGaya === "ringkas") {
        setGayaPeta("jalan");
        aturGayaPeta("jalan");
      }
    };
    const pantauTile = (layer, cadangan) => {
      let gagal = false;
      let pernahBerhasil = false;
      layer.on("loading", () => { gagal = false; });
      layer.on("tileerror", () => { gagal = true; });
      layer.on("tileload", () => { pernahBerhasil = true; });
      layer.on("load", () => {
        if (layerAktif !== layer) return;
        if (gagal && !pernahBerhasil && cadangan) {
          queueMicrotask(() => {
            if (!kontrol.signal.aborted && layerAktif === layer) cadangan();
          });
        } else {
          setPetaDasarTidakLengkap(gagal);
        }
      });
    };
    pantauTile(standar);
    pantauTile(satelit, () => {
      setGayaPeta("jalan");
      aturGayaPeta("jalan");
    });
    if (modeGaya === "satelit") pasang(satelit);
    else if (modeGaya === "jalan") pasang(standar);
    const batasWaktu = window.setTimeout(() => {
      kontrol.abort();
      gunakanCadangan();
    }, 4500);
    buatPetaRingkas(kontrol.signal).then((layer) => {
      if (kontrol.signal.aborted) return;
      ringkas = layer;
      pantauTile(ringkas, gunakanCadangan);
      if (modeGaya === "ringkas") pasang(ringkas);
    }).catch(() => {
      if (!kontrol.signal.aborted) gunakanCadangan();
    }).finally(() => window.clearTimeout(batasWaktu));

    map.attributionControl.setPrefix(false);
    L.control.zoom({ position: "topleft", zoomInTitle: "Perbesar", zoomOutTitle: "Perkecil" }).addTo(map);
    const gambarRute = { interactive: false, lineCap: "round", lineJoin: "round" };
    semuaJalur.forEach((jalur) => L.polyline(jalur, { ...gambarRute, color: "#314359", weight: 11, opacity: 0.14 }).addTo(map));
    semuaJalur.forEach((jalur) => L.polyline(jalur, { ...gambarRute, color: "#fff", weight: 8, opacity: 1 }).addTo(map));
    semuaJalur.forEach((jalur) => L.polyline(jalur, { ...gambarRute, color: "#24477b", weight: 4.5, opacity: 1 }).addTo(map));

    const daftarBadgeArea = [];
    area.forEach(({ nama, jenis, posisi, poligon }) => {
      const muat = jenis === "muat";
      if (Array.isArray(poligon) && poligon.length >= 3) {
        const warnaZona = muat ? "#0d7a50" : "#6d35a3";
        L.polygon(poligon, {
          interactive: false,
          color: warnaZona,
          weight: 2,
          dashArray: "5 4",
          fillColor: warnaZona,
          fillOpacity: 0.14,
        }).addTo(map);
      }
      const ikon = L.divIcon({
        className: `pin-lokasi tone-${jenis}`,
        html: buatLabel("", "simbol-lokasi"),
        iconSize: [26, 26],
        iconAnchor: [13, 26],
      });
      const { elemen: labelLokasi, badge } = buatLabelLokasi(nama, jenis);
      daftarBadgeArea.push({ jenis, poligon, badge });
      L.marker(posisi, { icon: ikon, interactive: false, keyboard: false, zIndexOffset: 150 })
        .bindTooltip(labelLokasi, {
          permanent: true,
          direction: muat ? "top" : "bottom",
          offset: muat ? [0, -25] : [0, 12],
          className: "label-lokasi",
        })
        .addTo(map);
    });
    badgeAreaRef.current = daftarBadgeArea;

    const layerJejak = L.layerGroup().addTo(map);
    const layerTruk = L.layerGroup().addTo(map);
    peta.current = { map, lihatRute, layerTruk, layerJejak, aturGayaPeta };
    const observer = new ResizeObserver(() => map.invalidateSize({ debounceMoveend: true }));
    observer.observe(elemen.current);
    return () => {
      marker.current.forEach((info) => {
        if (info.animId) window.cancelAnimationFrame(info.animId);
      });
      marker.current.clear();
      peta.current = null;
      observer.disconnect();
      window.clearTimeout(batasWaktu);
      kontrol.abort();
      map.remove();
    };
  }, []);

  useEffect(() => {
    if (!peta.current) return;
    const { layerTruk } = peta.current;
    trukBerjalan.current = [];
    const { detik } = waktuGerak.current;
    const nomorAktif = new Set();
    const hariIni = data.hariIni ?? tanggalPeta;
    const hitungArahDerajat = ([lat1, lon1], [lat2, lon2]) => {
      const rad = Math.PI / 180;
      const p1 = lat1 * rad;
      const p2 = lat2 * rad;
      const dLon = (lon2 - lon1) * rad;
      const y = Math.sin(dLon) * Math.cos(p2);
      const x = Math.cos(p1) * Math.sin(p2) - Math.sin(p1) * Math.cos(p2) * Math.cos(dLon);
      return ((Math.atan2(y, x) * 180 / Math.PI) + 360) % 360;
    };
    const areaMuatPosisi = geometriAwal.current.area.find((a) => a.jenis === "muat")?.posisi;
    const areaBongkarPosisi = geometriAwal.current.area.find((a) => a.jenis === "bongkar")?.posisi;

    truk.forEach((unit) => {
      const sedangDiaudit = unit.status === "selesai" && terpilih?.nomor === unit.nomor;
      if (!unit.posisi || (!unit.tampilAktif && !sedangDiaudit)) return;
      const vendor = ekspeditur[unit.ekspeditur];
      if (!vendor) return;
      nomorAktif.add(unit.nomor);

      const nyata = Boolean(unit.nyata);
      const arah = !nyata ? (unit.status === "bermuatan" ? 1 : unit.status === "kosong" ? -1 : 0) : 0;
      const bergerak = Boolean(arah && lintasan.panjang);
      const jarakAwal = bergerak ? lintasan.jarakTerdekat(unit.posisi) : 0;
      const ada = marker.current.get(unit.nomor);

      let arahDerajat = null;
      let posisi = unit.posisi;
      let hadapKiri = false;
      if (bergerak) {
        const gerak = lintasan.posisiBergerak(jarakAwal, arah, detik);
        posisi = gerak.posisi;
        hadapKiri = gerak.hadapKiri;
        arahDerajat = gerak.arahDerajat;
      } else if (!sedangDiaudit) {
        if (typeof unit.arah === "number" && Number.isFinite(unit.arah) && unit.arah > 0) {
          arahDerajat = ((unit.arah % 360) + 360) % 360;
        } else if (ada) {
          const awalPin = ada.titik.getLatLng();
          if (awalPin.distanceTo(L.latLng(posisi)) >= 1.5) {
            arahDerajat = hitungArahDerajat([awalPin.lat, awalPin.lng], posisi);
          } else if (ada.arahTerakhir != null) {
            arahDerajat = ada.arahTerakhir;
          }
        }
        if (arahDerajat == null) {
          const tujuanKoridor = unit.status === "bermuatan" || unit.status === "bongkar"
            ? areaBongkarPosisi
            : areaMuatPosisi;
          if (tujuanKoridor && L.latLng(posisi).distanceTo(L.latLng(tujuanKoridor)) >= 5) {
            arahDerajat = hitungArahDerajat(posisi, tujuanKoridor);
          }
        }
        hadapKiri = arahDerajat != null ? arahDerajat > 180 && arahDerajat < 360 : false;
      }

      const jamAudit = sedangDiaudit ? formatWaktuRingkas(unit.selesaiSesi || unit.terakhir, hariIni) : null;
      const labelKendala = unit.kendala?.label;
      const judul = sedangDiaudit
        ? `Titik akhir sesi · ${unit.nomor}${unit.pengemudi ? ` · ${unit.pengemudi}` : ""}${jamAudit ? ` (${jamAudit})` : ""}`
        : `${unit.nomor} · ${vendor.singkat}${unit.pengemudi ? ` · ${unit.pengemudi}` : ""} · ${STATUS[unit.status]}${labelKendala ? ` · ⚠ ${labelKendala}` : ""}`;
      const kelasDasar = `truck-pin tone-${unit.status}${sedangDiaudit ? " pin-audit-selesai" : ""}${hadapKiri ? " pin-arah-balik" : ""}${labelKendala ? " pin-kendala" : ""}`;

      if (!ada) {
        const ns = "http://www.w3.org/2000/svg";
        const panahArah = buatLabel("", "pin-arah");
        panahArah.setAttribute("aria-hidden", "true");
        const svgPanah = document.createElementNS(ns, "svg");
        svgPanah.setAttribute("viewBox", "0 0 20 14");
        svgPanah.setAttribute("width", "19");
        svgPanah.setAttribute("height", "13");
        svgPanah.setAttribute("class", "pin-arah-ikon");
        const jalurPanah = document.createElementNS(ns, "path");
        jalurPanah.setAttribute("d", "M10 1.4 L18.4 12.6 L10 9.6 L1.6 12.6 Z");
        svgPanah.append(jalurPanah);
        panahArah.append(svgPanah);

        const gambarTruk = buatLabel("", "pin-truk");
        gambarTruk.setAttribute("aria-hidden", "true");
        gambarTruk.append(buatLabel("", "status-dot pin-status"));
        const bungkusPin = document.createElement("span");
        bungkusPin.className = "pin-wadah";
        bungkusPin.setAttribute("aria-hidden", "true");
        bungkusPin.append(gambarTruk, panahArah);
        const ikon = L.divIcon({
          className: kelasDasar,
          html: bungkusPin,
          iconSize: [52, 52],
          iconAnchor: [26, 26],
          tooltipAnchor: [0, -18],
        });
        const titik = L.marker(posisi, { icon: ikon, title: judul })
          .bindTooltip(buatLabel(judul), { direction: "top", className: "truck-tooltip" })
          .on("click", () => pilihTrukRef.current(unit.nomor))
          .addTo(layerTruk);
        const penanda = titik.getElement();
        if (penanda) {
          penanda.setAttribute("aria-label", judul);
          penanda.dataset.adaArah = !sedangDiaudit && arahDerajat != null ? "true" : "false";
          if (arahDerajat != null) {
            penanda.style.setProperty("--arah-truk", `${arahDerajat.toFixed(1)}deg`);
          }
          for (const [nama, nilai] of Object.entries(gayaEkspeditur(vendor))) {
            penanda.style.setProperty(nama, nilai);
          }
        }
        marker.current.set(unit.nomor, { titik, judul, animId: null, arahTerakhir: arahDerajat });
        if (bergerak) trukBerjalan.current.push({ marker: titik, jarakAwal, arah });
        return;
      }

      if (arahDerajat != null) ada.arahTerakhir = arahDerajat;
      if (ada.judul !== judul) {
        ada.titik.options.title = judul;
        ada.titik.setTooltipContent(buatLabel(judul));
        ada.judul = judul;
      }
      const penanda = ada.titik.getElement();
      if (penanda) {
        const sedangTerpilih = terpilih?.nomor === unit.nomor;
        penanda.className = `leaflet-marker-icon ${kelasDasar} leaflet-zoom-animated leaflet-interactive${sedangTerpilih ? " selected-pin" : ""}`;
        penanda.setAttribute("aria-label", judul);
        penanda.dataset.adaArah = !sedangDiaudit && arahDerajat != null ? "true" : "false";
        if (arahDerajat != null) {
          penanda.style.setProperty("--arah-truk", `${arahDerajat.toFixed(1)}deg`);
        }
        for (const [nama, nilai] of Object.entries(gayaEkspeditur(vendor))) {
          penanda.style.setProperty(nama, nilai);
        }
      }

      if (bergerak) {
        trukBerjalan.current.push({ marker: ada.titik, jarakAwal, arah });
        return;
      }

      const awal = ada.titik.getLatLng();
      const akhir = L.latLng(posisi);
      const jarakMeter = awal.distanceTo(akhir);
      if (jarakMeter < 0.3) return;
      if (ada.animId) {
        window.cancelAnimationFrame(ada.animId);
        ada.animId = null;
      }
      if (kurangiGerak || sedangDiaudit || jarakMeter > 5000) {
        ada.titik.setLatLng(akhir);
      } else {
        const durasiMs = 1400;
        const mulaiMs = performance.now();
        const langkah = (kini) => {
          const t = Math.min(1, (kini - mulaiMs) / durasiMs);
          const halus = 1 - Math.pow(1 - t, 3);
          ada.titik.setLatLng([
            awal.lat + (akhir.lat - awal.lat) * halus,
            awal.lng + (akhir.lng - awal.lng) * halus,
          ]);
          if (t < 1) {
            ada.animId = window.requestAnimationFrame(langkah);
          } else {
            ada.animId = null;
          }
        };
        ada.animId = window.requestAnimationFrame(langkah);
      }
    });

    marker.current.forEach((info, nomor) => {
      if (!nomorAktif.has(nomor)) {
        if (info.animId) window.cancelAnimationFrame(info.animId);
        info.titik.remove();
        marker.current.delete(nomor);
      }
    });

    if (!sudahAutoFitNyata.current && truk.some((u) => u.nyata && u.tampilAktif && u.posisi)) {
      sudahAutoFitNyata.current = true;
      if (!terpilihRef.current) peta.current.lihatRute();
    }
  }, [lintasan, ekspeditur, truk, kurangiGerak, terpilih, data.hariIni, tanggalPeta]);

  useEffect(() => {
    const sumberTruk = semuaTruk ?? truk;
    badgeAreaRef.current.forEach(({ jenis, poligon, badge }) => {
      let jumlah = 0;
      for (const unit of sumberTruk) {
        if (!unit.tampilAktif || unit.status === "terlambat" || !unit.posisi) continue;
        const diDalam = Array.isArray(poligon) && poligon.length >= 3
          ? titikDalamPoligon(unit.posisi, poligon)
          : unit.status === jenis;
        if (diDalam) jumlah += 1;
      }
      badge.textContent = jumlah >= 3 ? `⚠ ${jumlah} antre` : `${jumlah} unit`;
      badge.className = `antrean-lokasi${jumlah >= 3 ? " is-padat" : jumlah > 0 ? " is-sibuk" : ""}`;
    });
  }, [semuaTruk, truk]);

  useEffect(() => {
    const layerJejak = peta.current?.layerJejak;
    if (!layerJejak) return undefined;
    layerJejak.clearLayers();
    if (!adaPosisi || !terpilih?.nyata || !terpilih?.sesiAktif || !data.urlJejakDasar) {
      return undefined;
    }
    const pengontrol = new AbortController();
    const warnaVendor = ekspeditur[terpilih.ekspeditur]?.warna ?? "#453985";
    window.fetch(`${data.urlJejakDasar}${encodeURIComponent(terpilih.nomor)}/`, {
      headers: { Accept: "application/json" },
      credentials: "same-origin",
      cache: "no-store",
      signal: pengontrol.signal,
    }).then((res) => (res.ok && !res.redirected ? res.json() : null)).then((hasil) => {
      if (pengontrol.signal.aborted || !Array.isArray(hasil?.titik)) return;
      const titikJejak = [...hasil.titik];
      if (Array.isArray(terpilih.posisi) && titikJejak.length > 0) {
        const ujung = titikJejak[titikJejak.length - 1];
        if (ujung[0] !== terpilih.posisi[0] || ujung[1] !== terpilih.posisi[1]) {
          titikJejak.push(terpilih.posisi);
        }
      }
      if (titikJejak.length < 2) return;
      layerJejak.clearLayers();
      L.polyline(titikJejak, {
        interactive: false,
        color: "#ffffff",
        weight: 7,
        opacity: 0.9,
        lineCap: "round",
        lineJoin: "round",
      }).addTo(layerJejak);
      L.polyline(titikJejak, {
        interactive: false,
        color: warnaVendor,
        weight: 4,
        dashArray: "7 5",
        opacity: 0.95,
        lineCap: "round",
        lineJoin: "round",
      }).addTo(layerJejak);
    }).catch(() => {});
    return () => {
      pengontrol.abort();
      layerJejak.clearLayers();
    };
  }, [adaPosisi, terpilih?.nomor, terpilih?.terakhir, terpilih?.sesiAktif, terpilih?.nyata, data.urlJejakDasar, ekspeditur]);

  useEffect(() => {
    return gerakkanTruk(trukBerjalan.current, lintasan, waktuGerak.current, kurangiGerak);
  }, [kurangiGerak, lintasan, truk]);

  useEffect(() => {
    const nomorKini = terpilih?.nomor ?? null;
    marker.current.forEach(({ titik }, nomor) => {
      const aktif = nomor === nomorKini;
      titik.getElement()?.classList.toggle("selected-pin", aktif);
      titik.setZIndexOffset(aktif ? 1000 : 0);
      if (!aktif) titik.closeTooltip();
    });
    const info = nomorKini ? marker.current.get(nomorKini) : null;
    if (!info || !peta.current) {
      nomorTerpilihSebelumnya.current = nomorKini;
      return;
    }
    const { map } = peta.current;
    const target = terpilih.posisi ? L.latLng(terpilih.posisi) : info.titik.getLatLng();
    if (nomorTerpilihSebelumnya.current !== nomorKini) {
      map.setView(target, Math.max(map.getZoom(), 16), { animate: !kurangiGerak });
    } else {
      map.panTo(target, { animate: !kurangiGerak, duration: 1.0 });
    }
    info.titik.openTooltip();
    nomorTerpilihSebelumnya.current = nomorKini;
  }, [terpilih, kurangiGerak]);

  const labelLayarPenuh = layarPenuh ? "Keluar layar penuh" : "Layar penuh";
  return (
    <div className="map-slot" ref={wadah}>
      <section
        className="panel map-panel" ref={panel} data-layar={layarPenuh} data-gaya-peta={gayaPeta} aria-label="Peta armada"
        role={layarPenuh === "jendela" ? "dialog" : undefined}
        aria-modal={layarPenuh === "jendela" ? true : undefined}
      >
        <KalenderPeta
          tanggal={tanggal}
          tanggalPeta={tanggalPeta}
          hariIni={data.hariIni ?? tanggalPeta}
          pilihTanggal={pilihTanggal}
          operasional={operasional}
          kalenderTerbuka={kalenderTerbuka}
          cuaca={cuaca}
        >
          <div className="map-actions" role="group" aria-label="Kontrol peta">
            <div className="map-layer-switch" role="group" aria-label="Mode peta dasar">
              {!ringkasGagal && (
                <button
                  type="button"
                  className="map-layer-btn"
                  aria-pressed={gayaPeta === "ringkas"}
                  disabled={!adaPosisi}
                  onClick={() => pilihGayaPeta("ringkas")}
                  title="Peta bersih fokus rute"
                >
                  Ringkas
                </button>
              )}
              <button
                type="button"
                className="map-layer-btn"
                aria-pressed={gayaPeta === "jalan"}
                disabled={!adaPosisi}
                onClick={() => pilihGayaPeta("jalan")}
                title="Peta jalan lengkap OpenStreetMap"
              >
                Jalan
              </button>
              <button
                type="button"
                className="map-layer-btn"
                aria-pressed={gayaPeta === "satelit"}
                disabled={!adaPosisi}
                onClick={() => pilihGayaPeta("satelit")}
                title="Citra satelit udara tambang & pelabuhan"
              >
                Satelit
              </button>
            </div>
            <button
              type="button"
              className="button map-calendar-toggle"
              aria-pressed={kalenderTerbuka || tanggal !== tanggalPeta}
              aria-label="Pilih tanggal peta"
              title="Pilih tanggal riwayat peta"
              onClick={() => setKalenderTerbuka((v) => !v)}
            >
              <Calendar size={17} aria-hidden="true" />
            </button>
            <button type="button" className="button map-fit-button" aria-label="Lihat seluruh rute" title="Lihat seluruh rute" disabled={!adaPosisi} onClick={() => peta.current?.lihatRute()}>
              <LocateFixed size={18} aria-hidden="true" />
            </button>
            {ubahWallboard && !layarPenuh && (
              <button
                type="button"
                className="button map-wallboard-toggle"
                aria-pressed={Boolean(modeWallboard)}
                aria-label={modeWallboard ? "Tampilkan daftar armada" : "Mode layar kontrol (sembunyikan daftar)"}
                title={modeWallboard ? "Tampilkan daftar armada" : "Mode layar kontrol (sembunyikan daftar)"}
                onClick={ubahWallboard}
              >
                {modeWallboard ? <PanelRightOpen size={18} aria-hidden="true" /> : <PanelRightClose size={18} aria-hidden="true" />}
              </button>
            )}
            <button type="button" className="button map-fullscreen-toggle" ref={tombolLayarPenuh} onClick={ubahLayarPenuh}
              aria-label={labelLayarPenuh} title={labelLayarPenuh} disabled={!adaPosisi && !layarPenuh}>
              {layarPenuh ? <Minimize size={18} aria-hidden="true" /> : <Maximize size={18} aria-hidden="true" />}
            </button>
          </div>
        </KalenderPeta>
        {!adaPosisi && (
          <div className="map-empty">
            <p role="status">Belum ada data posisi untuk {TANGGAL_KALENDER.format(new Date(tanggal))} WITA.</p>
            <button type="button" className="button" onClick={() => pilihTanggal(tanggalPeta)}>
              {operasional ? "Kembali ke posisi terkini" : "Kembali ke data simulasi"}
            </button>
          </div>
        )}
        <div className="map-frame" hidden={!adaPosisi}>
          <div ref={elemen} className="map-canvas" />
          <button
            type="button"
            className="map-compass-btn"
            aria-label="Arah peta Utara di atas — klik untuk memusatkan peta"
            title="Arah peta: Utara di atas (klik untuk memusatkan peta)"
            onClick={() => {
              if (terpilih?.posisi && peta.current?.map) {
                peta.current.map.panTo(terpilih.posisi, { animate: !kurangiGerak });
              } else {
                peta.current?.lihatRute();
              }
            }}
          >
            <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true" className="map-compass-icon">
              <path d="M12 2 L17.2 12 L12 10 L6.8 12 Z" fill="#d93829" />
              <path d="M12 22 L6.8 12 L12 14 L17.2 12 Z" fill="#94a3b8" />
            </svg>
            <span className="map-compass-label" aria-hidden="true">U</span>
          </button>
          <LegendaPeta ekspeditur={data.ekspeditur} truk={data.truk} />
          {modeWallboard && terpilih && ekspeditur[terpilih.ekspeditur] && (
            <div className="map-wallboard-detail">
              <DetailTruk unit={terpilih} ekspeditur={ekspeditur[terpilih.ekspeditur]} hariIni={hariIni ?? data.hariIni ?? tanggalPeta} tutup={() => pilihTruk(null)} />
            </div>
          )}
          {petaDasarTidakLengkap && (
            <p className="map-message" role="status">
              Peta dasar belum lengkap. {operasional ? "Data posisi armada tetap tersedia." : "Data simulasi tetap tersedia."}
            </p>
          )}
        </div>
      </section>
    </div>
  );
}

function IkonArmada({ foto }) {
  const [gagal, setGagal] = useState(false);

  useEffect(() => {
    setGagal(false);
  }, [foto]);

  if (foto && !gagal) {
    return (
      <span className="tile-icon vendor-icon fleet-driver-photo" aria-hidden="true">
        <img src={foto} alt="" loading="lazy" onError={() => setGagal(true)} />
      </span>
    );
  }
  return <span className="tile-icon vendor-icon"><Truck size={17} aria-hidden="true" /></span>;
}

function DetailTruk({ unit, ekspeditur, hariIni, tutup }) {
  const sudahSelesai = unit.status === "selesai";
  const waktuTerakhir = formatWaktuRingkas(unit.terakhir, hariIni);
  const rentangSesi = sudahSelesai ? formatRentangSesi(unit.mulaiSesi, unit.selesaiSesi, hariIni) : null;

  return (
    <section className="truck-detail" aria-label={`Detail ${unit.nomor}`} style={gayaEkspeditur(ekspeditur)}>
      <div className="detail-heading">
        <div>
          <h3>{unit.nomor}</h3>
          <p className="vendor-name">{ekspeditur.nama}</p>
        </div>
        <button type="button" className="icon-button" onClick={tutup} aria-label="Tutup detail truk">
          <X size={17} aria-hidden="true" />
        </button>
      </div>
      <p className={`status-pill tone-${unit.status}`}><span className="status-dot" />{STATUS[unit.status]}</p>
      {unit.kendala && (
        <div className={`detail-issue-alert${kendalaBersifatInfo(unit.kendala.kode) ? " is-info" : ""}`} role="status">
          <TriangleAlert size={15} aria-hidden="true" />
          <div>
            <strong>{unit.kendala.label}</strong>
            {unit.kendala.waktu && (
              <small>Dilaporkan sopir · {formatWaktuRingkas(unit.kendala.waktu, hariIni) ?? ""}</small>
            )}
          </div>
        </div>
      )}
      <dl className="truck-facts">
        {unit.pengemudi && (
          <div>
            <dt>Pengemudi</dt>
            <dd className="detail-driver">
              {unit.fotoPengemudi && <img src={unit.fotoPengemudi} alt="" className="detail-driver-photo" loading="lazy" />}
              <span>{unit.pengemudi}</span>
            </dd>
          </div>
        )}
        {sudahSelesai ? (
          <div><dt>Waktu sesi</dt><dd>{rentangSesi ?? "—"}</dd></div>
        ) : (
          <div>
            <dt>Kecepatan</dt>
            <dd>{unit.status !== "terlambat" && unit.kecepatanKmh != null ? `${unit.kecepatanKmh} km/j` : "—"}</dd>
          </div>
        )}
        {!sudahSelesai && (
          <div><dt>Baterai HP</dt><dd>{unit.baterai == null ? "—" : `${unit.baterai}%`}</dd></div>
        )}
        <div><dt>Ritase sesi</dt><dd>{unit.ritase == null ? "—" : `${unit.ritase} ret`}</dd></div>
        <div>
          <dt>Posisi terakhir</dt>
          <dd>{waktuTerakhir ? <time dateTime={unit.terakhir}>{waktuTerakhir}</time> : "—"}</dd>
        </div>
      </dl>
      {unit.status === "terlambat" && (
        <p className="muted detail-note">
          {unit.tahap ? `Status terakhir: ${STATUS[unit.tahap]} · ` : "Belum ada pembaruan GPS · "}
          {unit.umur} menit lalu.
        </p>
      )}
      {sudahSelesai && (
        <p className="muted detail-note">
          {unit.posisi
            ? "Menampilkan titik akhir sesi sementara pada peta. Tutup detail untuk menyembunyikan."
            : "Sesi telah berakhir tanpa rekaman titik lokasi."}
        </p>
      )}
    </section>
  );
}

function DaftarArmada({ ekspeditur, semuaTruk, truk, terpilih, pilihTruk, filter, ubahFilter, cakupanVendor, hariIni }) {
  const daftar = useRef(null);
  const adaFilter = Boolean(filter.cari || filter.vendor || filter.status || filter.cepat);
  const sumberHitung = semuaTruk ?? truk;
  const jmlKendala = useMemo(() => sumberHitung.filter((u) => Boolean(u.kendala)).length, [sumberHitung]);
  const jmlArea = useMemo(() => sumberHitung.filter((u) => u.status === "muat" || u.status === "bongkar").length, [sumberHitung]);

  useEffect(() => {
    const list = daftar.current;
    const baris = list?.querySelector("[aria-pressed='true']");
    if (!baris) return;
    const batas = list.getBoundingClientRect();
    const posisi = baris.getBoundingClientRect();
    if (posisi.top < batas.top) {
      list.scrollTop += posisi.top - batas.top;
    } else if (posisi.bottom > batas.bottom) {
      list.scrollTop += posisi.bottom - batas.bottom;
    }
  }, [terpilih]);

  return (
    <section className="panel fleet-panel" aria-labelledby="judul-armada">
      <div className="panel-heading">
        <h2 id="judul-armada">Daftar armada</h2>
        <span className="unit-count" aria-live="polite">{truk.length} unit</span>
      </div>
      <div className="fleet-filters">
        <label className="search">
          <Search size={16} aria-hidden="true" />
          <input type="search" aria-label="Cari nomor lambung" placeholder="Cari nomor lambung…" value={filter.cari} onChange={(event) => ubahFilter({ ...filter, cari: event.target.value })} />
        </label>
        <div className="selects">
          {!cakupanVendor && (
            <select aria-label="Filter ekspeditur" value={filter.vendor} onChange={(event) => ubahFilter({ ...filter, vendor: event.target.value })}>
              <option value="">Semua ekspeditur</option>
              {Object.values(ekspeditur).map(({ id, singkat }) => <option key={id} value={id}>{singkat}</option>)}
            </select>
          )}
          <select aria-label="Filter status" value={filter.status} onChange={(event) => ubahFilter({ ...filter, status: event.target.value, cepat: "" })}>
            <option value="">Semua status</option>
            {Object.entries(STATUS).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
          </select>
        </div>
        <div className="quick-chips" role="group" aria-label="Filter cepat armada">
          {[
            { id: "", label: "Semua" },
            { id: "kendala", label: `⚠ Kendala (${jmlKendala})` },
            { id: "area", label: `Muat/Bongkar (${jmlArea})` },
          ].map(({ id, label }) => (
            <button
              key={id || "semua"}
              type="button"
              className="quick-chip"
              aria-pressed={(filter.cepat || "") === id}
              onClick={() => ubahFilter({ ...filter, cepat: (filter.cepat === id ? "" : id), status: "" })}
            >
              {label}
            </button>
          ))}
        </div>
      </div>
      {truk.length > 0 ? (
        <ul className="fleet-list" ref={daftar}>
          {truk.map((unit) => {
            const subLabel = unit.status === "selesai"
              ? formatWaktuRingkas(unit.selesaiSesi || unit.terakhir, hariIni)
              : unit.umur != null ? `${unit.umur} menit lalu` : null;
            return (
              <li key={unit.nomor}>
                <button
                  type="button"
                  className="fleet-truck"
                  aria-pressed={terpilih?.nomor === unit.nomor}
                  onClick={() => pilihTruk(terpilih?.nomor === unit.nomor ? null : unit.nomor)}
                  style={gayaEkspeditur(ekspeditur[unit.ekspeditur])}
                >
                  <IkonArmada foto={unit.fotoPengemudi} />
                  <span className="truck-name">
                    <strong>{unit.nomor}</strong>
                    <small className="vendor-name">
                      {ekspeditur[unit.ekspeditur].singkat}{unit.pengemudi ? ` · ${unit.pengemudi}` : ""}
                    </small>
                    {unit.kendala && (
                      <span className={`truck-issue-badge${kendalaBersifatInfo(unit.kendala.kode) ? " is-info" : ""}`}>
                        <TriangleAlert size={11} aria-hidden="true" />
                        {unit.kendala.label}
                      </span>
                    )}
                  </span>
                  <span className="truck-state">
                    <span className={`status-text tone-${unit.status}`}>{STATUS[unit.status]}</span>
                    {subLabel && <small>{subLabel}</small>}
                  </span>
                  <ChevronRight size={14} className="row-arrow" aria-hidden="true" />
                </button>
              </li>
            );
          })}
        </ul>
      ) : (
        <div className="fleet-empty">
          <p>Tidak ada truk yang cocok.</p>
          {adaFilter && <button type="button" className="button" onClick={() => ubahFilter({ vendor: "", status: "", cari: "", cepat: "" })}>Hapus filter</button>}
        </div>
      )}
      {terpilih && (
        <DetailTruk unit={terpilih} ekspeditur={ekspeditur[terpilih.ekspeditur]} hariIni={hariIni} tutup={() => pilihTruk(null)} />
      )}
    </section>
  );
}

function Monitoring({ dataAwal }) {
  const [data, aturData] = useState(dataAwal);
  const [filter, ubahFilter] = useState({ vendor: "", status: "", cari: "", cepat: "" });
  const [nomorTerpilih, pilihTruk] = useState(dataAwal.nomorDipilih ?? null);
  const [modeWallboard, setModeWallboard] = useState(false);
  const [cuaca, setCuaca] = useState(null);
  const sesiAktifSebelumnya = useRef(new Map());
  const operasional = data.mode === "operasional";
  const hariIni = data.hariIni ?? data.waktu.slice(0, 10);

  useEffect(() => {
    if (!dataAwal.urlCuaca) return undefined;
    let aktif = true;
    const muatCuaca = async () => {
      if (document.hidden || !aktif) return;
      try {
        const res = await window.fetch(dataAwal.urlCuaca, {
          headers: { Accept: "application/json" },
          credentials: "same-origin",
          cache: "no-store",
        });
        if (aktif && res.ok && !res.redirected && res.headers.get("content-type")?.includes("application/json")) {
          const json = await res.json();
          if (aktif && json?.tersedia) setCuaca(json);
        }
      } catch {
        /* Pertahankan status cuaca terakhir. */
      }
    };
    muatCuaca();
    const timer = window.setInterval(muatCuaca, 600_000);
    return () => {
      aktif = false;
      window.clearInterval(timer);
    };
  }, [dataAwal.urlCuaca]);

  useEffect(() => {
    if (!dataAwal.urlArmada && !dataAwal.urlStreamArmada) return undefined;
    const intervalMs = Math.max(5, dataAwal.intervalPollingDetik ?? 15) * 1000;
    let dibatalkan = false;
    let pengontrol = null;
    let aliran = null;
    let streamSehat = false;

    const terapkanPembaruan = (terbaru) => {
      if (dibatalkan) return;
      aturData((lama) => ({ ...lama, ...terbaru }));
      window.dispatchEvent(new CustomEvent("armada:diperbarui"));
    };

    async function muatArmada() {
      if (document.hidden || dibatalkan) return;
      pengontrol?.abort();
      const saatIni = new AbortController();
      pengontrol = saatIni;
      try {
        const respons = await window.fetch(dataAwal.urlArmada, {
          headers: { Accept: "application/json" },
          credentials: "same-origin",
          cache: "no-store",
          signal: saatIni.signal,
        });
        if (
          !dibatalkan &&
          respons.ok &&
          !respons.redirected &&
          respons.headers.get("content-type")?.includes("application/json")
        ) {
          terapkanPembaruan(await respons.json());
        }
      } catch {
        /* Pertahankan posisi terakhir bila jaringan sementara terputus. */
      }
    }

    function bukaStream() {
      if (dibatalkan || document.hidden || !dataAwal.urlStreamArmada || typeof window.EventSource === "undefined") {
        return;
      }
      aliran?.close();
      const sumber = new window.EventSource(dataAwal.urlStreamArmada, { withCredentials: true });
      aliran = sumber;
      sumber.addEventListener("open", () => {
        streamSehat = true;
      });
      sumber.addEventListener("armada", (event) => {
        streamSehat = true;
        try {
          terapkanPembaruan(JSON.parse(event.data));
        } catch {
          /* Abaikan paket stream yang tidak valid. */
        }
      });
      sumber.addEventListener("error", () => {
        streamSehat = false;
      });
    }

    bukaStream();
    const timerCadangan = dataAwal.urlArmada
      ? window.setInterval(() => {
          if (!streamSehat) muatArmada();
        }, intervalMs)
      : null;

    const saatTerlihat = () => {
      if (document.hidden) {
        streamSehat = false;
        aliran?.close();
        aliran = null;
      } else {
        bukaStream();
        if (dataAwal.urlArmada) muatArmada();
      }
    };
    document.addEventListener("visibilitychange", saatTerlihat);
    return () => {
      dibatalkan = true;
      pengontrol?.abort();
      aliran?.close();
      if (timerCadangan) window.clearInterval(timerCadangan);
      document.removeEventListener("visibilitychange", saatTerlihat);
    };
  }, [dataAwal.urlArmada, dataAwal.urlStreamArmada, dataAwal.intervalPollingDetik]);

  useEffect(() => {
    const petaLama = sesiAktifSebelumnya.current;
    let lepasPilihan = false;
    const petaBaru = new Map();
    for (const unit of data.truk) {
      const aktifKini = Boolean(unit.sesiAktif);
      if (nomorTerpilih === unit.nomor && petaLama.get(unit.nomor) === true && !aktifKini) {
        lepasPilihan = true;
      }
      petaBaru.set(unit.nomor, aktifKini);
    }
    sesiAktifSebelumnya.current = petaBaru;
    if (lepasPilihan) pilihTruk(null);
  }, [data.truk, nomorTerpilih]);

  const ekspeditur = useMemo(() => Object.fromEntries(data.ekspeditur.map((vendor) => [vendor.id, vendor])), [data]);
  const truk = useMemo(() => {
    const hasil = data.truk.map((unit, indeksAwal) => {
      if (!operasional) {
        if (!unit.posisi) return { ...unit, indeksAwal, tampilAktif: false, status: "tanpa-data" };
        const umur = Math.max(0, Math.floor((Date.parse(data.waktu) - Date.parse(unit.terakhir)) / 60000));
        return {
          ...unit,
          indeksAwal,
          umur,
          tampilAktif: true,
          status: umur > BATAS_TERLAMBAT_MENIT ? "terlambat" : unit.tahap,
        };
      }

      if (unit.sesiAktif) {
        if (unit.posisi) {
          const umur = Math.max(0, Math.floor((Date.parse(data.waktu) - Date.parse(unit.terakhir)) / 60000));
          return {
            ...unit,
            indeksAwal,
            umur,
            tampilAktif: true,
            status: umur > BATAS_TERLAMBAT_MENIT ? "terlambat" : unit.tahap,
          };
        }
        const umurMulai = unit.mulaiSesi
          ? Math.max(0, Math.floor((Date.parse(data.waktu) - Date.parse(unit.mulaiSesi)) / 60000))
          : 0;
        const terlambatAwal = umurMulai > BATAS_TERLAMBAT_MENIT;
        return {
          ...unit,
          indeksAwal,
          umur: terlambatAwal ? umurMulai : undefined,
          tampilAktif: false,
          status: terlambatAwal ? "terlambat" : "tanpa-data",
        };
      }

      if (unit.selesaiSesi || unit.posisi) {
        return {
          ...unit,
          indeksAwal,
          tampilAktif: false,
          status: "selesai",
        };
      }

      return { ...unit, indeksAwal, tampilAktif: false, status: "tanpa-data" };
    });

    if (!operasional) return hasil;
    return hasil.sort((a, b) => {
      const bedaPrioritas = prioritasUrutArmada(a) - prioritasUrutArmada(b);
      if (bedaPrioritas !== 0) return bedaPrioritas;
      if (a.status === "selesai" && b.status === "selesai") {
        const waktuA = Date.parse(a.selesaiSesi || a.terakhir || "") || 0;
        const waktuB = Date.parse(b.selesaiSesi || b.terakhir || "") || 0;
        if (waktuB !== waktuA) return waktuB - waktuA;
      }
      return a.indeksAwal - b.indeksAwal;
    });
  }, [data, operasional]);

  const tampil = useMemo(() => {
    const cari = normalisasi(filter.cari);
    return truk.filter((unit) => {
      const cocokTeks = normalisasi(unit.nomor).includes(cari) || (unit.pengemudi && normalisasi(unit.pengemudi).includes(cari));
      const cocokVendor = !filter.vendor || unit.ekspeditur === filter.vendor;
      const cocokStatus = !filter.status || unit.status === filter.status;
      const cocokCepat =
        !filter.cepat ||
        (filter.cepat === "kendala" && Boolean(unit.kendala)) ||
        (filter.cepat === "area" && (unit.status === "muat" || unit.status === "bongkar"));
      return cocokTeks && cocokVendor && cocokStatus && cocokCepat;
    });
  }, [filter, truk]);
  const terpilih = tampil.find((unit) => unit.nomor === nomorTerpilih);

  return (
    <>
      <RingkasanArmada truk={truk} operasional={operasional} />
      <div className={`monitor-grid${modeWallboard ? " is-wallboard" : ""}`}>
        <PetaArmada
          data={data}
          semuaTruk={truk}
          ekspeditur={ekspeditur}
          truk={tampil}
          terpilih={terpilih}
          pilihTruk={pilihTruk}
          modeWallboard={modeWallboard}
          ubahWallboard={() => setModeWallboard((v) => !v)}
          hariIni={hariIni}
          cuaca={cuaca}
        />
        {!modeWallboard && (
          <DaftarArmada
            ekspeditur={ekspeditur}
            semuaTruk={truk}
            truk={tampil}
            terpilih={terpilih}
            pilihTruk={pilihTruk}
            filter={filter}
            ubahFilter={ubahFilter}
            cakupanVendor={data.cakupanVendor}
            hariIni={hariIni}
          />
        )}
      </div>
    </>
  );
}

const data = JSON.parse(document.getElementById("data-armada").textContent);
createRoot(document.getElementById("monitoring-app")).render(<Monitoring dataAwal={data} />);
