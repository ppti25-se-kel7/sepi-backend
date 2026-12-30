from datetime import date, timedelta
from typing import Literal

from fastapi import APIRouter, Query
from sqlmodel import Session, and_, col, func, select

from app.database import SessionDep
from app.errors import AppError, ErrorResponse
from app.models import (
    HargaDiPeta,
    HargaHarian,
    HargaPasar,
    Komoditas,
    KomoditasRingkas,
    PerbandinganHarga,
    PetaHarga,
    RiwayatKomoditas,
    RiwayatPasar,
    RiwayatWilayah,
    TitikHarga,
    Wilayah,
    WilayahRingkas,
)
from app.routers import prediksi

router = APIRouter(prefix="/prices", tags=["harga"])

BATAS_BASI = 45  # hari; harga yang lebih lama dari ini tidak lagi ditampilkan sebagai harga sekarang


def harga_asli_sejak(tanggal: date):
    """Syarat query yang sama untuk semua fungsi di bawah: bukan data contoh, dan tidak terlalu lama."""
    return and_(HargaHarian.sumber != "dummy", col(HargaHarian.tanggal) >= tanggal)


def harga_terbaru_wilayah(session: Session, wilayah_id: int, jenis_pasar: str) -> dict[int, int]:
    """Harga terbaru semua komoditas di satu wilayah: {komoditas_id: harga}."""
    daftar = session.exec(
        select(HargaHarian.komoditas_id, HargaHarian.harga)
        .where(
            HargaHarian.wilayah_id == wilayah_id,
            HargaHarian.jenis_pasar == jenis_pasar,
            harga_asli_sejak(prediksi.hari_ini() - timedelta(days=BATAS_BASI)),
        )
        .order_by(col(HargaHarian.tanggal))
    ).all()
    return dict(daftar)  # urut menaik, jadi yang tersisa di dict = tanggal paling baru


def susun_riwayat(titik: list[TitikHarga], hari: int) -> RiwayatPasar:
    """Ubah deret harga (urut menaik) menjadi harga terbaru, perubahan, dan riwayat untuk grafik."""
    if not titik:
        return RiwayatPasar(status="belum_tersedia")
    terbaru = titik[-1]
    awal = terbaru.tanggal - timedelta(days=hari)
    # PIHPS tidak terbit di hari libur, jadi ambil harga terakhir PADA atau SEBELUM tanggal awal
    sebelumnya = next((t.harga for t in reversed(titik) if t.tanggal <= awal), None)
    return RiwayatPasar(
        status="tersedia",
        harga=terbaru.harga,
        tanggal=terbaru.tanggal,
        harga_sebelumnya=sebelumnya,
        perubahan_persen=round((terbaru.harga / sebelumnya - 1) * 100, 1) if sebelumnya else None,
        riwayat=[t for t in titik if t.tanggal >= awal],
    )


def harga_terbaru(session: Session, komoditas_id: int, wilayah_id: int, jenis_pasar: str) -> HargaPasar:
    """Harga paling baru untuk satu jenis pasar. Kalau belum ada, harganya null (bukan 0)."""
    harga = session.exec(
        select(HargaHarian)
        .where(
            HargaHarian.komoditas_id == komoditas_id,
            HargaHarian.wilayah_id == wilayah_id,
            HargaHarian.jenis_pasar == jenis_pasar,
        )
        .order_by(col(HargaHarian.tanggal).desc())
    ).first()
    if harga is None:
        return HargaPasar(status="belum_tersedia")
    return HargaPasar(status="tersedia", harga=harga.harga, tanggal=harga.tanggal, sumber=harga.sumber)


@router.get(
    "",
    response_model=PerbandinganHarga,
    responses={
        404: {"model": ErrorResponse, "description": "`KOMODITAS_TIDAK_DITEMUKAN` atau `WILAYAH_TIDAK_DITEMUKAN`"},
        422: {"model": ErrorResponse, "description": "`INPUT_TIDAK_VALID`: parameter kurang"},
    },
)
def perbandingan_harga(komoditas: str, wilayah: str, session: SessionDep):
    """Harga terbaru pasar tradisional vs modern. `komoditas` = label (mis. `beras`), `wilayah` = kode (mis. `32.71`)."""
    data_komoditas = session.exec(select(Komoditas).where(Komoditas.label == komoditas)).first()
    if data_komoditas is None:
        raise AppError(404, "KOMODITAS_TIDAK_DITEMUKAN", "Komoditas tidak ditemukan")
    data_wilayah = session.exec(select(Wilayah).where(Wilayah.kode == wilayah)).first()
    if data_wilayah is None:
        raise AppError(404, "WILAYAH_TIDAK_DITEMUKAN", "Wilayah tidak ditemukan")

    return PerbandinganHarga(
        komoditas=KomoditasRingkas.model_validate(data_komoditas),
        wilayah=WilayahRingkas.model_validate(data_wilayah),
        tradisional=harga_terbaru(session, data_komoditas.id, data_wilayah.id, "tradisional"),
        modern=harga_terbaru(session, data_komoditas.id, data_wilayah.id, "modern"),
    )


@router.get(
    "/history",
    response_model=RiwayatWilayah,
    responses={
        404: {"model": ErrorResponse, "description": "`WILAYAH_TIDAK_DITEMUKAN`"},
        422: {"model": ErrorResponse, "description": "`INPUT_TIDAK_VALID`: parameter kurang atau `hari` di luar 7–90"},
    },
)
def riwayat_harga(
    wilayah: str,
    session: SessionDep,
    hari: int = Query(30, ge=7, le=90, description="Panjang riwayat, dihitung mundur dari harga terbaru"),
):
    """Harga terbaru, perubahan, dan riwayat semua komoditas di satu wilayah. Data contoh tidak ikut."""
    data_wilayah = session.exec(select(Wilayah).where(Wilayah.kode == wilayah)).first()
    if data_wilayah is None:
        raise AppError(404, "WILAYAH_TIDAK_DITEMUKAN", "Wilayah tidak ditemukan")

    hari_ini = prediksi.hari_ini()
    deret: dict[tuple[int, str], list[TitikHarga]] = {}
    for h in session.exec(
        select(HargaHarian)
        .where(
            HargaHarian.wilayah_id == data_wilayah.id,
            # + BATAS_BASI + 7: harga terbaru bisa terlambat, dan harga pembandingnya bisa jatuh di hari libur
            harga_asli_sejak(hari_ini - timedelta(days=hari + BATAS_BASI + 7)),
        )
        .order_by(col(HargaHarian.tanggal))
    ).all():
        deret.setdefault((h.komoditas_id, h.jenis_pasar), []).append(TitikHarga(tanggal=h.tanggal, harga=h.harga))

    def ringkas(komoditas_id: int, jenis_pasar: str) -> RiwayatPasar:
        titik = deret.get((komoditas_id, jenis_pasar), [])
        basi = titik and titik[-1].tanggal < hari_ini - timedelta(days=BATAS_BASI)
        return susun_riwayat([] if basi else titik, hari)

    return RiwayatWilayah(
        wilayah=WilayahRingkas.model_validate(data_wilayah),
        provinsi=data_wilayah.provinsi,
        hari=hari,
        komoditas=[
            RiwayatKomoditas(
                komoditas=KomoditasRingkas.model_validate(k),
                tradisional=ringkas(k.id, "tradisional"),
                modern=ringkas(k.id, "modern"),
            )
            for k in session.exec(select(Komoditas).order_by(Komoditas.nama)).all()
        ],
    )


@router.get(
    "/map",
    response_model=PetaHarga,
    responses={
        404: {"model": ErrorResponse, "description": "`KOMODITAS_TIDAK_DITEMUKAN`"},
        422: {"model": ErrorResponse, "description": "`INPUT_TIDAK_VALID`: `jenis_pasar` harus tradisional/modern"},
    },
)
def peta_harga(
    komoditas: str, session: SessionDep, jenis_pasar: Literal["tradisional", "modern"] = "tradisional"
):
    """Harga terbaru satu komoditas di semua wilayah, untuk mewarnai peta. Data contoh tidak ikut."""
    data_komoditas = session.exec(select(Komoditas).where(Komoditas.label == komoditas)).first()
    if data_komoditas is None:
        raise AppError(404, "KOMODITAS_TIDAK_DITEMUKAN", "Komoditas tidak ditemukan")

    syarat = and_(
        HargaHarian.komoditas_id == data_komoditas.id,
        HargaHarian.jenis_pasar == jenis_pasar,
        harga_asli_sejak(prediksi.hari_ini() - timedelta(days=BATAS_BASI)),
    )
    # tanggal terbaru tiap wilayah dulu, baru ambil barisnya (satu query untuk semua wilayah)
    terbaru = (
        select(HargaHarian.wilayah_id, func.max(HargaHarian.tanggal).label("tanggal"))
        .where(syarat)
        .group_by(HargaHarian.wilayah_id)
        .subquery()
    )
    harga = {
        h.wilayah_id: h
        for h in session.exec(
            select(HargaHarian)
            .join(
                terbaru,
                and_(HargaHarian.wilayah_id == terbaru.c.wilayah_id, HargaHarian.tanggal == terbaru.c.tanggal),
            )
            .where(syarat)
        ).all()
    }
    return PetaHarga(
        komoditas=KomoditasRingkas.model_validate(data_komoditas),
        jenis_pasar=jenis_pasar,
        wilayah=[
            HargaDiPeta(
                **w.model_dump(include={"kode", "nama", "provinsi", "lat", "lng"}),
                harga=harga[w.id].harga if w.id in harga else None,
                tanggal=harga[w.id].tanggal if w.id in harga else None,
            )
            for w in session.exec(select(Wilayah).order_by(Wilayah.kode)).all()
        ],
    )
