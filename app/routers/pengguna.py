from fastapi import APIRouter, Response
from sqlmodel import Field, Session, SQLModel, col, delete, select

from app.auth import PenggunaDep
from app.database import SessionDep
from app.errors import AppError, ErrorResponse
from app.models import Catatan, CatatanItem, Pengguna, PenggunaPublic, Wilayah, WilayahRingkas

router = APIRouter(prefix="/pengguna", tags=["pengguna"])

ERROR_LOGIN = {
    401: {"model": ErrorResponse, "description": "`BELUM_LOGIN` atau `TOKEN_TIDAK_VALID` (login ulang)"},
    503: {"model": ErrorResponse, "description": "`LOGIN_BELUM_DIATUR` atau `LAYANAN_LOGIN_TIDAK_TERSEDIA`"},
}


class PenggunaUbah(SQLModel):
    # semua opsional: hanya field yang dikirim yang diubah
    nama: str | None = Field(default=None, max_length=60)  # null / kosong = kembali ke nama akun Google
    wilayah: str | None = None  # kode kota utama, mis. "32.71"; null = kosongkan


def susun_profil(session: Session, pengguna: Pengguna) -> PenggunaPublic:
    wilayah = session.get(Wilayah, pengguna.wilayah_id) if pengguna.wilayah_id else None
    return PenggunaPublic(
        id=pengguna.id,
        email=pengguna.email,
        nama=pengguna.nama_tampilan or pengguna.nama,
        wilayah=WilayahRingkas.model_validate(wilayah) if wilayah else None,
        dibuat_pada=pengguna.dibuat_pada,
    )


@router.get("/saya", response_model=PenggunaPublic, responses=ERROR_LOGIN)
def profil_saya(session: SessionDep, pengguna: PenggunaDep):
    """Data user yang sedang login. Wajib kirim header `Authorization: Bearer <ID token Firebase>`."""
    return susun_profil(session, pengguna)


@router.patch(
    "/saya",
    response_model=PenggunaPublic,
    responses=ERROR_LOGIN | {404: {"model": ErrorResponse, "description": "`WILAYAH_TIDAK_DITEMUKAN`"}},
)
def ubah_profil(data: PenggunaUbah, session: SessionDep, pengguna: PenggunaDep):
    """Ubah nama tampilan atau kota utama. Hanya field yang dikirim yang diubah."""
    perubahan = data.model_dump(exclude_unset=True)
    if "nama" in perubahan:
        pengguna.nama_tampilan = (perubahan["nama"] or "").strip() or None
    if "wilayah" in perubahan:
        wilayah = None
        if perubahan["wilayah"] is not None:
            wilayah = session.exec(select(Wilayah).where(Wilayah.kode == perubahan["wilayah"])).first()
            if wilayah is None:
                raise AppError(404, "WILAYAH_TIDAK_DITEMUKAN", "Wilayah tidak ditemukan")
        pengguna.wilayah_id = wilayah.id if wilayah else None
    session.add(pengguna)
    session.commit()
    session.refresh(pengguna)
    return susun_profil(session, pengguna)


@router.delete("/saya", status_code=204, responses=ERROR_LOGIN)
def hapus_akun(session: SessionDep, pengguna: PenggunaDep):
    """Hapus data user yang login beserta semua catatan belanjanya. Tidak bisa dibatalkan.

    Akun Firebase-nya dihapus oleh aplikasi (web/Flutter) setelah ini berhasil.
    """
    id_catatan = select(Catatan.id).where(Catatan.pengguna_id == pengguna.id)
    session.exec(delete(CatatanItem).where(col(CatatanItem.catatan_id).in_(id_catatan)))
    session.exec(delete(Catatan).where(col(Catatan.pengguna_id) == pengguna.id))
    session.delete(pengguna)
    session.commit()
    return Response(status_code=204)
