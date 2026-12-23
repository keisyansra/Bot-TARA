"""
Load DATA DESA dan DATA PS DESA ke PostgreSQL Bronze.
Mendukung dua jalur:
1. Upload file lokal / bytes (.xlsx atau .csv)
2. Sync langsung dari Google Sheets URL

Usage CLI:
    python -m etl.bronze.load_desa --file "path/ke/file.xlsx"
"""

import argparse
import io
import os
import re
import uuid
import requests
from typing import Optional, Union

import pandas as pd
from sqlalchemy import text

from etl.common.db import get_engine


DESA_MAP = {
    "Kabupaten/Kota": "kabupaten_kota",
    "Kecamatan": "kecamatan",
    "Desa/Kelurahan": "desa_kelurahan",
    "Economic Tier": "economic_tier",
    "Recommended Product": "recommended_product",
    "Estimated Alpro in Area (port)": "estimated_alpro_in_area_port",
    "Alamat": "alamat",
    "No. Telp": "no_telp",
    "ALPRO AVAILABILITY & Est. ODP Terdekat": "alpro_availability_est_odp_terdekat",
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

PS_MAP = {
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


def build_gsheet_export_url(sheet_url: str, gid: Optional[str] = None) -> str:
    """Mengubah link Google Sheets biasa menjadi URL export CSV/XLSX."""
    match = re.search(r"/spreadsheets/d/([a-zA-Z0-9-_]+)", sheet_url)
    if not match:
        raise ValueError("URL Google Sheets tidak valid.")

    sheet_id = match.group(1)

    if gid is None:
        gid_match = re.search(r"[?&#]gid=(\d+)", sheet_url)
        gid = gid_match.group(1) if gid_match else None

    if gid is not None:
        return f"https://docs.google.com/spreadsheets/d/{sheet_id}/export?format=csv&gid={gid}"
    return f"https://docs.google.com/spreadsheets/d/{sheet_id}/export?format=xlsx"


def _upsert_ps_desa_df(
    df_ps: pd.DataFrame, source_file: str, batch_id: str, engine
) -> dict:
  """Membersihkan dan melakukan upsert DATA PS DESA ke bronze.ps_desa_raw."""
  df_ps = df_ps.copy()
  df_ps.columns = [str(c).strip().upper() for c in df_ps.columns]

  # Jika baris pertama ternyata judul laporan, promosikan baris berikutnya yang memiliki ORDER ID
  if "ORDER ID" not in df_ps.columns and len(df_ps) > 0:
    for idx in range(min(5, len(df_ps))):
      row_vals = [str(v).strip().upper() for v in df_ps.iloc[idx].tolist()]
      if "ORDER ID" in row_vals:
        df_ps.columns = row_vals
        df_ps = df_ps.iloc[idx + 1 :].reset_index(drop=True)
        break

  # Buang kolom duplikat sebelum rename (misal ada 3 kolom bernama 'SPEEDY')
  df_ps = df_ps.loc[:, ~df_ps.columns.duplicated(keep="first")]

  required_ps = ["ORDER ID", "CUSTOMER NAME", "CUSTOMER ADDRESS"]
  missing_ps = [c for c in required_ps if c not in df_ps.columns]
  if missing_ps:
    raise ValueError(
        f"Kolom wajib DATA PS DESA tidak ditemukan: {missing_ps}. Kolom"
        f" terbaca: {list(df_ps.columns)}"
    )

  # Map menggunakan key uppercase agar tahan variasi huruf besar/kecil (cukup SEKALI)
  ps_map_upper = {k.strip().upper(): v for k, v in PS_MAP.items()}
  df_ps = df_ps[[c for c in ps_map_upper if c in df_ps.columns]].rename(
      columns=ps_map_upper
  )
  df_ps = df_ps.loc[:, ~df_ps.columns.duplicated(keep="first")]

  df_ps = df_ps.dropna(subset=["order_id", "customer_name"])
  df_ps["order_id"] = df_ps["order_id"].astype(str).str.strip()
  df_ps = df_ps[df_ps["order_id"].ne("") & df_ps["order_id"].ne("nan")].copy()
  df_ps = df_ps.drop_duplicates(subset=["order_id"], keep="last")

  df_ps["_source_file"] = source_file
  df_ps["_batch_id"] = batch_id

  if df_ps.empty:
    return {"inserted": 0, "updated": 0, "total_processed": 0}

  with engine.begin() as conn:
    existing_orders = set(
        pd.read_sql(
            "SELECT order_id FROM bronze.ps_desa_raw WHERE order_id IS NOT NULL",
            conn,
        )["order_id"]
        .astype(str)
        .str.strip()
    )

    df_new = df_ps[~df_ps["order_id"].isin(existing_orders)].copy()
    df_upd = df_ps[df_ps["order_id"].isin(existing_orders)].copy()

    if not df_new.empty:
      df_new.to_sql(
          "ps_desa_raw", con=conn, schema="bronze", if_exists="append", index=False
      )

    if not df_upd.empty:
      update_cols = [c for c in df_upd.columns if c != "order_id"]
      set_clause = ", ".join(f'"{c}" = :{c}' for c in update_cols)
      stmt = text(f"""
                UPDATE bronze.ps_desa_raw
                SET {set_clause}, "_loaded_at" = NOW()
                WHERE "order_id" = :order_id
            """)
      records = (
          df_upd.astype(object)
          .where(pd.notna(df_upd), None)
          .to_dict(orient="records")
      )
      conn.execute(stmt, records)

  return {
      "inserted": len(df_new),
      "updated": len(df_upd),
      "total_processed": len(df_ps),
  }


def _upsert_master_desa_df(df_desa: pd.DataFrame, source_file: str, batch_id: str, engine) -> dict:
    """Upsert DATA DESA ke bronze.desa_raw berdasarkan (kabupaten_kota, kecamatan, desa_kelurahan)."""
    df_desa = df_desa.copy()
    df_desa.columns = [str(c).strip() for c in df_desa.columns]

    required_desa = ["Kabupaten/Kota", "Kecamatan", "Desa/Kelurahan"]
    missing_desa = [c for c in required_desa if c not in df_desa.columns]
    if missing_desa:
        raise ValueError(f"Kolom wajib DATA DESA tidak ditemukan: {missing_desa}")

    df_desa = df_desa[[c for c in DESA_MAP if c in df_desa.columns]].rename(columns=DESA_MAP)
    for key_col in ["kabupaten_kota", "kecamatan", "desa_kelurahan"]:
        df_desa[key_col] = df_desa[key_col].fillna("").astype(str).str.strip()

    df_desa = df_desa[
        df_desa["kabupaten_kota"].ne("")
        & df_desa["kecamatan"].ne("")
        & df_desa["desa_kelurahan"].ne("")
    ].copy()
    df_desa = df_desa.drop_duplicates(
        subset=["kabupaten_kota", "kecamatan", "desa_kelurahan"], keep="last"
    )

    df_desa["_source_file"] = source_file
    df_desa["_batch_id"] = batch_id

    if df_desa.empty:
        return {"inserted": 0, "updated": 0, "total_processed": 0}

    with engine.begin() as conn:
        existing_df = pd.read_sql(
            "SELECT kabupaten_kota, kecamatan, desa_kelurahan FROM bronze.desa_raw", conn
        )
        existing_keys = {
            (
                str(r["kabupaten_kota"] or "").strip().lower(),
                str(r["kecamatan"] or "").strip().lower(),
                str(r["desa_kelurahan"] or "").strip().lower(),
            )
            for _, r in existing_df.iterrows()
        }

        keys_series = df_desa.apply(
            lambda r: (
                r["kabupaten_kota"].lower(),
                r["kecamatan"].lower(),
                r["desa_kelurahan"].lower(),
            ),
            axis=1,
        )

        df_new = df_desa[~keys_series.isin(existing_keys)].copy()
        df_upd = df_desa[keys_series.isin(existing_keys)].copy()

        if not df_new.empty:
            df_new.to_sql("desa_raw", con=conn, schema="bronze", if_exists="append", index=False)

        if not df_upd.empty:
            update_cols = [
                c for c in df_upd.columns
                if c not in {"kabupaten_kota", "kecamatan", "desa_kelurahan"}
            ]
            set_clause = ", ".join(f'"{c}" = :{c}' for c in update_cols)
            stmt = text(f"""
                UPDATE bronze.desa_raw
                SET {set_clause}, "_loaded_at" = NOW()
                WHERE LOWER(TRIM("kabupaten_kota")) = LOWER(TRIM(:kabupaten_kota))
                  AND LOWER(TRIM("kecamatan")) = LOWER(TRIM(:kecamatan))
                  AND LOWER(TRIM("desa_kelurahan")) = LOWER(TRIM(:desa_kelurahan))
            """)
            records = df_upd.astype(object).where(pd.notna(df_upd), None).to_dict(orient="records")
            conn.execute(stmt, records)

    return {
        "inserted": len(df_new),
        "updated": len(df_upd),
        "total_processed": len(df_desa),
    }


def ingest_desa_source(
    source: Union[str, bytes, io.BytesIO],
    source_name: str,
    batch_id: Optional[str] = None,
    is_gsheet: bool = False,
    gid: Optional[str] = None,
) -> dict:
    """
    Entry point utama untuk API & CLI:
    - Bisa menerima path file lokal, bytes file upload (.xlsx/.csv), atau URL Google Sheets.
    - Otomatis mendukung file multi-sheet (DATA DESA + DATA PS DESA) maupun single-sheet DATA PS DESA.
    """
    engine = get_engine()
    batch_id = batch_id or f"desa-{uuid.uuid4().hex[:8]}"
    summary = {"batch_id": batch_id, "source": source_name}

    if is_gsheet:
      import requests

      if not isinstance(source, str):
        raise ValueError("URL Google Sheets harus berupa string.")
      export_url = build_gsheet_export_url(source, gid=gid)

      resp = requests.get(
          export_url,
          headers={"User-Agent": "Mozilla/5.0"},
          timeout=60,
      )
      resp.raise_for_status()

      content_type = resp.headers.get("Content-Type", "").lower()
      if "text/html" in content_type:
        raise ValueError(
            "Google Sheets mengembalikan halaman HTML (kemungkinan akses belum"
            " 'Anyone with the link' atau URL salah)."
        )

      buf = io.BytesIO(resp.content)
      if "format=csv" in export_url:
        # Coba baca header=0 dulu; _upsert_ps_desa_df otomatis promosikan baris berikutnya jika header ada di baris ke-2
        df_ps = pd.read_csv(buf, header=0, dtype=str)
        summary["ps_desa"] = _upsert_ps_desa_df(
            df_ps, source_name, batch_id, engine
        )
        return summary
      else:
        excel_file = pd.ExcelFile(buf)

    sheet_names = excel_file.sheet_names

    if "DATA DESA" in sheet_names:
        df_desa = excel_file.parse(sheet_name="DATA DESA", dtype=str)
        summary["master_desa"] = _upsert_master_desa_df(df_desa, source_name, batch_id, engine)

    if "DATA PS DESA" in sheet_names:
        df_ps = excel_file.parse(sheet_name="DATA PS DESA", header=1, dtype=str)
        summary["ps_desa"] = _upsert_ps_desa_df(df_ps, source_name, batch_id, engine)
    elif len(sheet_names) == 1:
        df_ps = excel_file.parse(sheet_name=sheet_names[0], header=1, dtype=str)
        summary["ps_desa"] = _upsert_ps_desa_df(df_ps, source_name, batch_id, engine)
    else:
        raise ValueError(
            f"Sheet 'DATA PS DESA' tidak ditemukan. Sheet tersedia: {sheet_names}"
        )

    return summary


def load_desa_file(file_path: str, batch_id: str):
    if not os.path.exists(file_path):
        raise FileNotFoundError(f"File tidak ditemukan: {file_path}")
    res = ingest_desa_source(
        source=file_path,
        source_name=os.path.basename(file_path),
        batch_id=batch_id,
        is_gsheet=False,
    )
    print("Hasil load Desa:", res)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--file", required=True)
    parser.add_argument("--batch-id", default=None)
    args = parser.parse_args()

    batch_id = args.batch_id or f"manual-{uuid.uuid4().hex[:8]}"
    load_desa_file(args.file, batch_id)