from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter
from sqlmodel import col, select

from app.database import SessionDep
from app.errors import AppError, ErrorResponse
from app.models import (
    BahanResep,
    BahanResepHarga,
    Komoditas,
    KomoditasRingkas,
    Resep,
    ResepBahan,
    ResepBiaya,
    ResepHarian,
    Wilayah,
)
from app.routers import prediksi
from app.routers.harga import harga_terbaru_wilayah

router = APIRouter(prefix="/recipes", tags=["resep"])


def link_cookpad(nama_resep: str) -> str:
    """Link halaman pencarian Cookpad (Cookpad tidak punya API publik, jadi cukup dibuka di browser)."""
    return f"https://cookpad.com/id/cari/{quote(nama_resep.lower())}"


@router.get(
    "/today",
    response_model=ResepHarian,
    responses={404: {"model": ErrorResponse, "description": "`RESEP_TIDAK_DITEMUKAN`: belum ada data resep"}},
)
def resep_hari_ini(session: SessionDep):
    """Satu resep untuk hari ini. Berganti otomatis tiap hari (WIB), semua user mendapat resep yang sama."""
    semua_resep = session.exec(select(Resep).order_by(col(Resep.id))).all()
    if not semua_resep:
        raise AppError(404, "RESEP_TIDAK_DITEMUKAN", "Belum ada resep")

    tanggal = prediksi.hari_ini()
    resep = semua_resep[tanggal.toordinal() % len(semua_resep)]  # bergiliran: hari berikutnya = resep berikutnya

    bahan = session.exec(
        select(ResepBahan, Komoditas)
        .join(Komoditas, col(Komoditas.id) == col(ResepBahan.komoditas_id))
        .where(ResepBahan.resep_id == resep.id)
        .order_by(col(ResepBahan.jumlah).desc())
    ).all()
    return ResepHarian(
        id=resep.id,
        nama=resep.nama,
        deskripsi=resep.deskripsi,
        porsi=resep.porsi,
        waktu_menit=resep.waktu_menit,
        tanggal=tanggal,
        bahan=[BahanResep(komoditas=KomoditasRingkas.model_validate(k), jumlah=b.jumlah) for b, k in bahan],
        link_cookpad=link_cookpad(resep.nama),
    )


@router.get(
    "",
    response_model=list[ResepBiaya],
    responses={404: {"model": ErrorResponse, "description": "`WILAYAH_TIDAK_DITEMUKAN`"}},
)
def daftar_resep(
    session: SessionDep,
    wilayah: str | None = None,
    jenis_pasar: Literal["tradisional", "modern"] = "tradisional",
):
    """Semua resep, urut mulai dari resep hari ini. Isi `wilayah` (kode) untuk ikut menghitung biaya bahannya."""
    harga: dict[int, int] = {}
    if wilayah is not None:
        data_wilayah = session.exec(select(Wilayah).where(Wilayah.kode == wilayah)).first()
        if data_wilayah is None:
            raise AppError(404, "WILAYAH_TIDAK_DITEMUKAN", "Wilayah tidak ditemukan")
        harga = harga_terbaru_wilayah(session, data_wilayah.id, jenis_pasar)

    semua_resep = session.exec(select(Resep).order_by(col(Resep.id))).all()
    if not semua_resep:
        return []
    geser = prediksi.hari_ini().toordinal() % len(semua_resep)  # sama dengan /recipes/today

    bahan: dict[int, list[BahanResepHarga]] = {}
    for b, k in session.exec(
        select(ResepBahan, Komoditas)
        .join(Komoditas, col(Komoditas.id) == col(ResepBahan.komoditas_id))
        .order_by(col(ResepBahan.jumlah).desc())
    ).all():
        bahan.setdefault(b.resep_id, []).append(
            BahanResepHarga(
                komoditas=KomoditasRingkas.model_validate(k),
                jumlah=b.jumlah,
                harga=round(harga[k.id] * b.jumlah) if k.id in harga else None,
            )
        )

    hasil = []
    for r in [*semua_resep[geser:], *semua_resep[:geser]]:
        isi = bahan.get(r.id, [])
        ada_harga = [b.harga for b in isi if b.harga is not None]
        hasil.append(
            ResepBiaya(
                id=r.id,
                nama=r.nama,
                deskripsi=r.deskripsi,
                porsi=r.porsi,
                waktu_menit=r.waktu_menit,
                bahan=isi,
                perkiraan_biaya=sum(ada_harga) if ada_harga else None,
                bahan_tanpa_harga=[b.komoditas.nama for b in isi if b.harga is None],
                link_cookpad=link_cookpad(r.nama),
            )
        )
    return hasil
