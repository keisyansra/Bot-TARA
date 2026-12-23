"""
Load NOTARIS dan DATA PS NOTARIS ke PostgreSQL Bronze.
Mendukung dua jalur:
1. Upload file lokal / bytes (.xlsx atau .csv)
2. Sync langsung dari Google Sheets URL

Usage:
    python -m etl.bronze.load_notaris --file "db/samples/DATA PROSPEK JULI 2026.xlsx"
"""

import argparse
import io
import os
import re
from typing import Optional, Union
import uuid

import pandas as pd
import requests
from sqlalchemy import text

from etl.common.db import get_engine


NOTARIS_COLUMN_MAP = {
    "id": "source_id",
    "Tipe": "tipe",
    "Nama Bisnis": "nama_bisnis",
    "Kategori": "kategori",
    "Alamat Lengkap": "alamat_lengkap",
    "Jalan": "jalan",
    "Kelurahan/Desa": "kelurahan_desa",
    "Kecamatan": "kecamatan",
    "Kabupaten/Kota": "kabupaten_kota",
    "Provinsi": "provinsi",
    "Kode Pos": "kode_pos",
    "Latitude": "latitude",
    "Longitude": "longitude",
    "Telepon": "telepon",
    "Rating": "rating",
    "Jumlah Review": "jumlah_review",
    "Jam Operasional": "jam_operasional",
    "Status Saat Ini": "status_saat_ini",
    "Google Maps URL": "google_maps_url",
    "odp_name": "odp_name",
    "witel": "witel",
    "witel2": "witel2",
    "datel": "datel",
    "NEW TELDA": "new_telda",
    "sto": "sto",
    "distance_km": "distance_km",
    "Progress": "progress",
    "FU by": "fu_by",
    "Hasil Fu": "hasil_fu",
}

PS_NOTARIS_COLUMN_MAP = {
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


def _upsert_ps_notaris_df(
    df_ps: pd.DataFrame, source_file: str, batch_id: str, engine
) -> dict:
  """Membersihkan dan melakukan upsert DATA PS NOTARIS ke bronze.ps_notaris_raw."""
  df_ps = df_ps.copy()
  df_ps.columns = [str(c).strip().upper() for c in df_ps.columns]

  # Promosikan baris header jika baris 1 ternyata judul laporan
  if "ORDER ID" not in df_ps.columns and len(df_ps) > 0:
    for idx in range(min(5, len(df_ps))):
      row_vals = [str(v).strip().upper() for v in df_ps.iloc[idx].tolist()]
      if "ORDER ID" in row_vals:
        df_ps.columns = row_vals
        df_ps = df_ps.iloc[idx + 1 :].reset_index(drop=True)
        break

  df_ps = df_ps.loc[:, ~df_ps.columns.duplicated(keep="first")]

  required_ps = ["ORDER ID", "CUSTOMER NAME"]
  missing_ps = [c for c in required_ps if c not in df_ps.columns]
  if missing_ps:
    raise ValueError(
        f"Kolom wajib DATA PS NOTARIS tidak ditemukan: {missing_ps}. Kolom"
        f" terbaca: {list(df_ps.columns)}"
    )

  ps_map_upper = {k.strip().upper(): v for k, v in PS_NOTARIS_COLUMN_MAP.items()}
  df_ps = df_ps[[c for c in ps_map_upper if c in df_ps.columns]].rename(
      columns=ps_map_upper
  )
  df_ps = df_ps.loc[:, ~df_ps.columns.duplicated(keep="first")]

  df_ps = df_ps.dropna(subset=["order_id", "customer_name"])
  df_ps["order_id"] = df_ps["order_id"].astype(str).str.strip()
  df_ps = df_ps[
      df_ps["order_id"].ne("")
      & df_ps["order_id"].ne("nan")
      & df_ps["customer_name"].astype(str).str.strip().ne("")
  ].copy()
  df_ps = df_ps.drop_duplicates(subset=["order_id"], keep="last")

  df_ps["_source_file"] = source_file
  df_ps["_batch_id"] = batch_id

  if df_ps.empty:
    return {"inserted": 0, "updated": 0, "total_processed": 0}

  with engine.begin() as conn:
    existing_orders = set(
        pd.read_sql(
            "SELECT order_id FROM bronze.ps_notaris_raw WHERE order_id IS NOT"
            " NULL",
            conn,
        )["order_id"]
        .astype(str)
        .str.strip()
    )

    df_new = df_ps[~df_ps["order_id"].isin(existing_orders)].copy()
    df_upd = df_ps[df_ps["order_id"].isin(existing_orders)].copy()

    if not df_new.empty:
      df_new.to_sql(
          "ps_notaris_raw",
          con=conn,
          schema="bronze",
          if_exists="append",
          index=False,
      )

    if not df_upd.empty:
      update_cols = [c for c in df_upd.columns if c != "order_id"]
      set_clause = ", ".join(f'"{c}" = :{c}' for c in update_cols)
      stmt = text(f"""
                UPDATE bronze.ps_notaris_raw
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


def _upsert_master_notaris_df(
    df_notaris: pd.DataFrame, source_file: str, batch_id: str, engine
) -> dict:
  """Upsert master NOTARIS ke bronze.notaris_raw berdasarkan (nama_bisnis, alamat_lengkap)."""
  df_notaris = df_notaris.copy()
  df_notaris.columns = [str(c).strip() for c in df_notaris.columns]
  df_notaris = df_notaris.loc[:, ~df_notaris.columns.duplicated(keep="first")]

  required_notaris = ["Nama Bisnis", "Alamat Lengkap"]
  missing_notaris = [c for c in required_notaris if c not in df_notaris.columns]
  if missing_notaris:
    raise ValueError(
        f"Kolom wajib NOTARIS tidak ditemukan: {missing_notaris}"
    )

  df_notaris = df_notaris[
      [c for c in NOTARIS_COLUMN_MAP if c in df_notaris.columns]
  ].rename(columns=NOTARIS_COLUMN_MAP)
  df_notaris = df_notaris.loc[:, ~df_notaris.columns.duplicated(keep="first")]

  df_notaris["nama_bisnis"] = (
      df_notaris["nama_bisnis"].fillna("").astype(str).str.strip()
  )
  df_notaris["alamat_lengkap"] = (
      df_notaris["alamat_lengkap"].fillna("").astype(str).str.strip()
  )
  df_notaris = df_notaris[df_notaris["nama_bisnis"].ne("")].copy()
  df_notaris = df_notaris.drop_duplicates(
      subset=["nama_bisnis", "alamat_lengkap"], keep="last"
  )

  df_notaris["_source_file"] = source_file
  df_notaris["_batch_id"] = batch_id

  if df_notaris.empty:
    return {"inserted": 0, "updated": 0, "total_processed": 0}

  with engine.begin() as conn:
    existing_df = pd.read_sql(
        "SELECT nama_bisnis, alamat_lengkap FROM bronze.notaris_raw", conn
    )
    existing_keys = {
        (
            str(r["nama_bisnis"] or "").strip().lower(),
            str(r["alamat_lengkap"] or "").strip().lower(),
        )
        for _, r in existing_df.iterrows()
    }

    keys_series = df_notaris.apply(
        lambda r: (r["nama_bisnis"].lower(), r["alamat_lengkap"].lower()),
        axis=1,
    )

    df_new = df_notaris[~keys_series.isin(existing_keys)].copy()
    df_upd = df_notaris[keys_series.isin(existing_keys)].copy()

    if not df_new.empty:
      df_new.to_sql(
          "notaris_raw",
          con=conn,
          schema="bronze",
          if_exists="append",
          index=False,
      )

    if not df_upd.empty:
      update_cols = [
          c for c in df_upd.columns if c not in {"nama_bisnis", "alamat_lengkap"}
      ]
      set_clause = ", ".join(f'"{c}" = :{c}' for c in update_cols)
      stmt = text(f"""
                UPDATE bronze.notaris_raw
                SET {set_clause}, "_loaded_at" = NOW()
                WHERE LOWER(TRIM("nama_bisnis")) = LOWER(TRIM(:nama_bisnis))
                  AND LOWER(TRIM(COALESCE("alamat_lengkap", ''))) = LOWER(TRIM(:alamat_lengkap))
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
      "total_processed": len(df_notaris),
  }


def ingest_notaris_source(
    source: Union[str, bytes, io.BytesIO],
    source_name: str,
    batch_id: Optional[str] = None,
    is_gsheet: bool = False,
    gid: Optional[str] = None,
) -> dict:
  """Entry point utama untuk API & CLI (file lokal, upload bytes, atau Google Sheets)."""
  engine = get_engine()
  batch_id = batch_id or f"notaris-{uuid.uuid4().hex[:8]}"
  summary = {"batch_id": batch_id, "source": source_name}

  if is_gsheet:
    if not isinstance(source, str):
      raise ValueError("URL Google Sheets harus berupa string.")
    export_url = build_gsheet_export_url(source, gid=gid)
    resp = requests.get(
        export_url, headers={"User-Agent": "Mozilla/5.0"}, timeout=60
    )
    resp.raise_for_status()

    if "text/html" in resp.headers.get("Content-Type", "").lower():
      raise ValueError(
          "Google Sheets mengembalikan HTML (pastikan akses 'Anyone with the"
          " link' dan URL benar)."
      )

    buf = io.BytesIO(resp.content)
    if "format=csv" in export_url:
      df_ps = pd.read_csv(buf, header=0, dtype=str)
      summary["ps_notaris"] = _upsert_ps_notaris_df(
          df_ps, source_name, batch_id, engine
      )
      return summary
    excel_file = pd.ExcelFile(buf)
  else:
    if source_name.lower().endswith(".csv"):
      buf = io.BytesIO(source) if isinstance(source, bytes) else source
      df_ps = pd.read_csv(buf, header=0, dtype=str)
      summary["ps_notaris"] = _upsert_ps_notaris_df(
          df_ps, source_name, batch_id, engine
      )
      return summary
    buf = io.BytesIO(source) if isinstance(source, bytes) else source
    excel_file = pd.ExcelFile(buf)

  sheet_names = excel_file.sheet_names

  if "NOTARIS" in sheet_names:
    df_notaris = excel_file.parse(sheet_name="NOTARIS", dtype=str)
    summary["master_notaris"] = _upsert_master_notaris_df(
        df_notaris, source_name, batch_id, engine
    )

  if "DATA PS NOTARIS" in sheet_names:
    df_ps = excel_file.parse(sheet_name="DATA PS NOTARIS", header=1, dtype=str)
    summary["ps_notaris"] = _upsert_ps_notaris_df(
        df_ps, source_name, batch_id, engine
    )
  elif len(sheet_names) == 1:
    df_ps = excel_file.parse(sheet_name=sheet_names[0], header=0, dtype=str)
    summary["ps_notaris"] = _upsert_ps_notaris_df(
        df_ps, source_name, batch_id, engine
    )
  else:
    raise ValueError(
        f"Sheet 'DATA PS NOTARIS' tidak ditemukan. Sheet tersedia: {sheet_names}"
    )

  return summary


def load_notaris_file(file_path: str, batch_id: str):
  if not os.path.exists(file_path):
    raise FileNotFoundError(f"File tidak ditemukan: {file_path}")
  res = ingest_notaris_source(
      source=file_path,
      source_name=os.path.basename(file_path),
      batch_id=batch_id,
      is_gsheet=False,
  )
  print("Hasil load Notaris:", res)


if __name__ == "__main__":
  parser = argparse.ArgumentParser()
  parser.add_argument("--file", required=True)
  parser.add_argument("--batch-id", default=None)
  args = parser.parse_args()

  batch_id = args.batch_id or f"manual-{uuid.uuid4().hex[:8]}"
  load_notaris_file(args.file, batch_id)