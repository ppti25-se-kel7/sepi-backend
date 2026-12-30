from datetime import datetime, timedelta, timezone

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlmodel import select

from app import auth
from app.config import settings
from app.models import Catatan, CatatanItem, Pengguna, Wilayah

PROJECT_ID = "sepi-test"

# Pengganti kunci Google: pasangan kunci RSA buatan sendiri, jadi tes tidak butuh internet/akun Firebase.
KUNCI_PRIBADI = rsa.generate_private_key(public_exponent=65537, key_size=2048)
KUNCI_LAIN = rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(autouse=True)
def firebase_palsu(monkeypatch):
    monkeypatch.setattr(settings, "firebase_project_id", PROJECT_ID)
    monkeypatch.setattr(auth, "ambil_kunci_publik", lambda token: KUNCI_PRIBADI.public_key())


def buat_token(kunci=KUNCI_PRIBADI, project_id=PROJECT_ID, berlaku=timedelta(hours=1), **isi_tambahan):
    """Buat token mirip ID token Firebase."""
    sekarang = datetime.now(timezone.utc)
    isi = {
        "iss": f"https://securetoken.google.com/{project_id}",
        "aud": project_id,
        "sub": "uid-budi",
        "iat": sekarang - timedelta(minutes=1),
        "exp": sekarang + berlaku,
        "email": "budi@gmail.com",
        "name": "Budi",
        **isi_tambahan,
    }
    return jwt.encode(isi, kunci, algorithm="RS256")


def header(token):
    return {"Authorization": f"Bearer {token}"}


def test_tanpa_token(client):
    response = client.get("/pengguna/saya")
    assert response.status_code == 401
    assert response.json() == {"kode": "BELUM_LOGIN", "pesan": "Silakan login terlebih dahulu"}


def test_login_pertama_kali_membuat_pengguna(client, session):
    response = client.get("/pengguna/saya", headers=header(buat_token()))
    assert response.status_code == 200
    data = response.json()
    assert data["email"] == "budi@gmail.com"
    assert data["nama"] == "Budi"
    assert "firebase_uid" not in data
    assert session.exec(select(Pengguna)).one().firebase_uid == "uid-budi"


def test_login_ulang_tidak_dobel_dan_nama_diperbarui(client, session):
    client.get("/pengguna/saya", headers=header(buat_token()))
    response = client.get("/pengguna/saya", headers=header(buat_token(name="Budi Santoso")))
    assert response.json()["nama"] == "Budi Santoso"
    assert len(session.exec(select(Pengguna)).all()) == 1


@pytest.mark.parametrize(
    "token",
    [
        pytest.param(buat_token(berlaku=timedelta(minutes=-5)), id="kedaluwarsa"),
        pytest.param(buat_token(project_id="project-lain"), id="project-lain"),
        pytest.param(buat_token(kunci=KUNCI_LAIN), id="tanda-tangan-palsu"),
        pytest.param(buat_token(sub=""), id="tanpa-uid"),
        pytest.param("bukan-token", id="sembarang"),
    ],
)
def test_token_tidak_valid(client, session, token):
    response = client.get("/pengguna/saya", headers=header(token))
    assert response.status_code == 401
    assert response.json()["kode"] == "TOKEN_TIDAK_VALID"
    assert session.exec(select(Pengguna)).all() == []


def test_login_belum_diatur(client, monkeypatch):
    monkeypatch.setattr(settings, "firebase_project_id", "")
    response = client.get("/pengguna/saya", headers=header(buat_token()))
    assert response.status_code == 503
    assert response.json()["kode"] == "LOGIN_BELUM_DIATUR"


@pytest.fixture
def bogor(session):
    session.add(Wilayah(kode="32.71", nama="Kota Bogor", provinsi="Jawa Barat", lat=-6.5951, lng=106.7941))
    session.commit()


def test_ubah_kota_utama(client, bogor):
    kepala = header(buat_token())
    assert client.get("/pengguna/saya", headers=kepala).json()["wilayah"] is None
    data = client.patch("/pengguna/saya", json={"wilayah": "32.71"}, headers=kepala).json()
    assert data["wilayah"] == {"kode": "32.71", "nama": "Kota Bogor"}
    assert data["nama"] == "Budi"  # field yang tidak dikirim tidak berubah
    assert client.patch("/pengguna/saya", json={"wilayah": None}, headers=kepala).json()["wilayah"] is None


def test_nama_tampilan_tidak_tertimpa_nama_google(client):
    client.patch("/pengguna/saya", json={"nama": "  Budi Pasar "}, headers=header(buat_token()))
    data = client.get("/pengguna/saya", headers=header(buat_token(name="Budi Santoso"))).json()
    assert data["nama"] == "Budi Pasar"
    kosong = client.patch("/pengguna/saya", json={"nama": ""}, headers=header(buat_token(name="Budi Santoso")))
    assert kosong.json()["nama"] == "Budi Santoso"


def test_ubah_profil_salah(client):
    salah = client.patch("/pengguna/saya", json={"wilayah": "99.99"}, headers=header(buat_token()))
    assert (salah.status_code, salah.json()["kode"]) == (404, "WILAYAH_TIDAK_DITEMUKAN")
    assert client.patch("/pengguna/saya", json={"nama": "Budi"}).status_code == 401


def test_hapus_akun_hanya_menghapus_milik_sendiri(client, session):
    budi, ani = header(buat_token()), header(buat_token(sub="uid-ani", name="Ani"))
    for kepala in (budi, ani):
        catatan = client.post("/catatan", json={"judul": "Belanja"}, headers=kepala).json()
        barang = {"nama": "Sabun", "jumlah": 1, "satuan": "botol"}
        client.post(f"/catatan/{catatan['id']}/item", json=barang, headers=kepala)

    assert client.delete("/pengguna/saya", headers=budi).status_code == 204
    assert [p.firebase_uid for p in session.exec(select(Pengguna)).all()] == ["uid-ani"]
    assert len(session.exec(select(Catatan)).all()) == 1
    assert len(session.exec(select(CatatanItem)).all()) == 1
    assert len(client.get("/catatan", headers=ani).json()) == 1


def test_hapus_akun_tanpa_login(client):
    assert client.delete("/pengguna/saya").status_code == 401
