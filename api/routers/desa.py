
from fastapi import APIRouter, HTTPException
from sqlalchemy import text
from rapidfuzz import process, fuzz

from etl.common.db import get_engine

router = APIRouter()
engine = get_engine()


# ============================================================
# 1. DAFTAR KABUPATEN / KOTA
# ============================================================

@router.get("/kabupaten")
def get_kabupaten():

    query = text("""
        SELECT DISTINCT kabupaten_kota
        FROM bronze.desa_raw
        WHERE kabupaten_kota IS NOT NULL
        ORDER BY kabupaten_kota
    """)

    try:
        with engine.connect() as conn:
            rows = conn.execute(query).mappings().all()

        return {
            "status": "success",
            "total": len(rows),
            "data": [dict(row) for row in rows]
        }

    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Gagal mengambil data kabupaten: {str(exc)}"
        )


# ============================================================
# 2. RINGKASAN STATUS BERLANGGANAN
# ============================================================

@router.get("/summary")
def get_desa_summary(kabupaten_kota: str):

    query = text("""
        SELECT
            COUNT(*) FILTER (
                WHERE UPPER(TRIM(status_berlangganan))
                    = 'BELUM BERLANGGANAN'
            ) AS belum_berlangganan,

            COUNT(*) FILTER (
                WHERE UPPER(TRIM(status_berlangganan))
                    = 'SUDAH BERLANGGANAN'
            ) AS sudah_berlangganan,

            COUNT(*) AS total_desa

        FROM bronze.desa_raw
        WHERE kabupaten_kota = :kabupaten_kota
    """)

    try:
        with engine.connect() as conn:
            row = conn.execute(
                query,
                {"kabupaten_kota": kabupaten_kota}
            ).mappings().first()

        if row is None or row["total_desa"] == 0:
            raise HTTPException(
                status_code=404,
                detail="Data kabupaten/kota tidak ditemukan."
            )

        return {
            "status": "success",
            "kabupaten_kota": kabupaten_kota,
            "data": dict(row)
        }

    except HTTPException:
        raise

    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Gagal mengambil ringkasan desa: {str(exc)}"
        )


# ============================================================
# 3. DAFTAR KECAMATAN
# ============================================================

@router.get("/kecamatan")
def get_kecamatan(
    kabupaten_kota: str,
    status_berlangganan: str
):

    query = text("""
        SELECT DISTINCT kecamatan
        FROM bronze.desa_raw
        WHERE
            kabupaten_kota = :kabupaten_kota
            AND status_berlangganan = :status_berlangganan
            AND kecamatan IS NOT NULL
        ORDER BY kecamatan
    """)

    try:
        with engine.connect() as conn:
            rows = conn.execute(
                query,
                {
                    "kabupaten_kota": kabupaten_kota,
                    "status_berlangganan": status_berlangganan
                }
            ).mappings().all()

        return {
            "status": "success",
            "total": len(rows),
            "data": [dict(row) for row in rows]
        }

    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Gagal mengambil data kecamatan: {str(exc)}"
        )


# 4. DAFTAR DESA BERDASARKAN STATUS DAN KECAMATAN
@router.get("/list")
def get_desa_list(
    kabupaten_kota: str,
    status: str,
    kecamatan: str = None,
    page: int = 1,
    limit: int = 5
):
    # Validasi status
    status = status.strip().upper()

    if status not in ["BELUM BERLANGGANAN", "SUDAH BERLANGGANAN"]:
        raise HTTPException(
            status_code=400,
            detail="Status harus BELUM BERLANGGANAN atau SUDAH BERLANGGANAN."
        )

    # Validasi pagination
    if page < 1 or limit < 1:
        raise HTTPException(
            status_code=400,
            detail="Page dan limit harus lebih besar dari 0."
        )

    # Query dasar
    query = """
        SELECT
            desa_kelurahan,
            kecamatan,
            kabupaten_kota,
            status_berlangganan
        FROM bronze.desa_raw
        WHERE
            kabupaten_kota = :kabupaten_kota
            AND UPPER(TRIM(status_berlangganan)) = :status
    """

    params = {
        "kabupaten_kota": kabupaten_kota,
        "status": status
    }

    # Filter kecamatan jika dipilih
    if kecamatan and kecamatan.strip().upper() != "SEMUA KECAMATAN":
        query += " AND kecamatan = :kecamatan"
        params["kecamatan"] = kecamatan

    # Hitung total data
    count_query = text(f"""
        SELECT COUNT(*)
        FROM ({query}) AS filtered_desa
    """)

    # Ambil data sesuai halaman
    offset = (page - 1) * limit

    data_query = text(f"""
        {query}
        ORDER BY kecamatan, desa_kelurahan
        LIMIT :limit OFFSET :offset
    """)

    params["limit"] = limit
    params["offset"] = offset

    try:
        with engine.connect() as conn:
            total = conn.execute(
                count_query,
                {
                    "kabupaten_kota": params["kabupaten_kota"],
                    "status": params["status"],
                    **(
                        {"kecamatan": params["kecamatan"]}
                        if "kecamatan" in params else {}
                    )
                }
            ).scalar()

            rows = conn.execute(
                data_query,
                params
            ).mappings().all()

        return {
            "status": "success",
            "kabupaten_kota": kabupaten_kota,
            "status_berlangganan": status,
            "kecamatan": kecamatan or "SEMUA KECAMATAN",
            "pagination": {
                "page": page,
                "limit": limit,
                "total_data": total,
                "total_pages": (total + limit - 1) // limit
            },
            "data": [dict(row) for row in rows]
        }

    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Gagal mengambil daftar desa: {str(exc)}"
        )


# ============================================================
# 5. PENCARIAN DESA BERDASARKAN NAMA + FUZZY MATCHING
# ============================================================

@router.get("/search")
def search_desa(nama: str):

    # Normalisasi input pengguna
    nama = " ".join(nama.strip().split())

    if not nama:
        raise HTTPException(
            status_code=400,
            detail="Nama desa tidak boleh kosong."
        )

    try:
        with engine.connect() as conn:

            # 1. Cari nama desa yang sama tanpa membedakan
            # huruf besar dan kecil
            exact_query = text("""
                SELECT
                    desa_kelurahan,
                    kecamatan,
                    kabupaten_kota,
                    status_berlangganan
                FROM bronze.desa_raw
                WHERE LOWER(TRIM(desa_kelurahan))
                    = LOWER(:nama)
                ORDER BY kabupaten_kota, kecamatan
            """)

            exact_rows = conn.execute(
                exact_query,
                {"nama": nama}
            ).mappings().all()

            # Jika ditemukan, langsung kembalikan hasil
            if exact_rows:
                return {
                    "status": "success",
                    "match_type": "exact",
                    "query": nama,
                    "total": len(exact_rows),
                    "data": [dict(row) for row in exact_rows],
                    "suggestions": []
                }

            # 2. Jika tidak ditemukan, ambil daftar
            # nama desa unik untuk pencarian typo
            names_query = text("""
                SELECT DISTINCT desa_kelurahan
                FROM bronze.desa_raw
                WHERE desa_kelurahan IS NOT NULL
            """)

            names = conn.execute(
                names_query
            ).scalars().all()

        # 3. Cari nama desa yang paling mirip
        suggestions = process.extract(
            nama,
            names,
            scorer=fuzz.WRatio,
            limit=5,
            score_cutoff=70
        )

        suggestion_list = [
            {
                "nama_desa": result[0],
                "similarity": round(result[1], 2)
            }
            for result in suggestions
        ]

        return {
            "status": "success",
            "match_type": "suggestion" if suggestion_list else "not_found",
            "query": nama,
            "total": 0,
            "data": [],
            "suggestions": suggestion_list
        }

    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Gagal mencari data desa: {str(exc)}"
        )

