"""
Membangun gold.ps_desa_final dari silver.ps_desa_match.

Prioritas penentuan desa:
1. Hasil verifikasi admin (VERIFIED).
2. Hasil automatic matching (UNIK) yang tidak ditolak admin.

Setiap data yang masuk ke Gold berstatus SUDAH BERLANGGANAN.
Data yang masih AMBIGU, PERLU_REVIEW, REJECTED, atau tanpa desa valid
tidak dimasukkan ke Gold.

Usage:
    python -m etl.gold.build_ps_desa
"""

import uuid
import pandas as pd
from sqlalchemy import text

from etl.common.db import get_engine

STAGING_TABLE = "_stg_ps_desa_final"


def buat_tabel_gold(engine):
    """Membuat tabel Gold jika belum tersedia dan memastikan kolom status_berlangganan ada."""
    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS gold.ps_desa_final (
                ps_desa_id BIGINT PRIMARY KEY,
                customer_name TEXT,
                customer_address TEXT,
                desa_id BIGINT NOT NULL,
                desa_kelurahan TEXT,
                kecamatan TEXT,
                kabupaten_kota TEXT,
                status_berlangganan TEXT DEFAULT 'SUDAH BERLANGGANAN',
                mapping_source TEXT NOT NULL,
                match_status TEXT,
                verification_status TEXT,
                batch_id TEXT,
                calculated_at TIMESTAMPTZ DEFAULT NOW(),

                CONSTRAINT fk_ps_desa_final_desa
                    FOREIGN KEY (desa_id)
                    REFERENCES bronze.desa_raw(id)
            );
        """))

        conn.execute(text("""
            ALTER TABLE gold.ps_desa_final
            ADD COLUMN IF NOT EXISTS status_berlangganan TEXT DEFAULT 'SUDAH BERLANGGANAN';
        """))


def load_candidates(engine) -> pd.DataFrame:
    """
    Mengambil PS DESA yang sudah memiliki desa terpilih final
    dan memastikan relasi desa_id valid pada bronze.desa_raw.
    """
    query = """
        WITH kandidat_silver AS (
            SELECT
                p.ps_desa_id,
                p.customer_name,
                p.customer_address,

                CASE
                    WHEN p.verification_status = 'VERIFIED'
                        THEN p.verified_desa_id
                    WHEN p.match_status = 'UNIK'
                         AND COALESCE(p.verification_status, 'NOT_REQUIRED') <> 'REJECTED'
                        THEN p.matched_desa_id
                END AS desa_id,

                CASE
                    WHEN p.verification_status = 'VERIFIED'
                        THEN 'ADMIN_VERIFIED'
                    WHEN p.match_status = 'UNIK'
                         AND COALESCE(p.verification_status, 'NOT_REQUIRED') <> 'REJECTED'
                        THEN 'AUTO_MATCH'
                END AS mapping_source,

                p.match_status,
                p.verification_status

            FROM silver.ps_desa_match p
            WHERE (
                (
                    p.verification_status = 'VERIFIED'
                    AND p.verified_desa_id IS NOT NULL
                )
                OR
                (
                    p.match_status = 'UNIK'
                    AND p.matched_desa_id IS NOT NULL
                    AND COALESCE(p.verification_status, 'NOT_REQUIRED') <> 'REJECTED'
                )
            )
        )
        SELECT
            k.ps_desa_id,
            k.customer_name,
            k.customer_address,
            d.id AS desa_id,
            d.desa_kelurahan,
            d.kecamatan,
            d.kabupaten_kota,
            'SUDAH BERLANGGANAN' AS status_berlangganan,
            k.mapping_source,
            k.match_status,
            k.verification_status
        FROM kandidat_silver k
        INNER JOIN bronze.desa_raw d
            ON d.id = k.desa_id
        ORDER BY k.ps_desa_id ASC
    """

    return pd.read_sql(query, engine)


def upsert_gold(df: pd.DataFrame, engine, batch_id: str):
    """Menyimpan hasil ke Gold secara aman menggunakan staging dan upsert."""
    if df.empty:
        raise ValueError(
            "Proses dibatalkan: tidak ada kandidat valid dari Silver untuk masuk ke Gold. "
            "Data existing pada gold.ps_desa_final dipertahankan."
        )

    df = df.copy()
    df["batch_id"] = batch_id

    kolom = [
        "ps_desa_id",
        "customer_name",
        "customer_address",
        "desa_id",
        "desa_kelurahan",
        "kecamatan",
        "kabupaten_kota",
        "status_berlangganan",
        "mapping_source",
        "match_status",
        "verification_status",
        "batch_id",
    ]

    df = df[kolom]

    with engine.begin() as conn:
        df.to_sql(
            STAGING_TABLE,
            con=conn,
            schema="gold",
            if_exists="replace",
            index=False,
        )

        conn.execute(text("""
            INSERT INTO gold.ps_desa_final AS target (
                ps_desa_id,
                customer_name,
                customer_address,
                desa_id,
                desa_kelurahan,
                kecamatan,
                kabupaten_kota,
                status_berlangganan,
                mapping_source,
                match_status,
                verification_status,
                batch_id,
                calculated_at
            )
            SELECT
                ps_desa_id,
                customer_name,
                customer_address,
                desa_id,
                desa_kelurahan,
                kecamatan,
                kabupaten_kota,
                status_berlangganan,
                mapping_source,
                match_status,
                verification_status,
                batch_id,
                NOW()
            FROM gold._stg_ps_desa_final

            ON CONFLICT (ps_desa_id)
            DO UPDATE SET
                customer_name = EXCLUDED.customer_name,
                customer_address = EXCLUDED.customer_address,
                desa_id = EXCLUDED.desa_id,
                desa_kelurahan = EXCLUDED.desa_kelurahan,
                kecamatan = EXCLUDED.kecamatan,
                kabupaten_kota = EXCLUDED.kabupaten_kota,
                status_berlangganan = EXCLUDED.status_berlangganan,
                mapping_source = EXCLUDED.mapping_source,
                match_status = EXCLUDED.match_status,
                verification_status = EXCLUDED.verification_status,
                batch_id = EXCLUDED.batch_id,
                calculated_at = NOW();
        """))

        # Hapus hanya data yang sudah tidak lagi memenuhi syarat mapping final
        conn.execute(text("""
            DELETE FROM gold.ps_desa_final
            WHERE ps_desa_id NOT IN (
                SELECT ps_desa_id
                FROM gold._stg_ps_desa_final
            );
        """))

        conn.execute(text("""
            DROP TABLE IF EXISTS gold._stg_ps_desa_final;
        """))


def print_stats(engine):
    """Menampilkan ringkasan data Gold."""
    with engine.connect() as conn:
        total = conn.execute(text("""
            SELECT COUNT(*)
            FROM gold.ps_desa_final
        """)).scalar()

        rows = conn.execute(text("""
            SELECT mapping_source, COUNT(*)
            FROM gold.ps_desa_final
            GROUP BY mapping_source
            ORDER BY mapping_source
        """)).fetchall()

    stats = {r[0]: r[1] for r in rows}

    print("\nRingkasan Gold PS DESA:")
    print(f"Total data (SUDAH BERLANGGANAN): {total}")
    print(f"  - AUTO_MATCH: {stats.get('AUTO_MATCH', 0)}")
    print(f"  - ADMIN_VERIFIED: {stats.get('ADMIN_VERIFIED', 0)}")


def main():
    engine = get_engine()

    print("Mempersiapkan tabel Gold...")
    buat_tabel_gold(engine)

    print("Mengambil data dari Silver...")
    df = load_candidates(engine)

    print(f"Kandidat Gold valid ditemukan: {len(df)}")

    batch_id = f"gold-ps-desa-{uuid.uuid4().hex[:8]}"

    print("Menyimpan hasil ke Gold...")
    upsert_gold(df, engine, batch_id)

    print_stats(engine)

    print(f"\nProses selesai. Batch ID: {batch_id}")


if __name__ == "__main__":
    main()