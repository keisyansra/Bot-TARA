from fastapi import APIRouter, Query
import psycopg2
from psycopg2.extras import RealDictCursor
import os

router = APIRouter()


def get_conn():
    return psycopg2.connect(os.getenv("DATABASE_URL"))


def _jalankan_location_search(kata_kunci: str) -> dict:
    """
    Pencarian Berdasarkan Lokasi (Desa/Kelurahan):
    1. Master desa dari bronze.desa_raw (semua wilayah dengan nama sama ditampilkan terpisah).
    2. Pelanggan mapping final dari gold.ps_desa_final (relasi desa_id) + pelanggan eksisting
       dari bronze.desa_raw jika master desa sudah SUDAH BERLANGGANAN.
    3. Pelanggan kandidat pending dari silver.ps_desa_match (relasi presisi via candidate_desa_ids).
    """
    keyword = f"%{kata_kunci.strip()}%"
    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            # 1. Master data desa dari Bronze
            cur.execute("""
                SELECT
                    id,
                    desa_kelurahan,
                    kecamatan,
                    kabupaten_kota,
                    alamat,
                    status_berlangganan,
                    nama_pelanggan
                FROM bronze.desa_raw
                WHERE desa_kelurahan ILIKE %s
                ORDER BY desa_kelurahan ASC, kabupaten_kota ASC, kecamatan ASC
                LIMIT 20
            """, (keyword,))
            desa_list = cur.fetchall()

            results = []
            for d in desa_list:
                desa_id = int(d["id"])
                nama_desa = d["desa_kelurahan"]
                status_master = (d["status_berlangganan"] or "").strip().upper()
                pelanggan_master = (d["nama_pelanggan"] or "").strip()

                # 2. Pelanggan dengan mapping final dari Gold
                cur.execute("""
                    SELECT DISTINCT
                        customer_name,
                        customer_address,
                        mapping_source
                    FROM gold.ps_desa_final
                    WHERE desa_id = %s
                    ORDER BY customer_name ASC
                """, (desa_id,))
                gold_rows = cur.fetchall()

                final_customers = []
                seen_names = set()

                for r in gold_rows:
                    cname = (r["customer_name"] or "-").strip()
                    seen_names.add(cname.upper())
                    final_customers.append({
                        "customer_name": cname,
                        "customer_address": r["customer_address"] or "-",
                        "status_berlangganan": "SUDAH BERLANGGANAN",
                        "mapping_source": r["mapping_source"] or "FINAL",
                    })

                # Jika di master DATA DESA statusnya memang SUDAH BERLANGGANAN,
                # tampilkan juga nama/nomor pelanggan eksisting dari kolom nama_pelanggan
                if status_master == "SUDAH BERLANGGANAN":
                    if pelanggan_master and pelanggan_master.upper() not in seen_names:
                        final_customers.append({
                            "customer_name": pelanggan_master,
                            "customer_address": d["alamat"] or "-",
                            "status_berlangganan": "SUDAH BERLANGGANAN",
                            "mapping_source": "MASTER_DATA_DESA",
                        })
                    elif not final_customers:
                        final_customers.append({
                            "customer_name": f"Kantor Desa/Kel. {nama_desa}",
                            "customer_address": d["alamat"] or "-",
                            "status_berlangganan": "SUDAH BERLANGGANAN",
                            "mapping_source": "MASTER_DATA_DESA",
                        })

                # 3. Pelanggan kandidat yang masih menunggu verifikasi admin di Silver
                cur.execute("""
                    SELECT DISTINCT
                        ps_desa_id,
                        customer_name,
                        customer_address,
                        match_status,
                        candidate_desa_ids
                    FROM silver.ps_desa_match
                    WHERE match_status IN ('AMBIGU', 'PERLU_REVIEW')
                      AND COALESCE(verification_status, 'PENDING') = 'PENDING'
                      AND (
                          candidate_desa_ids @> %s::jsonb
                          OR nama_matched_desa_id = %s
                          OR alamat_matched_desa_id = %s
                      )
                    ORDER BY customer_name ASC
                """, (f"[{desa_id}]", desa_id, desa_id))
                silver_rows = cur.fetchall()
                pending_customers = [
                    {
                        "customer_name": r["customer_name"] or "-",
                        "customer_address": r["customer_address"] or "-",
                        "status_berlangganan": "BELUM BERLANGGANAN",
                        "match_status": r["match_status"],
                        "total_candidates": len(r["candidate_desa_ids"] or []),
                    }
                    for r in silver_rows
                ]

                # Status efektif desa: SUDAH BERLANGGANAN jika master sudah berlangganan
                # atau sudah punya pelanggan ter-mapping final di Gold
                is_subscribed = (status_master == "SUDAH BERLANGGANAN") or (len(final_customers) > 0)
                status_efektif = "SUDAH BERLANGGANAN" if is_subscribed else "BELUM BERLANGGANAN"

                results.append({
                    "desa_id": desa_id,
                    "nama_desa": nama_desa,
                    "kecamatan": d["kecamatan"] or "-",
                    "kab_kota": d["kabupaten_kota"] or "-",
                    "status_berlangganan_sumber": status_efektif,
                    "final_customers": final_customers,
                    "pending_customers": pending_customers,
                    "needs_admin_verification": len(pending_customers) > 0,
                    "pending_count": len(pending_customers),
                })

            return {"count": len(results), "results": results}
    finally:
        conn.close()


def _jalankan_customer_search(kata_kunci: str) -> dict:
    """
    Pencarian Berdasarkan Nama/Alamat Pelanggan:
    HANYA membaca dari bronze.ps_desa_raw (customer_name & customer_address).
    Tidak menyentuh tabel Silver maupun Gold.
    """
    keyword = f"%{kata_kunci.strip()}%"
    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("""
                SELECT DISTINCT
                    customer_name,
                    customer_address
                FROM bronze.ps_desa_raw
                WHERE customer_name ILIKE %s
                   OR customer_address ILIKE %s
                ORDER BY customer_name ASC
                LIMIT 25
            """, (keyword, keyword))
            rows = cur.fetchall()

            return {
                "count": len(rows),
                "results": [
                    {
                        "customer_name": r["customer_name"] or "-",
                        "customer_address": r["customer_address"] or "-",
                    }
                    for r in rows
                ],
            }
    finally:
        conn.close()


@router.get("/location-search")
def location_search(nama: str = Query(..., min_length=1)):
    return _jalankan_location_search(nama)


@router.get("/customer-search")
def customer_search(keyword: str = Query(..., min_length=1)):
    return _jalankan_customer_search(keyword)


# Alias kompatibilitas untuk pemanggil lama
@router.get("/search-location")
def search_by_location_alias(q: str = Query(..., min_length=1)):
    return _jalankan_location_search(q)


@router.get("/search-customer")
def search_by_customer_alias(q: str = Query(..., min_length=1)):
    return _jalankan_customer_search(q)