"""
Membangun gold.ps_notaris_final dan gold.notaris_directory dari silver.ps_notaris_match
serta bronze.notaris_raw.

Usage:
    python -m etl.gold.build_ps_notaris
"""

import uuid
import pandas as pd
from sqlalchemy import text

from etl.common.db import get_engine

STAGING_TABLE = "_stg_ps_notaris_final"


def buat_tabel_gold(engine):
    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS gold.ps_notaris_final (
                ps_notaris_id BIGINT PRIMARY KEY,
                customer_name TEXT,
                customer_address TEXT,
                package_name TEXT,
                notaris_id BIGINT NOT NULL REFERENCES bronze.notaris_raw(notaris_id),
                nama_bisnis TEXT,
                alamat_lengkap TEXT,
                kabupaten_kota TEXT,
                new_telda TEXT,
                status_berlangganan TEXT DEFAULT 'SUDAH BERLANGGANAN',
                mapping_source TEXT NOT NULL,
                match_status TEXT,
                verification_status TEXT,
                batch_id TEXT,
                calculated_at TIMESTAMPTZ DEFAULT NOW()
            );
        """))


def load_candidates(engine) -> pd.DataFrame:
    query = """
        WITH kandidat_silver AS (
            SELECT
                p.ps_notaris_id,
                p.customer_name,
                COALESCE(NULLIF(TRIM(p.install_address), '-'), p.customer_address) AS customer_address,
                p.package_name,
                CASE
                    WHEN p.verification_status = 'VERIFIED'
                        THEN p.verified_notaris_id
                    WHEN p.match_status = 'UNIK'
                         AND COALESCE(p.verification_status, 'NOT_REQUIRED') <> 'REJECTED'
                        THEN p.matched_notaris_id
                END AS notaris_id,
                CASE
                    WHEN p.verification_status = 'VERIFIED'
                        THEN 'ADMIN_VERIFIED'
                    WHEN p.match_status = 'UNIK'
                         AND COALESCE(p.verification_status, 'NOT_REQUIRED') <> 'REJECTED'
                        THEN 'AUTO_MATCH'
                END AS mapping_source,
                p.match_status,
                p.verification_status
            FROM silver.ps_notaris_match p
            WHERE (
                (p.verification_status = 'VERIFIED' AND p.verified_notaris_id IS NOT NULL)
                OR
                (
                    p.match_status = 'UNIK'
                    AND p.matched_notaris_id IS NOT NULL
                    AND COALESCE(p.verification_status, 'NOT_REQUIRED') <> 'REJECTED'
                )
            )
        )
        SELECT
            k.ps_notaris_id,
            k.customer_name,
            k.customer_address,
            k.package_name,
            n.notaris_id,
            n.nama_bisnis,
            n.alamat_lengkap,
            n.kabupaten_kota,
            n.new_telda,
            'SUDAH BERLANGGANAN' AS status_berlangganan,
            k.mapping_source,
            k.match_status,
            k.verification_status
        FROM kandidat_silver k
        INNER JOIN bronze.notaris_raw n
            ON n.notaris_id = k.notaris_id
        ORDER BY k.ps_notaris_id ASC
    """
    return pd.read_sql(query, engine)


def upsert_gold(df: pd.DataFrame, engine, batch_id: str):
    if df.empty:
        raise ValueError(
            "Proses dibatalkan: tidak ada kandidat valid dari Silver untuk masuk ke Gold."
        )

    df = df.copy()
    df["batch_id"] = batch_id

    kolom = [
        "ps_notaris_id", "customer_name", "customer_address", "package_name",
        "notaris_id", "nama_bisnis", "alamat_lengkap", "kabupaten_kota", "new_telda",
        "status_berlangganan", "mapping_source", "match_status", "verification_status",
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
            INSERT INTO gold.ps_notaris_final AS target (
                ps_notaris_id, customer_name, customer_address, package_name,
                notaris_id, nama_bisnis, alamat_lengkap, kabupaten_kota, new_telda,
                status_berlangganan, mapping_source, match_status, verification_status,
                batch_id, calculated_at
            )
            SELECT
                ps_notaris_id, customer_name, customer_address, package_name,
                notaris_id, nama_bisnis, alamat_lengkap, kabupaten_kota, new_telda,
                status_berlangganan, mapping_source, match_status, verification_status,
                batch_id, NOW()
            FROM gold._stg_ps_notaris_final
            ON CONFLICT (ps_notaris_id)
            DO UPDATE SET
                customer_name = EXCLUDED.customer_name,
                customer_address = EXCLUDED.customer_address,
                package_name = EXCLUDED.package_name,
                notaris_id = EXCLUDED.notaris_id,
                nama_bisnis = EXCLUDED.nama_bisnis,
                alamat_lengkap = EXCLUDED.alamat_lengkap,
                kabupaten_kota = EXCLUDED.kabupaten_kota,
                new_telda = EXCLUDED.new_telda,
                status_berlangganan = EXCLUDED.status_berlangganan,
                mapping_source = EXCLUDED.mapping_source,
                match_status = EXCLUDED.match_status,
                verification_status = EXCLUDED.verification_status,
                batch_id = EXCLUDED.batch_id,
                calculated_at = NOW();
        """))

        conn.execute(text("""
            DELETE FROM gold.ps_notaris_final
            WHERE ps_notaris_id NOT IN (
                SELECT ps_notaris_id FROM gold._stg_ps_notaris_final
            );
        """))

        conn.execute(text("DROP TABLE IF EXISTS gold._stg_ps_notaris_final;"))


def main():
    engine = get_engine()
    buat_tabel_gold(engine)

    df = load_candidates(engine)
    print(f"Kandidat Gold Notaris valid ditemukan: {len(df)}")

    batch_id = f"gold-ps-notaris-{uuid.uuid4().hex[:8]}"
    upsert_gold(df, engine, batch_id)

    with engine.connect() as conn:
        total = conn.execute(text("SELECT COUNT(*) FROM gold.ps_notaris_final")).scalar()
        rows = conn.execute(text("""
            SELECT mapping_source, COUNT(*)
            FROM gold.ps_notaris_final
            GROUP BY mapping_source
        """)).fetchall()

    stats = {r[0]: r[1] for r in rows}
    print("\nRingkasan Gold PS NOTARIS:")
    print(f"Total SUDAH BERLANGGANAN terpetakan: {total}")
    print(f"  - AUTO_MATCH: {stats.get('AUTO_MATCH', 0)}")
    print(f"  - ADMIN_VERIFIED: {stats.get('ADMIN_VERIFIED', 0)}")
    print(f"Batch ID: {batch_id}")


if __name__ == "__main__":
    main()