"""Ambil lokasi semua pasar di Indonesia dari OpenStreetMap (lewat Overpass API), simpan ke tabel pasar.

- Pasar tradisional = amenity=marketplace, pasar modern = shop=supermarket, dan hanya yang punya nama.
- Diambil sekaligus se-Indonesia, bukan per kota, supaya pencarian dari titik mana pun (GPS) ada hasilnya.
- Disaring dari namanya (lihat bukan_pasar_pangan), karena sebagian toko di OpenStreetMap salah ditandai.
- Aman dijalankan berulang kali: pasar yang osm_id-nya sudah ada akan diperbarui, dan tidak ada yang dihapus.
- Data OpenStreetMap berlisensi ODbL: wajib mencantumkan "© OpenStreetMap contributors" (ada di respons API).

Cara menjalankan (dari folder sempol-backend):
    python -m scripts.impor_pasar_osm --coba  # hanya menghitung, tidak menyimpan
    python -m scripts.impor_pasar_osm         # ambil lalu simpan
"""

import json
import re
import ssl
import sys
import time
import urllib.parse
import urllib.request

from sqlmodel import Session, select

from app.models import Pasar, Wilayah
from app.routers.wilayah import hitung_jarak_km

URL_OVERPASS = "https://overpass-api.de/api/interpreter"
JEDA_DETIK = 30
NAMA_APLIKASI = "python-script/1.0"

QUERY = """[out:json][timeout:120];
area["ISO3166-1"="ID"][admin_level=2]->.indonesia;
(
  nwr["amenity"="marketplace"]["name"](area.indonesia);
  nwr["shop"="supermarket"]["name"](area.indonesia);
);
out center tags;"""

# Banyak toko biasa ditandai "marketplace", jadi pasar tradisional harus punya salah satu kata ini di namanya.
# peken = pasar (Bali/Jawa), pajak = pasar (Medan), onan = pasar (Batak), TPI = tempat pelelangan ikan
KATA_PASAR = re.compile(r"\b(pasar\w*|psr|pasa|peken|pekan|pajak|onan|market|tpi|pelelangan)\b", re.IGNORECASE)

# Nama yang jelas bukan tempat belanja bahan pangan.
KATA_BUKAN_PANGAN = re.compile(
    r"^(kios|kantor)\b|\bapote?i?k\b|farma|optik|klinik|fashion|busana|pakaian|hijab|batik|tekstil|konveksi|sepatu"
    r"|sport|outdoor|\bcell|cellu|selul|ponsel|phone|komputer|computer|elektr|electr|\bemas\b|buku|stationery|mainan"
    r"|\btoys?\b|foto ?cop|fotokop|percetakan|bangunan|\bbesi\b|furnitur|mebel|meubel|interior|motor|mobil"
    r"|onderdil|\bloak|transport|bengkel|laundry|\bsalon\b|kosmetik|cosmetic|beauty|\bpet\b|cat shop|burung"
    r"|ikan hias|\bbunga\b|florist|\bcafe\b|\bkafe\b|\bresto|\bhotel\b|\bmr\.? ?diy|\bgame|\bbaby\b|\bkids\b|\bvape",
    re.IGNORECASE,
)

# Daftar sertifikat HTTPS: pakai certifi kalau terpasang (di sebagian laptop Windows, daftar bawaan Python
# menolak sertifikat Overpass sebagai "expired"). Verifikasi HTTPS tetap aktif.
try:
    import certifi

    KONTEKS_SSL = ssl.create_default_context(cafile=certifi.where())
except ImportError:
    KONTEKS_SSL = ssl.create_default_context()


def ambil_dari_overpass(query: str, percobaan: int = 4) -> list[dict]:
    data = urllib.parse.urlencode({"data": query}).encode()
    for ke in range(1, percobaan + 1):
        permintaan = urllib.request.Request(URL_OVERPASS, data=data, headers={"User-Agent": NAMA_APLIKASI})
        try:
            with urllib.request.urlopen(permintaan, timeout=150, context=KONTEKS_SSL) as respons:
                return json.load(respons)["elements"]
        except Exception as e:  # server sibuk (429/504) → tunggu lalu coba lagi
            if ke == percobaan:
                raise
            print(f"  gagal ({e}), coba lagi dalam {JEDA_DETIK * ke} detik", flush=True)
            time.sleep(JEDA_DETIK * ke)
    return []


def bukan_pasar_pangan(nama: str, jenis: str) -> bool:
    """True kalau dari namanya tempat ini jelas bukan pasar bahan pangan."""
    if jenis == "tradisional" and not KATA_PASAR.search(nama):
        return True
    return bool(KATA_BUKAN_PANGAN.search(nama))


def ubah_elemen_osm(elemen: dict) -> dict | None:
    """Ubah satu elemen Overpass jadi data pasar. None kalau tidak dipakai (tanpa nama/koordinat, atau bukan pasar pangan)."""
    tag = elemen.get("tags", {})
    nama = (tag.get("name") or "").strip()
    if not nama:
        return None
    if tag.get("amenity") == "marketplace":
        jenis = "tradisional"
    elif tag.get("shop") == "supermarket":
        jenis = "modern"
    else:
        return None
    if bukan_pasar_pangan(nama, jenis):
        return None
    titik = elemen if "lat" in elemen else elemen.get("center")  # node punya lat/lon; way/relation punya center
    if not titik:
        return None
    alamat = ", ".join(tag[k] for k in ("addr:street", "addr:city") if tag.get(k)) or None
    return {
        "osm_id": f"{elemen['type']}/{elemen['id']}",
        "nama": nama,
        "jenis": jenis,
        "lat": titik["lat"],
        "lng": titik["lon"],
        "alamat": alamat,
    }


def simpan_pasar(session: Session, daftar: list[dict], semua_wilayah: list[Wilayah]) -> tuple[int, int]:
    """Upsert berdasarkan osm_id. Wilayah pasar = wilayah dengan titik pusat terdekat."""
    sudah_ada = {
        p.osm_id: p
        for p in session.exec(select(Pasar).where(Pasar.osm_id.in_([d["osm_id"] for d in daftar]))).all()
    }
    tambah = perbarui = 0
    for data in {d["osm_id"]: d for d in daftar}.values():  # buang dobel di dalam satu impor
        wilayah = min(semua_wilayah, key=lambda w: hitung_jarak_km(data["lat"], data["lng"], w.lat, w.lng))
        pasar = sudah_ada.get(data["osm_id"])
        if pasar is None:
            pasar = Pasar(**data, wilayah_id=wilayah.id)
            tambah += 1
        else:
            pasar.sqlmodel_update({**data, "wilayah_id": wilayah.id})
            perbarui += 1
        session.add(pasar)
    session.commit()
    return tambah, perbarui


def main():
    from app.database import engine  # di sini, supaya tes bisa import fungsi di atas tanpa koneksi Neon

    elemen = ambil_dari_overpass(QUERY)
    daftar = [d for d in map(ubah_elemen_osm, elemen) if d]
    tradisional = sum(d["jenis"] == "tradisional" for d in daftar)
    print(f"{len(elemen)} tempat ditemukan, {len(daftar)} dipakai: "
          f"{tradisional} tradisional, {len(daftar) - tradisional} modern", flush=True)
    if "--coba" in sys.argv:
        return
    with Session(engine) as session:
        tambah, perbarui = simpan_pasar(session, daftar, session.exec(select(Wilayah)).all())
    print(f"selesai: tambah {tambah}, perbarui {perbarui} pasar")


if __name__ == "__main__":
    main()
