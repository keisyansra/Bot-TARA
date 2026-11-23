
"""
Load DATA DESA dan DATA PS DESA dari satu file Excel ke PostgreSQL Bronze.

Usage:
    python -m etl.bronze.load_desa --file "path/ke/file.xlsx"
"""

import argparse
import os
import uuid

import pandas as pd

from etl.common.db import get_engine


def load_desa_file(file_path: str, batch_id: str):
    if not os.path.exists(file_path):
        raise FileNotFoundError(f"File tidak ditemukan: {file_path}")

    engine = get_engine()
    source_file = os.path.basename(file_path)

    # 1. Baca sheet DATA DESA
    df_desa = pd.read_excel(
        file_path,
        sheet_name="DATA DESA",
        dtype=str
    )

    # 2. Baca sheet DATA PS DESA.
    # Header berada di baris kedua Excel, sehingga menggunakan header=1.
    df_ps = pd.read_excel(
        file_path,
        sheet_name="DATA PS DESA",
        header=1,
        dtype=str
    )

    # 3. Baca sheet STO.
    # Notebook menggunakan kolom A sebagai kode STO dan kolom D sebagai TELDA.
    df_sto = pd.read_excel(
        file_path,
        sheet_name="STO",
        header=None,
        usecols=[0, 3],
        dtype=str
    )

    df_sto.columns = ["sto", "telda"]
    df_sto = df_sto.dropna(subset=["sto", "telda"])
    df_sto = df_sto[
        df_sto["sto"].str.strip().ne("")
        & df_sto["telda"].str.strip().ne("")
    ]

    # Rapikan nama kolom
    df_desa.columns = [str(c).strip() for c in df_desa.columns]
    df_ps.columns = [str(c).strip() for c in df_ps.columns]

    # Pemetaan kolom DATA DESA ke tabel Bronze
    desa_map = {
        "Kabupaten/Kota": "kabupaten_kota",
        "Kecamatan": "kecamatan",
        "Desa/Kelurahan": "desa_kelurahan",
        "Economic Tier": "economic_tier",
        "Recommended Product": "recommended_product",
        "Estimated Alpro in Area (port)": "estimated_alpro_in_area_port",
        "Alamat": "alamat",
        "No. Telp": "no_telp",
        "ALPRO AVAILABILITY & Est. ODP Terdekat":
            "alpro_availability_est_odp_terdekat",
        "ALPRO": "alpro",
        "ODP": "odp",
        "STATUS BERLANGGANAN": "status_berlangganan",
        "STO": "sto",
        "NEW TELDA": "new_telda",
        "STATUS": "status",
        "NO SC": "no_sc",
        "NDEM": "ndem",
        "NAMA PELANGGAN": "nama_pelanggan",
        "STO.1": "sto_pelanggan",
        "Unnamed: 19": "kolom_tambahan",
        "CEK TELDA": "cek_telda",
    }

    # Pemetaan kolom DATA PS DESA ke tabel Bronze
    ps_map = {
        "NEW TELDA": "new_telda",
        "ORDER ID": "order_id",
        "EX WITEL": "ex_witel",
        "WITEL": "witel",
        "DATEL": "datel",
        "STO": "sto",
        "EXTERN ORDER ID": "extern_order_id",
        "JENIS PSB": "jenis_psb",
        "TYPE TRANSAKSI": "type_transaksi",
        "STATUS RESUME": "status_resume",
        "STATUS MESSAGE": "status_message",
        "KCONTACT": "kcontact",
        "ORDER DATE": "order_date",
        "NCLI": "ncli",
        "NDEM": "ndem",
        "SPEEDY": "speedy",
        "POTS": "pots",
        "CUSTOMER NAME": "customer_name",
        "NO HP": "no_hp",
        "EMAIL": "email",
        "INSTALL ADDRESS": "install_address",
        "CUSTOMER ADDRESS": "customer_address",
        "PACKAGE NAME": "package_name",
        "SCHEDULE_LABOR": "schedule_labor",
        "FINISH_LABOR": "finish_labor",
        "LAST UPDATED DATE": "last_updated_date",
        "TYPE LAYANAN": "type_layanan",
        "CHANNEL": "channel",
        "GROUP PAKET": "group_paket",
        "AMCREW": "amcrew",
        "STATUS WO": "status_wo",
        "STATUS TASK": "status_task",
        "ADDON": "addon",
        "SN NTE": "sn_nte",
        "AREA": "area",
        "AGENSI": "agensi",
        "KODE SALES": "kode_sales",
        "NAMA SALES": "nama_sales",
    }

    # Periksa kolom wajib agar perubahan format Excel tidak diam-diam terlewat.
    required_desa = ["Kabupaten/Kota", "Kecamatan", "Desa/Kelurahan"]
    required_ps = ["ORDER ID", "CUSTOMER NAME", "CUSTOMER ADDRESS"]

    missing_desa = [c for c in required_desa if c not in df_desa.columns]
    missing_ps = [c for c in required_ps if c not in df_ps.columns]

    if missing_desa:
        raise ValueError(f"Kolom wajib DATA DESA tidak ditemukan: {missing_desa}")

    if missing_ps:
        raise ValueError(f"Kolom wajib DATA PS DESA tidak ditemukan: {missing_ps}")

    # Hanya masukkan kolom yang dikenali tabel Bronze.
    df_desa = df_desa[
        [c for c in desa_map if c in df_desa.columns]
    ].rename(columns=desa_map)

    df_ps = df_ps[
        [c for c in ps_map if c in df_ps.columns]
    ].rename(columns=ps_map)

    # Tambahkan metadata batch
    for df in (df_desa, df_ps, df_sto):
        df["_source_file"] = source_file
        df["_batch_id"] = batch_id

    # Masukkan data ke Bronze
    df_desa.to_sql(
        "desa_raw",
        engine,
        schema="bronze",
        if_exists="append",
        index=False
    )

    df_ps.to_sql(
        "ps_desa_raw",
        engine,
        schema="bronze",
        if_exists="append",
        index=False
    )

    df_sto.to_sql(
        "sto_raw",
        engine,
        schema="bronze",
        if_exists="append",
        index=False
    )

    print(f"STO: {len(df_sto)} baris dimuat.")
    print(f"DATA DESA: {len(df_desa)} baris dimuat.")
    print(f"DATA PS DESA: {len(df_ps)} baris dimuat.")
    print(f"Batch ID: {batch_id}")


def load_sto_only(file_path: str, batch_id: str):
    if not os.path.exists(file_path):
        raise FileNotFoundError(f"File tidak ditemukan: {file_path}")

    engine = get_engine()
    source_file = os.path.basename(file_path)

    # Ikuti notebook: kolom A = kode STO, kolom D = TELDA.
    df_sto = pd.read_excel(
        file_path,
        sheet_name="STO",
        header=None,
        usecols=[0, 3],
        dtype=str
    )
    df_sto.columns = ["sto", "telda"]

    # Bersihkan baris kosong.
    df_sto = df_sto.dropna(subset=["sto", "telda"])
    df_sto = df_sto[
        df_sto["sto"].str.strip().ne("")
        & df_sto["telda"].str.strip().ne("")
    ].copy()

    # Simpan metadata sumber.
    df_sto["_source_file"] = source_file
    df_sto["_batch_id"] = batch_id

    df_sto.to_sql(
        "sto_raw",
        engine,
        schema="bronze",
        if_exists="append",
        index=False
    )

    print(f"STO: {len(df_sto)} baris dimuat.")
    print(f"Batch ID: {batch_id}")




if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--file", required=True)
    parser.add_argument("--batch-id", default=None)
    parser.add_argument(
        "--sto-only",
        action="store_true",
        help="Muat sheet STO saja tanpa memuat ulang DATA DESA dan DATA PS DESA."
    )
    args = parser.parse_args()

    batch_id = args.batch_id or f"manual-{uuid.uuid4().hex[:8]}"

    if args.sto_only:
        load_sto_only(args.file, batch_id)
    else:
        load_desa_file(args.file, batch_id)

