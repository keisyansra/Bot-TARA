"""
Mencocokkan data bronze.ps_notaris_raw dengan master bronze.notaris_raw
dan menyimpan hasilnya ke silver.ps_notaris_match.

Usage:
    python -m etl.silver.match_notaris_silver
"""

from difflib import SequenceMatcher
import json
import re
import unicodedata
import uuid

import pandas as pd
from sqlalchemy import text

from etl.common.db import get_engine


STOPWORDS_NAMA = {
    "notaris", "notariskantoor", "kantoor", "kantor", "ppat", "dan", "serta",
    "sh", "s", "h", "mkn", "m", "kn", "mh", "se", "mm", "spn", "llm",
    "dr", "drs", "dra", "hj", "ir", "prof", "bpk", "ibu", "ny", "tn",
    "kabupaten", "kab", "kota", "kecamatan", "kec", "desa", "kelurahan", "kel",
}

STOPWORDS_ALAMAT = {
    "jl", "jalan", "gg", "gang", "no", "nomor", "rt", "rw", "dusun", "dsn",
    "desa", "kelurahan", "kel", "kecamatan", "kec", "kabupaten", "kab", "kota",
    "jawa", "timur", "jatim", "east", "java", "indonesia", "regency", "city",
    "unnamed", "road", "blok", "kav", "ruko",
}

WILAYAH_ALIAS = {
    "blitar": {"blitar", "tulungagung"},
    "tulungagung": {"tulungagung", "blitar", "trenggalek"},
    "trenggalek": {"trenggalek", "tulungagung"},
    "kediri": {"kediri", "pare"},
    "pare": {"kediri", "pare"},
    "nganjuk": {"nganjuk", "kediri"},
    "malang": {"malang", "batu", "kepanjen"},
    "batu": {"batu", "malang"},
    "kepanjen": {"kepanjen", "malang"},
    "madiun": {"madiun", "magetan", "caruban"},
    "magetan": {"magetan", "madiun"},
    "ngawi": {"ngawi", "madiun"},
    "ponorogo": {"ponorogo", "pacitan", "madiun"},
    "pacitan": {"pacitan", "ponorogo"},
    "bojonegoro": {"bojonegoro", "tuban", "lamongan"},
    "tuban": {"tuban", "bojonegoro"},
}


def bersih_teks(nilai) -> str:
    if pd.isna(nilai) or nilai is None:
        return ""
    teks = str(nilai).replace("Ã‚Â", " ")
    teks = unicodedata.normalize("NFKD", teks).encode("ascii", "ignore").decode("ascii")
    teks = teks.lower()
    # Pisahkan gelar menempel seperti "s.h." atau "m.kn"
    teks = re.sub(r"[^a-z0-9\s]", " ", teks)
    teks = re.sub(r"\s+", " ", teks).strip()
    return teks


def normalisasi_nama_notaris(nilai) -> tuple[str, set[str]]:
    teks = bersih_teks(nilai)
    tokens = [t for t in teks.split() if t not in STOPWORDS_NAMA and len(t) > 1]
    return " ".join(tokens), set(tokens)


def normalisasi_alamat(nilai) -> tuple[str, set[str], set[str]]:
    teks = bersih_teks(nilai)
    if teks in {"", "-", "jatim", "jawa timur", "0", "0000"}:
        return "", set(), set()

    # Buang kode acak CRM seperti "4-JZLT7N" atau kode pos 5 digit
    teks = re.sub(r"\b\d+[a-z0-9]{4,}\b", " ", teks)
    teks = re.sub(r"\b\d{5}\b", " ", teks)

    tokens_semua = teks.split()
    nomor_jalan = {t for t in tokens_semua if t.isdigit() and int(t) > 0}
    tokens_bersih = [
        t for t in tokens_semua
        if t not in STOPWORDS_ALAMAT and not t.isdigit() and len(t) > 2
    ]
    return " ".join(tokens_bersih), set(tokens_bersih), nomor_jalan


def ekstrak_wilayah_tokens(teks: str) -> set[str]:
    tokens = set(bersih_teks(teks).split())
    hasil = set()
    for kunci, grup in WILAYAH_ALIAS.items():
        if kunci in tokens:
            hasil |= grup
    return hasil


def hitung_skor_nama(nama_ps: str, tok_ps: set[str], nama_mst: str, tok_mst: set[str]) -> float:
    if not nama_ps or not nama_mst or not tok_ps or not tok_mst:
        return 0.0

    # 1. Exact atau substring nama inti
    if nama_ps == nama_mst:
        return 1.0

    irisan = tok_ps & tok_mst
    if not irisan:
        seq = SequenceMatcher(None, nama_ps, nama_mst).ratio()
        return round(seq * 0.7, 4)

    # Proporsi token nama pribadi yang cocok
    recall_ps = len(irisan) / len(tok_ps)
    recall_mst = len(irisan) / len(tok_mst)
    token_score = 0.65 * recall_ps + 0.35 * recall_mst

    # Bonus jika nama mengandung 2+ kata nama orang yang identik
    if len(irisan) >= 2 and recall_ps >= 0.66:
        token_score = max(token_score, 0.88)

    seq_score = SequenceMatcher(None, nama_ps, nama_mst).ratio()
    return round(min(1.0, max(token_score, 0.7 * token_score + 0.3 * seq_score)), 4)


def hitung_skor_alamat(
    alm_ps: str,
    tok_ps: set[str],
    num_ps: set[str],
    alm_mst: str,
    tok_mst: set[str],
    num_mst: set[str],
) -> float:
    if not alm_ps or not alm_mst or not tok_ps or not tok_mst:
        return 0.0

    irisan = tok_ps & tok_mst
    if not irisan:
        return 0.0

    recall_ps = len(irisan) / len(tok_ps)
    recall_mst = len(irisan) / len(tok_mst)
    base = 0.6 * recall_ps + 0.4 * recall_mst

    # Bonus kecocokan nomor jalan (misal No. 28, No. 11)
    if num_ps and num_mst and (num_ps & num_mst):
        base = min(1.0, base + 0.15)

    return round(base, 4)


def siapkan_master_notaris(df_notaris: pd.DataFrame) -> pd.DataFrame:
    df = df_notaris.copy()
    parsed_nama = df["nama_bisnis"].map(normalisasi_nama_notaris)
    df["nama_inti"] = [p[0] for p in parsed_nama]
    df["nama_tokens"] = [p[1] for p in parsed_nama]

    gabungan_alamat = (
        df["alamat_lengkap"].fillna("") + " "
        + df["jalan"].fillna("") + " "
        + df["kelurahan_desa"].fillna("") + " "
        + df["kecamatan"].fillna("") + " "
        + df["kabupaten_kota"].fillna("")
    )
    parsed_alm = gabungan_alamat.map(normalisasi_alamat)
    df["alm_inti"] = [p[0] for p in parsed_alm]
    df["alm_tokens"] = [p[1] for p in parsed_alm]
    df["alm_nums"] = [p[2] for p in parsed_alm]

    gabungan_wilayah = (
        df["kabupaten_kota"].fillna("") + " "
        + df["new_telda"].fillna("") + " "
        + df["witel"].fillna("") + " "
        + df["datel"].fillna("") + " "
        + df["alamat_lengkap"].fillna("")
    )
    df["wilayah_tokens"] = gabungan_wilayah.map(ekstrak_wilayah_tokens)
    return df


def cocokkan_baris(row_ps: pd.Series, df_master: pd.DataFrame) -> dict:
    nama_ps, tok_nama_ps = normalisasi_nama_notaris(row_ps.get("customer_name"))

    gabungan_alm_ps = (
        f"{row_ps.get('install_address') or ''} "
        f"{row_ps.get('customer_address') or ''}"
    )
    alm_ps, tok_alm_ps, num_alm_ps = normalisasi_alamat(gabungan_alm_ps)

    wilayah_ps = ekstrak_wilayah_tokens(
        f"{row_ps.get('new_telda') or ''} "
        f"{row_ps.get('datel') or ''} "
        f"{row_ps.get('witel') or ''} "
        f"{gabungan_alm_ps}"
    )

    kandidat = []

    for _, m in df_master.iterrows():
        wilayah_cocok = bool(wilayah_ps & m["wilayah_tokens"]) if (wilayah_ps and m["wilayah_tokens"]) else True

        s_nama = hitung_skor_nama(nama_ps, tok_nama_ps, m["nama_inti"], m["nama_tokens"])
        s_alm = hitung_skor_alamat(
            alm_ps, tok_alm_ps, num_alm_ps,
            m["alm_inti"], m["alm_tokens"], m["alm_nums"],
        )

        # Jika wilayah jelas bertentangan (misal Malang vs Bojonegoro), penalti berat
        if not wilayah_cocok:
            s_nama *= 0.4
            s_alm *= 0.4

        # Kombinasi skor disesuaikan apakah nama notaris generik atau spesifik
        nama_spesifik = len(tok_nama_ps) >= 1 and nama_ps != ""
        if nama_spesifik:
            if s_alm > 0:
                total = round(0.65 * s_nama + 0.35 * s_alm, 4)
            else:
                total = round(s_nama, 4)
        else:
            # Nama generik seperti "KANTOR NOTARIS PPAT" -> andalkan alamat
            total = round(s_alm, 4)

        if total >= 0.45 or s_nama >= 0.75 or s_alm >= 0.55:
            kandidat.append({
                "notaris_id": int(m["notaris_id"]),
                "nama_score": round(s_nama, 4),
                "alamat_score": round(s_alm, 4),
                "total_score": total,
                "wilayah_cocok": wilayah_cocok,
            })

    kandidat.sort(key=lambda x: (x["total_score"], x["nama_score"], x["alamat_score"]), reverse=True)
    top_kandidat = kandidat[:5]

    if not top_kandidat:
        return {
            "matched_notaris_id": None,
            "candidate_notaris_ids": [],
            "match_status": "TIDAK_ADA",
            "match_source": "NAMA+ALAMAT",
            "nama_score": None,
            "alamat_score": None,
            "total_score": None,
            "verification_status": "NOT_REQUIRED",
        }

    best = top_kandidat[0]
    second = top_kandidat[1] if len(top_kandidat) > 1 else None
    selisih = (best["total_score"] - second["total_score"]) if second else 1.0

    # Kriteria auto-match UNIK yang aman
    auto_match_nama = (
        best["wilayah_cocok"]
        and best["nama_score"] >= 0.80
        and (second is None or selisih >= 0.15)
    )
    auto_match_alamat = (
        best["wilayah_cocok"]
        and best["alamat_score"] >= 0.72
        and (second is None or selisih >= 0.15)
    )

    if auto_match_nama or auto_match_alamat:
        sumber = "NAMA+ALAMAT" if (best["nama_score"] >= 0.6 and best["alamat_score"] >= 0.4) else (
            "NAMA" if auto_match_nama else "ALAMAT"
        )
        return {
            "matched_notaris_id": best["notaris_id"],
            "candidate_notaris_ids": [c["notaris_id"] for c in top_kandidat],
            "match_status": "UNIK",
            "match_source": sumber,
            "nama_score": best["nama_score"],
            "alamat_score": best["alamat_score"],
            "total_score": best["total_score"],
            "verification_status": "NOT_REQUIRED",
        }

    status = "AMBIGU" if (second and selisih < 0.12) else "PERLU_REVIEW"
    return {
        "matched_notaris_id": None,
        "candidate_notaris_ids": [c["notaris_id"] for c in top_kandidat],
        "match_status": status,
        "match_source": "NAMA+ALAMAT",
        "nama_score": best["nama_score"],
        "alamat_score": best["alamat_score"],
        "total_score": best["total_score"],
        "verification_status": "PENDING",
    }


def simpan_hasil(df_hasil: pd.DataFrame, engine):
  kolom_target = [
      "ps_notaris_id",
      "new_telda",
      "order_id",
      "ex_witel",
      "witel",
      "datel",
      "sto",
      "extern_order_id",
      "jenis_psb",
      "type_transaksi",
      "status_resume",
      "status_message",
      "kcontact",
      "order_date",
      "ncli",
      "ndem",
      "speedy",
      "pots",
      "customer_name",
      "no_hp",
      "email",
      "install_address",
      "customer_address",
      "package_name",
      "schedule_labor",
      "finish_labor",
      "last_updated_date",
      "type_layanan",
      "channel",
      "group_paket",
      "amcrew",
      "status_wo",
      "status_task",
      "addon",
      "sn_nte",
      "area",
      "agensi",
      "kode_sales",
      "nama_sales",
      "_source_file",
      "_batch_id",
      "_loaded_at",
      "matched_notaris_id",
      "candidate_notaris_ids",
      "match_status",
      "match_source",
      "nama_score",
      "alamat_score",
      "total_score",
      "verification_status",
      "verified_notaris_id",
      "verified_by",
      "verified_at",
      "review_note",
      "match_batch_id",
  ]

  df_simpan = df_hasil[kolom_target].copy()

  for int_col in ["ps_notaris_id", "matched_notaris_id"]:
      if int_col in df_simpan.columns:
          df_simpan[int_col] = pd.to_numeric(
              df_simpan[int_col], errors="coerce"
          ).astype("Int64")
  df_simpan = df_simpan.astype(object).where(pd.notna(df_simpan), None)

  kolom_sql_select = ", ".join(
      f'"{k}"::jsonb'
      if k == "candidate_notaris_ids"
      else f'NULLIF("{k}", \'\')::bigint'
      if k == "verified_notaris_id"
      else f'NULLIF("{k}", \'\')::timestamptz'
      if k == "verified_at"
      else f'"{k}"'
      for k in kolom_target
  )
  kolom_sql_insert = ", ".join(f'"{k}"' for k in kolom_target)

  kolom_update = [
      k
      for k in kolom_target
      if k
      not in {
          "ps_notaris_id",
          "verification_status",
          "verified_notaris_id",
          "verified_by",
          "verified_at",
          "review_note",
      }
  ]
  set_sql = ",\n                ".join(
      f'"{k}" = EXCLUDED."{k}"' for k in kolom_update
  )

  with engine.begin() as conn:
    conn.execute(text("""
            CREATE TEMP TABLE stg_ps_notaris_match
            (LIKE silver.ps_notaris_match INCLUDING DEFAULTS)
            ON COMMIT DROP
        """))
    conn.execute(text("""
            ALTER TABLE stg_ps_notaris_match
            ALTER COLUMN candidate_notaris_ids TYPE TEXT,
            ALTER COLUMN verified_notaris_id TYPE TEXT,
            ALTER COLUMN verified_at TYPE TEXT
        """))

    raw_conn = conn.connection.driver_connection
    with raw_conn.cursor() as cur:
      with cur.copy(
          f"COPY stg_ps_notaris_match ({kolom_sql_insert}) FROM STDIN"
      ) as copy:
        for row in df_simpan.itertuples(index=False, name=None):
          copy.write_row(row)

    conn.execute(text(f"""
            INSERT INTO silver.ps_notaris_match AS target ({kolom_sql_insert})
            SELECT {kolom_sql_select}
            FROM stg_ps_notaris_match
            ON CONFLICT (ps_notaris_id)
            DO UPDATE SET
                {set_sql},
                "verification_status" = CASE
                    WHEN target."verification_status" IN ('VERIFIED', 'REJECTED')
                    THEN target."verification_status"
                    ELSE EXCLUDED."verification_status"
                END,
                "verified_notaris_id" = CASE
                    WHEN target."verification_status" IN ('VERIFIED', 'REJECTED')
                    THEN target."verified_notaris_id"
                    ELSE EXCLUDED."verified_notaris_id"
                END,
                "verified_by" = CASE
                    WHEN target."verification_status" IN ('VERIFIED', 'REJECTED')
                    THEN target."verified_by"
                    ELSE EXCLUDED."verified_by"
                END,
                "verified_at" = CASE
                    WHEN target."verification_status" IN ('VERIFIED', 'REJECTED')
                    THEN target."verified_at"
                    ELSE EXCLUDED."verified_at"
                END,
                "review_note" = CASE
                    WHEN target."verification_status" IN ('VERIFIED', 'REJECTED')
                    THEN target."review_note"
                    ELSE EXCLUDED."review_note"
                END,
                "matched_at" = NOW()
        """))

def main():
    engine = get_engine()
    batch_id = f"silver-notaris-{uuid.uuid4().hex[:8]}"

    print("Membaca data Bronze Notaris...")
    df_notaris = pd.read_sql("SELECT * FROM bronze.notaris_raw", engine)
    df_ps = pd.read_sql("SELECT * FROM bronze.ps_notaris_raw", engine)

    if df_notaris.empty:
        raise ValueError("bronze.notaris_raw kosong.")
    if df_ps.empty:
        raise ValueError("bronze.ps_notaris_raw kosong.")

    df_master = siapkan_master_notaris(df_notaris)

    hasil_rows = []
    for _, row_ps in df_ps.iterrows():
        res = cocokkan_baris(row_ps, df_master)
        merged = row_ps.to_dict()
        merged.update({
            "matched_notaris_id": res["matched_notaris_id"],
            "candidate_notaris_ids": json.dumps(res["candidate_notaris_ids"]),
            "match_status": res["match_status"],
            "match_source": res["match_source"],
            "nama_score": res["nama_score"],
            "alamat_score": res["alamat_score"],
            "total_score": res["total_score"],
            "verification_status": res["verification_status"],
            "verified_notaris_id": None,
            "verified_by": None,
            "verified_at": None,
            "review_note": None,
            "match_batch_id": batch_id,
        })
        hasil_rows.append(merged)

    df_hasil = pd.DataFrame(hasil_rows)

    print("\nRingkasan hasil matching Notaris:")
    print(df_hasil["match_status"].value_counts(dropna=False).to_string())

    simpan_hasil(df_hasil, engine)
    print(f"\nSelesai menyimpan ke silver.ps_notaris_match (Batch ID: {batch_id}).")


if __name__ == "__main__":
    main()