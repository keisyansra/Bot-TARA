from fastapi import APIRouter, Query
import psycopg2
from psycopg2.extras import RealDictCursor
import os

router = APIRouter()


def get_conn():
    return psycopg2.connect(os.getenv("DATABASE_URL"))


def _jalankan_notaris_search(kata_kunci: str, wilayah: str | None = None) -> dict:
    """
    Pencarian Master Notaris (by nama bisnis, alamat, kelurahan/kecamatan, atau wilayah/telda):
    1. Master notaris dari bronze.notaris_raw (lengkap dengan Google Maps URL, ODP terdekat, telepon).
    2. Status mapping final dari gold.ps_notaris_final (relasi notaris_id).
    3. Kandidat pending dari silver.ps_notaris_match (relasi candidate_notaris_ids).
    """
    keyword = f"%{kata_kunci.strip()}%"
    wilayah_pattern = f"%{wilayah.strip()}%" if wilayah and wilayah.strip() else None

    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            sql = """
                SELECT
                    notaris_id,
                    nama_bisnis,
                    kategori,
                    alamat_lengkap,
                    kelurahan_desa,
                    kecamatan,
                    kabupaten_kota,
                    new_telda,
                    witel,
                    telepon,
                    google_maps_url,
                    odp_name,
                    progress,
                    hasil_fu
                FROM bronze.notaris_raw
                WHERE (
                    nama_bisnis ILIKE %s
                    OR alamat_lengkap ILIKE %s
                    OR COALESCE(kelurahan_desa, '') ILIKE %s
                    OR COALESCE(kecamatan, '') ILIKE %s
                    OR COALESCE(kabupaten_kota, '') ILIKE %s
                    OR COALESCE(new_telda, '') ILIKE %s
                )
            """
            params = [keyword, keyword, keyword, keyword, keyword, keyword]

            if wilayah_pattern:
                sql += """
                    AND (
                        COALESCE(kabupaten_kota, '') ILIKE %s
                        OR COALESCE(new_telda, '') ILIKE %s
                        OR COALESCE(datel, '') ILIKE %s
                        OR COALESCE(alamat_lengkap, '') ILIKE %s
                    )
                """
                params.extend([wilayah_pattern, wilayah_pattern, wilayah_pattern, wilayah_pattern])

            sql += " ORDER BY nama_bisnis ASC LIMIT 30"
            cur.execute(sql, tuple(params))
            notaris_list = cur.fetchall()

            results = []
            for n in notaris_list:
                nid = int(n["notaris_id"])

                # 1. Cek pelanggan ter-mapping final di Gold
                cur.execute("""
                    SELECT DISTINCT
                        customer_name,
                        customer_address,
                        package_name,
                        mapping_source
                    FROM gold.ps_notaris_final
                    WHERE notaris_id = %s
                    ORDER BY customer_name ASC
                """, (nid,))
                gold_rows = cur.fetchall()

                final_customers = [
                    {
                        "customer_name": (r["customer_name"] or "-").strip(),
                        "customer_address": r["customer_address"] or "-",
                        "package_name": r["package_name"] or "-",
                        "status_berlangganan": "SUDAH BERLANGGANAN",
                        "mapping_source": r["mapping_source"] or "FINAL",
                    }
                    for r in gold_rows
                ]

                # 2. Cek kandidat pending di Silver
                cur.execute("""
                    SELECT DISTINCT
                        ps_notaris_id,
                        customer_name,
                        install_address,
                        match_status,
                        candidate_notaris_ids
                    FROM silver.ps_notaris_match
                    WHERE match_status IN ('AMBIGU', 'PERLU_REVIEW')
                      AND COALESCE(verification_status, 'PENDING') = 'PENDING'
                      AND candidate_notaris_ids @> %s::jsonb
                    ORDER BY customer_name ASC
                """, (f"[{nid}]",))
                silver_rows = cur.fetchall()

                pending_customers = [
                    {
                        "customer_name": r["customer_name"] or "-",
                        "customer_address": r["install_address"] or "-",
                        "status_berlangganan": "BELUM BERLANGGANAN",
                        "match_status": r["match_status"],
                        "total_candidates": len(r["candidate_notaris_ids"] or []),
                    }
                    for r in silver_rows
                ]

                status_efektif = "SUDAH BERLANGGANAN" if len(final_customers) > 0 else "BELUM BERLANGGANAN"

                results.append({
                    "notaris_id": nid,
                    "nama_bisnis": n["nama_bisnis"] or "-",
                    "kategori": n["kategori"] or "Notary public",
                    "alamat_lengkap": n["alamat_lengkap"] or "-",
                    "kelurahan_desa": n["kelurahan_desa"] or "-",
                    "kecamatan": n["kecamatan"] or "-",
                    "kabupaten_kota": n["kabupaten_kota"] or "-",
                    "new_telda": n["new_telda"] or "-",
                    "telepon": n["telepon"] or "-",
                    "google_maps_url": n["google_maps_url"] or "",
                    "odp_name": n["odp_name"] or "-",
                    "progress": n["progress"] or "-",
                    "hasil_fu": n["hasil_fu"] or "-",
                    "status_berlangganan": status_efektif,
                    "final_customers": final_customers,
                    "pending_customers": pending_customers,
                    "needs_admin_verification": len(pending_customers) > 0,
                })

            return {"count": len(results), "results": results}
    finally:
        conn.close()


def _jalankan_ps_notaris_search(kata_kunci: str) -> dict:
    """
    Pencarian langsung pada data realisasi pasang baru (bronze.ps_notaris_raw).
    """
    keyword = f"%{kata_kunci.strip()}%"
    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("""
                SELECT DISTINCT
                    customer_name,
                    COALESCE(NULLIF(TRIM(install_address), '-'), customer_address, '-') AS alamat,
                    package_name,
                    new_telda,
                    order_date
                FROM bronze.ps_notaris_raw
                WHERE customer_name ILIKE %s
                   OR COALESCE(install_address, '') ILIKE %s
                   OR COALESCE(customer_address, '') ILIKE %s
                ORDER BY customer_name ASC
                LIMIT 25
            """, (keyword, keyword, keyword))
            rows = cur.fetchall()

            return {
                "count": len(rows),
                "results": [
                    {
                        "customer_name": r["customer_name"] or "-",
                        "customer_address": r["alamat"] or "-",
                        "package_name": r["package_name"] or "-",
                        "new_telda": r["new_telda"] or "-",
                        "order_date": r["order_date"] or "-",
                    }
                    for r in rows
                ],
            }
    finally:
        conn.close()


@router.get("/search")
def search_notaris(
    q: str = Query(..., min_length=1),
    wilayah: str | None = Query(None),
):
    return _jalankan_notaris_search(q, wilayah)


@router.get("/customer-search")
def search_ps_notaris(keyword: str = Query(..., min_length=1)):
    return _jalankan_ps_notaris_search(keyword)