import { VectorTile } from "@mapbox/vector-tile";
import Pbf from "pbf";
import L from "leaflet";

const TILEJSON = "https://tiles.openfreemap.org/planet";
const ATRIBUSI = '&copy; <a href="https://openmaptiles.org/">OpenMapTiles</a> · &copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>';
const JALAN_UTAMA = new Set(["motorway", "trunk", "primary", "secondary", "tertiary"]);
const JALAN_LOKAL = new Set(["minor", "service", "track"]);

function gambarLapisan(kanvas, layer, properti, jenis, saring = () => true) {
  if (!layer) return;
  kanvas.beginPath();
  for (let i = 0; i < layer.length; i++) {
    const fitur = layer.feature(i);
    if (fitur.type !== jenis || !saring(fitur.properties)) continue;
    const skala = 256 / fitur.extent;
    for (const [awal, ...garis] of fitur.loadGeometry()) {
      if (!awal) continue;
      kanvas.moveTo(awal.x * skala, awal.y * skala);
      for (const titik of garis) kanvas.lineTo(titik.x * skala, titik.y * skala);
      if (jenis === 3) kanvas.closePath();
    }
  }
  if (jenis === 3) {
    kanvas.fillStyle = properti;
    kanvas.fill();
  } else {
    const [warna, lebar, warnaTepi, lebarTepi] = properti;
    if (warnaTepi) {
      kanvas.strokeStyle = warnaTepi;
      kanvas.lineWidth = lebarTepi;
      kanvas.stroke();
    }
    kanvas.strokeStyle = warna;
    kanvas.lineWidth = lebar;
    kanvas.stroke();
  }
}

const PALET_PETA = {
  terang: {
    tanah: "#f1f2ee",
    hijau: "#e6eee1",
    industri: "#eceae5",
    air: "#cfe5ec",
    sungai: ["#c3dde7", 1.1],
    jalanLokal: ["#fff", 1.15, "#dde1da", 1.9],
    jalanUtama: ["#fff9e9", 2.2, "#ddd1b7", 3.2],
  },
  gelap: {
    tanah: "#111723",
    hijau: "#13201f",
    industri: "#192131",
    air: "#0a1220",
    sungai: ["#162a45", 1.1],
    jalanLokal: ["#243146", 1.15, "#161f2e", 1.9],
    jalanUtama: ["#354663", 2.2, "#1c2739", 3.2],
  },
};

function ambilPaletAktif() {
  return document.documentElement.dataset.tema === "gelap" ? PALET_PETA.gelap : PALET_PETA.terang;
}

function gambarPeta(elemen, data, zoom) {
  const palet = ambilPaletAktif();
  const ctx = elemen.getContext("2d");
  ctx.save();
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.scale(elemen.width / 256, elemen.height / 256);
  ctx.lineJoin = "round";
  ctx.lineCap = "round";
  ctx.fillStyle = palet.tanah;
  ctx.fillRect(0, 0, 256, 256);
  gambarLapisan(ctx, data.landcover, palet.hijau, 3, ({ class: jenis }) => jenis === "wood" || jenis === "grass");
  gambarLapisan(ctx, data.landuse, palet.industri, 3, ({ class: jenis }) => jenis === "industrial" || jenis === "quarry");
  gambarLapisan(ctx, data.water, palet.air, 3);
  gambarLapisan(ctx, data.waterway, palet.sungai, 2, ({ class: jenis }) => jenis === "river" || jenis === "canal");
  if (zoom >= 12) {
    gambarLapisan(ctx, data.transportation, palet.jalanLokal, 2, ({ class: jenis }) => JALAN_LOKAL.has(jenis));
  }
  gambarLapisan(ctx, data.transportation, palet.jalanUtama, 2, ({ class: jenis }) => JALAN_UTAMA.has(jenis));
  ctx.restore();
}

export async function buatPetaRingkas(signal) {
  const respons = await fetch(TILEJSON, { signal });
  if (!respons.ok) throw new Error("Sumber peta ringkas tidak tersedia.");
  const { tiles: [url], maxzoom } = await respons.json();
  const unduhan = new WeakMap();
  const cacheData = new WeakMap();
  const tileAktif = new Set();
  const layer = L.gridLayer({ attribution: ATRIBUSI, maxNativeZoom: maxzoom, maxZoom: 19 });
  layer.createTile = (titik, selesai) => {
    const tile = document.createElement("canvas");
    const skala = Math.min(2, window.devicePixelRatio || 1);
    tile.width = tile.height = Math.round(256 * skala);
    const kontrol = new AbortController();
    unduhan.set(tile, kontrol);
    fetch(L.Util.template(url, titik), { signal: kontrol.signal })
      .then((response) => {
        if (!response.ok) throw new Error("Bagian peta ringkas gagal dimuat.");
        return response.arrayBuffer();
      })
      .then((buffer) => {
        if (kontrol.signal.aborted) return;
        const layers = new VectorTile(new Pbf(new Uint8Array(buffer))).layers;
        cacheData.set(tile, { layers, zoom: titik.z });
        tileAktif.add(tile);
        gambarPeta(tile, layers, titik.z);
        selesai(null, tile);
      })
      .catch((error) => {
        if (!kontrol.signal.aborted) selesai(error, tile);
      })
      .finally(() => unduhan.delete(tile));
    return tile;
  };
  const segarkanTema = () => {
    tileAktif.forEach((tile) => {
      const info = cacheData.get(tile);
      if (info) gambarPeta(tile, info.layers, info.zoom);
    });
  };
  const pengamatTema = new MutationObserver(segarkanTema);
  layer.on("add", () => {
    segarkanTema();
    pengamatTema.observe(document.documentElement, { attributes: true, attributeFilter: ["data-tema"] });
  });
  layer.on("remove", () => {
    pengamatTema.disconnect();
  });
  layer.on("tileunload", ({ tile }) => {
    unduhan.get(tile)?.abort();
    tileAktif.delete(tile);
    cacheData.delete(tile);
  });
  return layer;
}
