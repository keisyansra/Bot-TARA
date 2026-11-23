
import re
import unicodedata

import pandas as pd

from etl.common.db import get_engine
from collections import Counter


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

    abaikan = {
        "jawa timur",
        "jatim",
        "indonesia",
        "nan",
    }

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

D = None
DES_INDEX = None

def kab_bentrok(r, text):
    """'kota malang' vs 'kabupaten malang' yang ditulis eksplisit."""
    ada_kota = re.search(rf"\bkota {re.escape(r.kab_s)}\b", text)
    ada_kab = re.search(rf"\bkab(upaten)? {re.escape(r.kab_s)}\b", text)

    return (
        (r.is_kota and ada_kab and not ada_kota)
        or (not r.is_kota and ada_kota and not ada_kab)
    )


def cocokkan(counts, text):
    """Desa wajib cocok, total >=2 dari 3 kolom."""
    if not counts:
        return {"status": "KOSONG", "cands": []}

    hasil = []

    for nama in counts:
        for j in DES_INDEX.get(nama, ()):
            r = D.loc[j]

            peran = [
                ("des", r.des_n),
                ("kec", r.kec_n),
                ("kab", None if kab_bentrok(r, text) else r.kab_n),
            ]

            dipakai = Counter()
            cr = {}

            for p, n in peran:
                ok = bool(n) and dipakai[n] < counts.get(n, 0)

                if ok:
                    dipakai[n] += 1

                cr[p] = int(ok)

            pts = sum(cr.values())
            chars = sum(
                len(n)
                for p, n in peran
                if cr[p]
            )

            # if nama == "suruh":
            #     print("DEBUG:", r.kab, r.kec, r.des)
            #     print("DEBUG skor:", cr, "total:", pts, "counts:", counts)

            if cr["des"] and pts >= 2:
                hasil.append((
                    pts,
                    chars,
                    j,
                    "+".join(
                        p for p in ("kab", "kec", "des")
                        if cr[p]
                    ),
                ))

    if not hasil:
        return {"status": "TIDAK_ADA", "cands": []}

    best = max((h[0], h[1]) for h in hasil)
    top = [
        h for h in hasil
        if (h[0], h[1]) == best
    ]

    return {
        "status": "UNIK" if len(top) == 1 else "AMBIGU",
        "cands": top,
    }


def main():
    engine = get_engine()

    df_desa = pd.read_sql("SELECT * FROM bronze.desa_raw", engine)
    df_ps = pd.read_sql("SELECT * FROM bronze.ps_desa_raw", engine)

    # Menyiapkan indeks desa sesuai notebook
    D = df_desa[
        ["kabupaten_kota", "kecamatan", "desa_kelurahan"]
    ].copy()

    D.columns = ["kab", "kec", "des"]

    D["is_kota"] = D["kab"].fillna("").str.lower().str.startswith("kota")

    kab_s = D["kab"].map(
        lambda x: re.sub(
            r"^(kabupaten|kab|kota)\s+",
            "",
            bersih(x),
        )
    )
    D["kab_s"] = kab_s
    D["kab_n"] = kab_s.str.replace(" ", "", regex=False)

    D["kec_n"] = D["kec"].map(
        lambda x: re.sub(
            r"^(kecamatan|kec)\s+",
            "",
            bersih(x),
        )
    ).str.replace(" ", "", regex=False)

    D["des_n"] = D["des"].map(bersih).str.replace(" ", "", regex=False)

    print("\nCek kandidat Sidomulyo:")
    print(
        D.loc[
            [3004, 3095],
            ["kab", "kec", "des", "kab_n", "kec_n", "des_n"]
        ].to_string()
    )
    DES_INDEX = D.groupby("des_n").groups

    print("\nCek desa Pungpungan:")
    print(
        D[D["des_n"].str.contains("pungpungan", na=False)][
            ["kab", "kec", "des", "kab_n", "kec_n", "des_n"]
        ].to_string(index=False)
    )

    print("\nCek semua desa bernama Suruh:")
    print(
        D[D["des_n"] == "suruh"][
            ["kab", "kec", "des", "kab_n", "kec_n", "des_n"]
        ].to_string(index=False)
    )

    globals()["D"] = D
    globals()["DES_INDEX"] = DES_INDEX

    # Menyiapkan teks pelanggan
    df_ps["alamat_bersih"] = df_ps["customer_address"].map(bersih_alamat)

    print(df_ps[["customer_address", "alamat_bersih"]].head(10).to_string(index=False))
    df_ps["alamat_n"] = df_ps["alamat_bersih"].map(bersih)
    df_ps["nama_n"] = df_ps["customer_name"].map(bersih)

    print("\nCek alamat Pungpungan:")
    print(
        df_ps.loc[107, [
            "customer_name",
            "customer_address",
            "alamat_bersih",
            "alamat_n",
            "nama_n"
        ]].to_string()
    )

    print(f"DATA DESA terbaca: {len(df_desa)} baris.")
    print(f"DATA PS DESA terbaca: {len(df_ps)} baris.")
    print(f"Indeks nama desa: {len(DES_INDEX)} nama unik.")

    print("\nContoh normalisasi wilayah:")
    print(
        D[["kab", "kec", "des", "kab_n", "kec_n", "des_n"]]
        .head(5)
        .to_string(index=False)
    )

    print("\nContoh n-gram alamat pelanggan:")
    for _, r in df_ps.head(3).iterrows():
        print(f"\nNama: {r['customer_name']}")
        print(f"Alamat: {r['alamat_bersih']}")
        print(f"N-gram: {ngram(r['alamat_bersih'])}")

    # Matching seluruh data pelanggan berdasarkan alamat
    hasil = {}

    for i, r in df_ps.iterrows():
        hasil_alamat = cocokkan(
            ngram(r["alamat_n"]),
            r["alamat_n"],
        )
        hasil_alamat["sumber"] = "ALAMAT"
        hasil[i] = hasil_alamat

    # Fallback menggunakan nama + alamat jika hasil alamat bukan UNIK
    for i in [
        i for i, r in hasil.items()
        if r["status"] != "UNIK"
    ]:
        r = df_ps.loc[i]

        hasil_fallback = cocokkan(
            ngram(r["nama_n"]) | ngram(r["alamat_n"]),
            r["nama_n"] + " " + r["alamat_n"],
        )

        if hasil_fallback["status"] in ("UNIK", "AMBIGU"):
            hasil_fallback["sumber"] = "NAMA+ALAMAT"
            hasil[i] = hasil_fallback
        else:
            hasil[i]["status"] = (
                "TIDAK_ADA"
                if hasil[i]["status"] != "AMBIGU"
                else "AMBIGU"
            )

    # Tandai kabupaten yang memang tidak ada di DATA DESA
    LUAR = {"trenggalek", "tulungagung", "lamongan", "lumajang"}

    for i, r in hasil.items():
        if (
            r["status"] == "TIDAK_ADA"
            and LUAR & set(
                ngram(df_ps.loc[i, "nama_n"])
                | ngram(df_ps.loc[i, "alamat_n"])
            )
        ):
            r["status"] = "KAB_LUAR"

    # Ringkasan hasil matching
    print("\nRingkasan hasil matching:")
    print(
        pd.crosstab(
            pd.Series(
                {i: r["sumber"] for i, r in hasil.items()},
                name="sumber",
            ),
            pd.Series(
                {i: r["status"] for i, r in hasil.items()},
                name="status",
            ),
        )
    )

    print("\nCek hasil matching Pungpungan:")
    for i, r in hasil.items():
        if i == 107:
            print("Nama:", df_ps.loc[i, "customer_name"])
            print("Alamat:", df_ps.loc[i, "alamat_bersih"])
            print("Status:", r["status"])
            print("Sumber:", r["sumber"])
            print("Kandidat:", r.get("cands", []))

    print("\nData yang perlu diperiksa:")
    for i, r in hasil.items():
        if r["status"] in ("AMBIGU", "TIDAK_ADA"):
            print(
                f"\nIndex: {i}",
                f"\nNama: {df_ps.loc[i, 'customer_name']}",
                f"\nAlamat: {df_ps.loc[i, 'customer_address']}",
                f"\nStatus: {r['status']}",
                f"\nSumber: {r['sumber']}",
                f"\nKandidat: {r.get('cands', [])}",
            )

    # print("\nTes matching:")
    # for _, r in df_ps.head(5).iterrows():
    #     # Tahap 1: matching berdasarkan alamat
    #     counts_alamat = ngram(r["alamat_bersih"])
    #     hasil = cocokkan(counts_alamat, r["alamat_n"])

    #     sumber = "ALAMAT"

    #     # Tahap 2: fallback menggunakan nama + alamat
    #     if hasil["status"] != "UNIK":
    #         counts_gabungan = (
    #             ngram(r["nama_n"]) | counts_alamat
    #         )
    #         teks_gabungan = f'{r["nama_n"]} {r["alamat_n"]}'
    #         hasil_fallback = cocokkan(counts_gabungan, teks_gabungan)

    #         if hasil_fallback["status"] in ("UNIK", "AMBIGU"):
    #             hasil = hasil_fallback
    #             sumber = "NAMA+ALAMAT"

    #     print("\nNama:", r["customer_name"])
    #     print("Alamat bersih:", r["alamat_bersih"])
    #     print("Sumber:", sumber)
    #     print("Status:", hasil["status"])
    #     print("Kandidat:", hasil.get("cands", []))

    #     if hasil.get("cands"):
    #         for kandidat in hasil["cands"]:
    #             print("Detail kandidat:", D.loc[kandidat[2]].to_dict())

if __name__ == "__main__":
    main()      