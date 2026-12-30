from datetime import date, timedelta

import pytest

from app.models import HargaHarian, Komoditas, Wilayah
from app.routers import prediksi

HARI_INI = date(2026, 12, 30)


@pytest.fixture
def isi(session, monkeypatch):
    """Dua komoditas dan dua kota. isi(komoditas, wilayah, {hari_lalu: harga}) menambah harga."""
    monkeypatch.setattr(prediksi, "hari_ini", lambda: HARI_INI)
    data = {
        "cabai": Komoditas(label="cabai_merah", nama="Cabai Merah", satuan="kg"),
        "tepung": Komoditas(label="tepung_terigu", nama="Tepung Terigu", satuan="kg"),
        "bogor": Wilayah(kode="32.71", nama="Kota Bogor", provinsi="Jawa Barat", lat=-6.5951, lng=106.7941),
        "depok": Wilayah(kode="32.76", nama="Kota Depok", provinsi="Jawa Barat", lat=-6.3942, lng=106.8227),
    }
    session.add_all(data.values())
    session.commit()

    def tambah(komoditas, wilayah, harga, jenis_pasar="tradisional", sumber="PIHPS"):
        session.add_all(
            HargaHarian(
                tanggal=HARI_INI - timedelta(days=lalu),
                komoditas_id=data[komoditas].id,
                wilayah_id=data[wilayah].id,
                jenis_pasar=jenis_pasar,
                harga=nilai,
                sumber=sumber,
            )
            for lalu, nilai in harga.items()
        )
        session.commit()

    return tambah


def ambil_cabai(client, **params):
    response = client.get("/prices/history", params={"wilayah": "32.71", **params})
    assert response.status_code == 200
    return next(k for k in response.json()["komoditas"] if k["komoditas"]["label"] == "cabai_merah")


def test_riwayat_harga_terbaru_dan_perubahan(client, isi):
    # 30 hari sebelum harga terbaru (hari ke-1) = hari ke-31, tapi libur → dipakai hari ke-33
    isi("cabai", "bogor", {40: 40000, 33: 50000, 20: 60000, 1: 75000})
    cabai = ambil_cabai(client)["tradisional"]
    assert (cabai["status"], cabai["harga"], cabai["tanggal"]) == ("tersedia", 75000, "2026-12-29")
    assert (cabai["harga_sebelumnya"], cabai["perubahan_persen"]) == (50000, 50.0)
    assert [t["harga"] for t in cabai["riwayat"]] == [60000, 75000]  # hanya 30 hari terakhir, urut menaik


def test_riwayat_belum_ada_pembanding(client, isi):
    isi("cabai", "bogor", {5: 60000, 1: 75000})
    cabai = ambil_cabai(client)["tradisional"]
    assert (cabai["harga_sebelumnya"], cabai["perubahan_persen"]) == (None, None)


def test_riwayat_tanpa_data_contoh_dan_data_basi(client, isi):
    isi("cabai", "bogor", {1: 99999}, sumber="dummy")
    isi("cabai", "bogor", {50: 80000}, jenis_pasar="modern")  # lebih lama dari 45 hari
    cabai = ambil_cabai(client)
    kosong = {"status": "belum_tersedia", "harga": None, "tanggal": None, "harga_sebelumnya": None,
              "perubahan_persen": None, "riwayat": []}
    assert cabai["tradisional"] == kosong
    assert cabai["modern"] == kosong


def test_riwayat_input_salah(client, isi):
    assert client.get("/prices/history", params={"wilayah": "99.99"}).json()["kode"] == "WILAYAH_TIDAK_DITEMUKAN"
    assert client.get("/prices/history", params={"wilayah": "32.71", "hari": 365}).status_code == 422


def test_peta_harga_terbaru_semua_wilayah(client, isi):
    isi("cabai", "bogor", {3: 70000, 1: 75000})
    isi("cabai", "bogor", {1: 110000}, jenis_pasar="modern")  # jenis pasar lain tidak boleh tercampur
    isi("cabai", "depok", {1: 99999}, sumber="dummy")
    response = client.get("/prices/map", params={"komoditas": "cabai_merah"})
    assert response.status_code == 200
    data = response.json()
    assert (data["komoditas"]["label"], data["jenis_pasar"]) == ("cabai_merah", "tradisional")
    assert data["wilayah"] == [
        {"kode": "32.71", "nama": "Kota Bogor", "provinsi": "Jawa Barat", "lat": -6.5951, "lng": 106.7941,
         "harga": 75000, "tanggal": "2026-12-29"},
        {"kode": "32.76", "nama": "Kota Depok", "provinsi": "Jawa Barat", "lat": -6.3942, "lng": 106.8227,
         "harga": None, "tanggal": None},
    ]


def test_peta_input_salah(client, isi):
    assert client.get("/prices/map", params={"komoditas": "emas"}).json()["kode"] == "KOMODITAS_TIDAK_DITEMUKAN"
    salah = client.get("/prices/map", params={"komoditas": "cabai_merah", "jenis_pasar": "online"})
    assert salah.status_code == 422
