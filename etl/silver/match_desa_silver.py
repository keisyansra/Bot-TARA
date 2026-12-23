import json
import re
import unicodedata
import uuid
from collections import Counter

import pandas as pd
from sqlalchemy import text

from etl.common.db import get_engine


D = None
DES_INDEX = None


def bersih(nilai):
    """Menormalkan teks agar lebih mudah dibandingkan."""
    if pd.isna(nilai):
        return ""

    teks = str(nilai)
    teks = teks.replace("Ã‚Â", "")
    teks = unicodedata.normalize("NFKD", teks)
    teks = teks.encode("ascii", "ignore").decode("ascii")
    teks = teks.lower()
    teks = re.sub(r"[^a-z0-9\s]", " ", teks)
    teks = re.sub(r"\s+", " ", teks).strip()

    return teks


def bersih_alamat(nilai):
    """Membersihkan bagian alamat yang kurang relevan untuk matching."""
    if pd.isna(nilai):
        return ""

    bagian_alamat = re.split(r"[,|.]", str(nilai))
    hasil = []

    pola_noise = re.compile(
        r"^(jl|jalan|gg|gang|raya|dusun|dsn|rt|rw|no|unnamed road)\b",
        re.IGNORECASE,
    )

    abaikan = {"jawa timur", "jatim", "indonesia", "nan"}

    for bagian in bagian_alamat:
        bagian = bagian.strip()

        if not bagian:
            continue
        if pola_noise.search(bagian):
            continue
        if bagian.isdigit():
            continue
        if bagian.lower() in abaikan:
            continue

        hasil.append(bagian)

    return " ".join(hasil)


def ngram(teks, nmax=4):
    kata = bersih(teks).split()
    hasil = Counter()

    for n in range(1, min(nmax, len(kata)) + 1):
        for i in range(len(kata) - n + 1):
            gabungan = "".join(kata[i:i + n])
            hasil[gabungan] += 1

    return hasil


def kab_bentrok(r, text_value):
    """Membedakan 'Kota Malang' dan 'Kabupaten Malang' jika eksplisit."""
    ada_kota = re.search(rf"\bkota {re.escape(r.kab_s)}\b", text_value)
    ada_kab = re.search(rf"\bkab(upaten)? {re.escape(r.kab_s)}\b", text_value)

    return (
        (r.is_kota and ada_kab and not ada_kota)
        or (not r.is_kota and ada_kota and not ada_kab)
    )


def cocokkan(counts, text_value):
    """Desa wajib cocok, total bukti minimal 2 dari 3 kolom wilayah."""
    if not counts:
        return {"status": "KOSONG", "cands": []}

    hasil = []

    for nama in counts:
        for j in DES_INDEX.get(nama, ()):
            r = D.loc[j]

            peran = [
                ("des", r.des_n),
                ("kec", r.kec_n),
                ("kab", None if kab_bentrok(r, text_value) else r.kab_n),
            ]

            dipakai = Counter()
            cr = {}

            for peran_nama, nilai_normalisasi in peran:
                cocok = (
                    bool(nilai_normalisasi)
                    and dipakai[nilai_normalisasi] < counts.get(nilai_normalisasi, 0)
                )

                if cocok:
                    dipakai[nilai_normalisasi] += 1

                cr[peran_nama] = int(cocok)

            pts = sum(cr.values())
            chars = sum(
                len(nilai_normalisasi)
                for peran_nama, nilai_normalisasi in peran
                if cr[peran_nama]
            )

            if cr["des"] and pts >= 2:
                hasil.append(
                    (
                        pts,
                        chars,
                        j,
                        "+".join(
                            peran_nama
                            for peran_nama in ("kab", "kec", "des")
                            if cr[peran_nama]
                        ),
                    )
                )

    if not hasil:
        return {"status": "TIDAK_ADA", "cands": []}

    skor_terbaik = max((item[0], item[1]) for item in hasil)
    kandidat_terbaik = [
        item for item in hasil
        if (item[0], item[1]) == skor_terbaik
    ]

    return {
        "status": "UNIK" if len(kandidat_terbaik) == 1 else "AMBIGU",
        "cands": kandidat_terbaik,
    }


def siapkan_referensi_desa(df_desa):
    """Menyiapkan referensi desa sekaligus mempertahankan ID Bronze."""
    referensi = df_desa[
        ["id", "kabupaten_kota", "kecamatan", "desa_kelurahan"]
    ].copy()

    referensi = referensi.rename(
        columns={
            "id": "desa_id",
            "kabupaten_kota": "kab",
            "kecamatan": "kec",
            "desa_kelurahan": "des",
        }
    )

    referensi["is_kota"] = (
        referensi["kab"].fillna("").str.lower().str.startswith("kota")
    )

    kab_s = referensi["kab"].map(
        lambda nilai: re.sub(
            r"^(kabupaten|kab|kota)\s+",
            "",
            bersih(nilai),
        )
    )

    referensi["kab_s"] = kab_s
    referensi["kab_n"] = kab_s.str.replace(" ", "", regex=False)

    referensi["kec_n"] = referensi["kec"].map(
        lambda nilai: re.sub(
            r"^(kecamatan|kec)\s+",
            "",
            bersih(nilai),
        )
    ).str.replace(" ", "", regex=False)

    referensi["des_n"] = (
        referensi["des"].map(bersih).str.replace(" ", "", regex=False)
    )

    return referensi


def gabung_kandidat_unik(cands_pertama, cands_kedua):
    """Menggabungkan daftar kandidat berdasarkan index referensi desa tanpa duplikat."""
    terlihat = set()
    hasil = []
    for item in list(cands_pertama) + list(cands_kedua):
        idx_ref = item[2]
        if idx_ref not in terlihat:
            terlihat.add(idx_ref)
            hasil.append(item)
    return hasil


def buat_hasil_matching(df_ps):
    """
    Matching nama dan alamat secara independen,
    kemudian membandingkan kedua hasilnya sambil mempertahankan kandidat.
    """
    hasil = {}

    kabupaten_luar = {
        "trenggalek",
        "tulungagung",
        "lamongan",
        "lumajang",
    }

    for i, row in df_ps.iterrows():
        hasil_nama = cocokkan(ngram(row["nama_n"]), row["nama_n"])
        hasil_alamat = cocokkan(ngram(row["alamat_n"]), row["alamat_n"])

        def ambil_desa_id(result):
            if result["status"] != "UNIK":
                return None
            desa_index = result["cands"][0][2]
            return int(D.loc[desa_index, "desa_id"])

        id_nama = ambil_desa_id(hasil_nama)
        id_alamat = ambil_desa_id(hasil_alamat)

        status_nama = hasil_nama["status"]
        status_alamat = hasil_alamat["status"]

        if status_nama == "UNIK" and status_alamat == "UNIK":
            if id_nama == id_alamat:
                status_akhir = "UNIK"
                sumber = "NAMA+ALAMAT"
                kandidat_akhir = hasil_nama["cands"]
            else:
                # Keduanya unik tetapi berbeda desa -> simpan kedua kandidat untuk admin
                status_akhir = "PERLU_REVIEW"
                sumber = "KONFLIK_NAMA_ALAMAT"
                kandidat_akhir = gabung_kandidat_unik(
                    hasil_nama["cands"], hasil_alamat["cands"]
                )

        elif status_nama == "AMBIGU" or status_alamat == "AMBIGU":
            if status_nama == "UNIK":
                # Nama sudah unik, alamat ambigu -> cek apakah id_nama ada di kandidat alamat
                idx_alamat_set = {c[2] for c in hasil_alamat["cands"]}
                if hasil_nama["cands"][0][2] in idx_alamat_set:
                    status_akhir = "UNIK"
                    sumber = "NAMA+ALAMAT"
                    kandidat_akhir = hasil_nama["cands"]
                else:
                    status_akhir = "PERLU_REVIEW"
                    sumber = "NAMA+ALAMAT"
                    kandidat_akhir = gabung_kandidat_unik(
                        hasil_nama["cands"], hasil_alamat["cands"]
                    )
            elif status_alamat == "UNIK":
                idx_nama_set = {c[2] for c in hasil_nama["cands"]}
                if hasil_alamat["cands"][0][2] in idx_nama_set:
                    status_akhir = "UNIK"
                    sumber = "NAMA+ALAMAT"
                    kandidat_akhir = hasil_alamat["cands"]
                else:
                    status_akhir = "PERLU_REVIEW"
                    sumber = "NAMA+ALAMAT"
                    kandidat_akhir = gabung_kandidat_unik(
                        hasil_alamat["cands"], hasil_nama["cands"]
                    )
            else:
                # Keduanya AMBIGU (atau salah satu AMBIGU dan lainnya KOSONG/TIDAK_ADA)
                if status_nama == "AMBIGU" and status_alamat == "AMBIGU":
                    map_nama = {c[2]: c for c in hasil_nama["cands"]}
                    map_alamat = {c[2]: c for c in hasil_alamat["cands"]}
                    irisan_idx = [idx for idx in map_nama if idx in map_alamat]

                    if len(irisan_idx) == 1:
                        idx_tunggal = irisan_idx[0]
                        status_akhir = "UNIK"
                        sumber = "NAMA+ALAMAT"
                        kandidat_akhir = [map_alamat[idx_tunggal]]
                    elif len(irisan_idx) > 1:
                        status_akhir = "AMBIGU"
                        sumber = "NAMA+ALAMAT"
                        kandidat_akhir = [map_alamat[idx] for idx in irisan_idx]
                    else:
                        status_akhir = "AMBIGU"
                        sumber = "NAMA+ALAMAT"
                        kandidat_akhir = gabung_kandidat_unik(
                            hasil_nama["cands"], hasil_alamat["cands"]
                        )
                elif status_nama == "AMBIGU":
                    status_akhir = "AMBIGU"
                    sumber = "NAMA"
                    kandidat_akhir = hasil_nama["cands"]
                else:
                    status_akhir = "AMBIGU"
                    sumber = "ALAMAT"
                    kandidat_akhir = hasil_alamat["cands"]

        elif status_nama == "UNIK" or status_alamat == "UNIK":
            status_akhir = "PERLU_REVIEW"
            if status_nama == "UNIK":
                sumber = "NAMA"
                kandidat_akhir = hasil_nama["cands"]
            else:
                sumber = "ALAMAT"
                kandidat_akhir = hasil_alamat["cands"]

        else:
            status_akhir = "TIDAK_ADA"
            sumber = "NAMA+ALAMAT"
            kandidat_akhir = []

        if status_akhir == "TIDAK_ADA":
            semua_teks = row["nama_n"] + " " + row["alamat_n"]
            token_teks = set(bersih(semua_teks).split())
            if kabupaten_luar & token_teks:
                status_akhir = "KAB_LUAR"

        hasil[i] = {
            "status": status_akhir,
            "sumber": sumber,
            "cands": kandidat_akhir,
            "nama": hasil_nama,
            "alamat": hasil_alamat,
        }

    return hasil


def bentuk_dataframe_hasil(df_ps, hasil, batch_id):
    """Menggabungkan hasil matching nama, alamat, dan keputusan akhir."""
    output = df_ps.copy()
    output = output.rename(columns={"id": "ps_desa_id"})

    matched_ids = []
    candidate_ids_json = []
    match_status = []
    match_source = []
    match_score = []
    match_chars = []
    match_role = []

    nama_status = []
    nama_ids = []
    nama_scores = []
    nama_chars = []
    nama_roles = []

    alamat_status = []
    alamat_ids = []
    alamat_scores = []
    alamat_chars = []
    alamat_roles = []

    verification_status = []

    def ambil_detail(result):
        candidates = result.get("cands", [])
        matched_id = None
        score = None
        chars = None
        role = None

        if candidates:
            best = candidates[0]
            score = int(best[0])
            chars = int(best[1])

            roles = {candidate[3] for candidate in candidates}
            if len(roles) == 1:
                role = next(iter(roles))

            if result["status"] == "UNIK":
                desa_index = best[2]
                matched_id = int(D.loc[desa_index, "desa_id"])

        return matched_id, score, chars, role

    for i in df_ps.index:
        result = hasil[i]

        nama = result["nama"]
        alamat = result["alamat"]

        nama_id, nama_score, nama_char, nama_role = ambil_detail(nama)
        alamat_id, alamat_score, alamat_char, alamat_role = ambil_detail(alamat)

        nama_status.append(nama["status"])
        nama_ids.append(nama_id)
        nama_scores.append(nama_score)
        nama_chars.append(nama_char)
        nama_roles.append(nama_role)

        alamat_status.append(alamat["status"])
        alamat_ids.append(alamat_id)
        alamat_scores.append(alamat_score)
        alamat_chars.append(alamat_char)
        alamat_roles.append(alamat_role)

        status = result["status"]
        candidates = result.get("cands", [])

        matched_id = None
        score = None
        chars = None
        role = None

        # Ekstrak seluruh ID desa kandidat tanpa duplikat sambil menjaga urutan skor
        daftar_desa_id = []
        for cand in candidates:
            did = int(D.loc[cand[2], "desa_id"])
            if did not in daftar_desa_id:
                daftar_desa_id.append(did)

        if candidates:
            best = candidates[0]
            score = int(best[0])
            chars = int(best[1])
            role = best[3]

            if status == "UNIK":
                matched_id = int(D.loc[best[2], "desa_id"])

        matched_ids.append(matched_id)
        candidate_ids_json.append(json.dumps(daftar_desa_id))
        match_status.append(status)
        match_source.append(result.get("sumber"))
        match_score.append(score)
        match_chars.append(chars)
        match_role.append(role)

        verification_status.append(
            "PENDING"
            if status in ("PERLU_REVIEW", "AMBIGU")
            else "NOT_REQUIRED"
        )

    output["matched_desa_id"] = matched_ids
    output["candidate_desa_ids"] = candidate_ids_json
    output["match_status"] = match_status
    output["match_source"] = match_source
    output["match_score"] = match_score
    output["match_chars"] = match_chars
    output["match_role"] = match_role

    output["nama_match_status"] = nama_status
    output["nama_matched_desa_id"] = nama_ids
    output["nama_match_score"] = nama_scores
    output["nama_match_chars"] = nama_chars
    output["nama_match_role"] = nama_roles

    output["alamat_match_status"] = alamat_status
    output["alamat_matched_desa_id"] = alamat_ids
    output["alamat_match_score"] = alamat_scores
    output["alamat_match_chars"] = alamat_chars
    output["alamat_match_role"] = alamat_roles

    output["verification_status"] = verification_status
    output["match_batch_id"] = batch_id

    output["verified_desa_id"] = None
    output["verified_by"] = None
    output["verified_at"] = None
    output["review_note"] = None

    return output


def simpan_hasil(df_hasil, engine):
  """
    Menyimpan hasil melalui temporary staging table lalu upsert
    berdasarkan ps_desa_id tanpa merusak verifikasi admin yang sudah ada.
    """
  from io import StringIO

  kolom_target = [
      "ps_desa_id",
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
      "matched_desa_id",
      "candidate_desa_ids",
      "match_status",
      "match_source",
      "match_score",
      "match_chars",
      "match_role",
      "nama_match_status",
      "nama_matched_desa_id",
      "nama_match_score",
      "nama_match_chars",
      "nama_match_role",
      "alamat_match_status",
      "alamat_matched_desa_id",
      "alamat_match_score",
      "alamat_match_chars",
      "alamat_match_role",
      "verification_status",
      "verified_desa_id",
      "verified_by",
      "verified_at",
      "review_note",
      "match_batch_id",
  ]

  df_simpan = df_hasil[kolom_target].copy()

  # Pastikan kolom integer nullable tidak berubah jadi float (misal 123.0) saat di-export ke CSV
  kolom_int_nullable = [
      "matched_desa_id",
      "match_score",
      "match_chars",
      "nama_matched_desa_id",
      "nama_match_score",
      "nama_match_chars",
      "alamat_matched_desa_id",
      "alamat_match_score",
      "alamat_match_chars",
      "verified_desa_id",
  ]
  for col in kolom_int_nullable:
    df_simpan[col] = pd.to_numeric(df_simpan[col], errors="coerce").astype(
        "Int64"
    )

  kolom_sql_select = ", ".join(
      f'"{kolom}"::jsonb' if kolom == "candidate_desa_ids" else f'"{kolom}"'
      for kolom in kolom_target
  )
  kolom_sql_insert = ", ".join(f'"{kolom}"' for kolom in kolom_target)

  kolom_update = [
      kolom
      for kolom in kolom_target
      if kolom
      not in {
          "ps_desa_id",
          "verification_status",
          "verified_desa_id",
          "verified_by",
          "verified_at",
          "review_note",
      }
  ]
  set_sql = ",\n                ".join(
      f'"{kolom}" = EXCLUDED."{kolom}"' for kolom in kolom_update
  )

  with engine.begin() as conn:
    conn.execute(text("""
                CREATE TEMP TABLE stg_ps_desa_match
                (LIKE silver.ps_desa_match INCLUDING DEFAULTS)
                ON COMMIT DROP
                """))

    conn.execute(text("""
                ALTER TABLE stg_ps_desa_match
                ALTER COLUMN candidate_desa_ids TYPE TEXT
                """))

    # Menggunakan PostgreSQL COPY versi psycopg3
    buffer = StringIO()
    df_simpan.to_csv(
        buffer, sep="\t", header=False, index=False, na_rep="\\N"
    )
    buffer.seek(0)

    raw_conn = conn.connection
    with raw_conn.cursor() as cur:
        with cur.copy(
            f"COPY stg_ps_desa_match ({kolom_sql_insert}) FROM STDIN WITH"
            " (FORMAT CSV, DELIMITER E'\\t', NULL '\\N')"
        ) as copy:
            copy.write(buffer.getvalue())

    conn.execute(text(f"""
                INSERT INTO silver.ps_desa_match AS target ({kolom_sql_insert})
                SELECT {kolom_sql_select}
                FROM stg_ps_desa_match
                ON CONFLICT (ps_desa_id)
                DO UPDATE SET
                    {set_sql},
                    "verification_status" = CASE
                        WHEN target."verification_status" IN ('VERIFIED', 'REJECTED')
                        THEN target."verification_status"
                        ELSE EXCLUDED."verification_status"
                    END,
                    "verified_desa_id" = CASE
                        WHEN target."verification_status" IN ('VERIFIED', 'REJECTED')
                        THEN target."verified_desa_id"
                        ELSE EXCLUDED."verified_desa_id"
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
    global D, DES_INDEX

    engine = get_engine()
    batch_id = str(uuid.uuid4())

    print("Membaca data Bronze...")
    df_desa = pd.read_sql("SELECT * FROM bronze.desa_raw", engine)
    df_ps = pd.read_sql("SELECT * FROM bronze.ps_desa_raw", engine)

    if df_desa.empty:
        raise ValueError("bronze.desa_raw tidak memiliki data.")
    if df_ps.empty:
        raise ValueError("bronze.ps_desa_raw tidak memiliki data.")
    if df_desa["id"].duplicated().any():
        raise ValueError("Ditemukan ID duplikat pada bronze.desa_raw.")
    if df_ps["id"].duplicated().any():
        raise ValueError("Ditemukan ID duplikat pada bronze.ps_desa_raw.")

    D = siapkan_referensi_desa(df_desa)
    DES_INDEX = D.groupby("des_n").groups

    df_ps["alamat_bersih"] = df_ps["customer_address"].map(bersih_alamat)
    df_ps["alamat_n"] = df_ps["alamat_bersih"].map(bersih)
    df_ps["nama_n"] = df_ps["customer_name"].map(bersih)

    print(f"DATA DESA terbaca: {len(df_desa)} baris.")
    print(f"DATA PS DESA terbaca: {len(df_ps)} baris.")
    print(f"Indeks nama desa: {len(DES_INDEX)} nama unik.")

    hasil = buat_hasil_matching(df_ps)

    print("\nRingkasan hasil matching:")
    ringkasan = pd.Series(
        {i: result["status"] for i, result in hasil.items()},
        name="status",
    ).value_counts(dropna=False)
    print(ringkasan.to_string())

    df_hasil = bentuk_dataframe_hasil(df_ps, hasil, batch_id)

    jumlah_unik = int((df_hasil["match_status"] == "UNIK").sum())
    jumlah_id_terisi = int(df_hasil["matched_desa_id"].notna().sum())

    if jumlah_unik != jumlah_id_terisi:
        raise ValueError(
            "Validasi gagal: jumlah status UNIK tidak sama "
            "dengan jumlah matched_desa_id yang terisi."
        )

    status_non_unik = df_hasil["match_status"] != "UNIK"
    if df_hasil.loc[status_non_unik, "matched_desa_id"].notna().any():
        raise ValueError(
            "Validasi gagal: ada hasil non-UNIK yang memiliki matched_desa_id."
        )

    jumlah_review = int(
        df_hasil["match_status"].isin(["PERLU_REVIEW", "AMBIGU"]).sum()
    )
    jumlah_pending = int(
        (df_hasil["verification_status"] == "PENDING").sum()
    )

    if jumlah_review != jumlah_pending:
        raise ValueError(
            "Validasi gagal: jumlah PERLU_REVIEW/AMBIGU tidak sama "
            "dengan jumlah verification_status PENDING."
        )

    print("\nMenyimpan hasil ke silver.ps_desa_match...")
    simpan_hasil(df_hasil, engine)

    verifikasi = pd.read_sql(
        text(
            """
            SELECT match_status, COUNT(*) AS jumlah
            FROM silver.ps_desa_match
            WHERE match_batch_id = :batch_id
            GROUP BY match_status
            ORDER BY match_status
            """
        ),
        engine,
        params={"batch_id": batch_id},
    )

    total_batch = int(verifikasi["jumlah"].sum()) if not verifikasi.empty else 0

    print("\nVerifikasi penyimpanan:")
    print(verifikasi.to_string(index=False))
    print(f"\nTotal hasil pada batch ini: {total_batch}")
    print(f"Batch ID: {batch_id}")

    if total_batch != len(df_ps):
        raise RuntimeError(
            f"Jumlah data tersimpan ({total_batch}) tidak sama "
            f"dengan jumlah sumber ({len(df_ps)})."
        )

    print("\nProses matching desa selesai.")


if __name__ == "__main__":
    main()