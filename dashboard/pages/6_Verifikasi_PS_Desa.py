import os
import requests
import streamlit as st

from utils.api_client import api_get, api_post, show_error
from utils.auth import current_admin
from utils.ui import (
    inject_css,
    render_header,
    render_sidebar,
    render_topbar,
)


# =========================================================
# 1. KONFIGURASI HALAMAN
# =========================================================

st.set_page_config(
    page_title="Verifikasi PS DESA | TARA",
    layout="wide",
)

inject_css()
render_sidebar("Verifikasi PS DESA")
render_topbar(["Verifikasi PS DESA"])

render_header(
    "Verifikasi PS DESA",
    "Kelola verifikasi data pelanggan dan lihat riwayat verifikasi.",
)


@st.dialog("Hasil Proses Data — PS DESA")
def show_result_dialog(info: dict):
  st.success(info.get("title", "Proses berhasil!"))

  ps_info = info.get("ps_desa") or {}
  match_info = info.get("matching") or info.get("silver") or {}

  if ps_info:
    d_col1, d_col2 = st.columns(2)
    d_col1.metric("Data Baru (Inserted)", ps_info.get("inserted", 0))
    d_col2.metric("Data Diperbarui (Updated)", ps_info.get("updated", 0))

  status_counts = (
      match_info.get("status_counts")
      or match_info.get("summary")
      or info.get("status_counts")
  )
  if isinstance(status_counts, dict) and status_counts:
    st.divider()
    st.caption("Rincian Status Matching Silver:")
    for status_name, jumlah in status_counts.items():
      st.write(f"- **{status_name}:** {jumlah} baris")

  if info.get("message"):
    st.info(info["message"])

  if st.button("Tutup", type="primary", use_container_width=True):
    st.rerun()


if "ps_desa_process_result" in st.session_state:
  result_info = st.session_state.pop("ps_desa_process_result")
  show_result_dialog(result_info)


@st.dialog("Sync Google Sheet — PS DESA")
def show_sync_desa_dialog():
  st.info(
      "Sistem akan menarik data terbaru langsung dari Google Sheets resmi PS"
      " DESA dengan mode upsert. Riwayat verifikasi admin yang sudah ada tetap"
      " aman."
  )

  if st.button(
      "🔄 Jalankan Sinkronisasi Sekarang",
      type="primary",
      use_container_width=True,
  ):
    with st.spinner(
        "Menyinkronkan data dari Google Sheets dan menjalankan matching..."
    ):
      res = api_post(
          "/api/admin/ps-desa/sync-sheet",
          json={"triggered_by": str(admin_name)},
      )
      if api_has_error(res):
        err_msg = (
          (res.get("data") or {}).get("detail")
          or res.get("error")
          or "Gagal menyinkronkan data."
        )
        st.error(f"Gagal sync: {err_msg}")
      else:
        st.session_state.pop("ps_desa_candidate_cache", None)
        body = res.get("data") or {}
        detail = body.get("detail", {})
        st.session_state["ps_desa_process_result"] = {
            "title": "Sinkronisasi Google Sheet PS DESA berhasil!",
            "ps_desa": detail.get("ps_desa", {}),
            "matching": detail.get("matching") or detail.get("silver") or {},
            "message": body.get("message"),
        }
        st.rerun()


@st.dialog("Import Data — PS DESA")
def show_import_desa_dialog():
  st.caption(
      "Unggah file Excel (.xlsx) yang memiliki sheet 'DATA PS DESA' (dan"
      " opsional 'DATA DESA') atau file CSV. Data diproses dengan mode upsert"
      " tanpa menghapus riwayat verifikasi."
  )
  uploaded_file = st.file_uploader(
      "Pilih file Excel atau CSV",
      type=["xlsx", "xls", "csv"],
      key="upload_ps_desa_file",
  )

  if st.button(
      "Upload & Proses Data",
      type="primary",
      use_container_width=True,
      disabled=uploaded_file is None,
  ):
    with st.spinner("Mengunggah dan memproses data PS DESA..."):
      api_base = os.getenv("API_BASE_URL", "http://api:8000").rstrip("/")
      try:
        resp = requests.post(
            f"{api_base}/api/admin/ps-desa/import",
            files={
                "file": (
                    uploaded_file.name,
                    uploaded_file.getvalue(),
                    uploaded_file.type,
                )
            },
            data={"uploaded_by": str(admin_name)},
            timeout=180,
        )
        if not resp.ok:
          st.error(f"Gagal import ({resp.status_code}): {resp.text}")
        else:
          body = resp.json()
          st.session_state.pop("ps_desa_candidate_cache", None)
          detail = body.get("detail", {})
          st.session_state["ps_desa_process_result"] = {
              "title": f"Import '{uploaded_file.name}' berhasil diproses!",
              "ps_desa": detail.get("ps_desa", {}),
              "matching": detail.get("matching") or detail.get("silver") or {},
              "message": body.get("message"),
          }
          st.rerun()
      except Exception as exc:
        st.error(f"Terjadi kesalahan koneksi saat upload: {exc}")


_, col_btn_sync, col_btn_imp = st.columns([5.2, 2.4, 2.4])
with col_btn_sync:
  if st.button("🔄 Sync Google Sheet", use_container_width=True):
    show_sync_desa_dialog()
with col_btn_imp:
  if st.button("📤 Import Data", type="primary", use_container_width=True):
    show_import_desa_dialog()


# =========================================================
# 2. HELPER API RESPONSE
# =========================================================


def extract_rows(result):
  """Mengambil list data dari response API."""

  if not result or result.get("error") or result.get("ok") is False:
    return []

  body = result.get("data") or {}

  if isinstance(body, dict):
    rows = body.get("data") or []
    return rows if isinstance(rows, list) else []

  if isinstance(body, list):
    return body

  return []


def api_has_error(result):
  return not result or bool(result.get("error")) or result.get("ok") is False


# =========================================================
# 3. HELPER PENCARIAN KANDIDAT OTOMATIS
# =========================================================

STOPWORDS = {
    "PEMDES",
    "DESA",
    "KELURAHAN",
    "PEMERINTAH",
    "BALAI",
    "KANTOR",
    "JAWA",
    "TIMUR",
    "JATIM",
    "KAB",
    "KABUPATEN",
    "KOTA",
}


def get_search_keywords(customer_name):
  words = (customer_name or "").upper().replace(",", " ").split()
  keywords = []

  for word in words:
    word = word.strip(".,/-")

    if len(word) < 4 or word in STOPWORDS:
      continue

    if word not in keywords:
      keywords.append(word)

  return keywords[:4]


def get_auto_candidates(customer_name):
  keywords = get_search_keywords(customer_name)
  candidates = {}
  errors = []

  for keyword in keywords:
    result = api_get(
        "/api/admin/ps-desa/desa-search",
        params={"q": keyword},
    )

    if api_has_error(result):
      errors.append(str(result.get("error") or "Gagal menghubungi API"))
      continue

    for row in extract_rows(result):
      desa_id = row.get("id")
      if desa_id is not None:
        candidates[desa_id] = row

  def calculate_relevance(row):
    desa = str(row.get("desa_kelurahan") or "").upper()
    kecamatan = str(row.get("kecamatan") or "").upper()
    kabupaten = str(row.get("kabupaten_kota") or "").upper()

    desa_score = 0
    kecamatan_score = 0
    kabupaten_score = 0

    for keyword in keywords:
      if keyword == desa:
        desa_score += 5
      elif keyword in desa:
        desa_score += 3

      if keyword == kecamatan:
        kecamatan_score += 4
      elif keyword in kecamatan:
        kecamatan_score += 2

      if keyword == kabupaten:
        kabupaten_score += 2
      elif keyword in kabupaten:
        kabupaten_score += 1

    return desa_score, kecamatan_score, kabupaten_score

  sorted_candidates = sorted(
      candidates.values(),
      key=calculate_relevance,
      reverse=True,
  )

  return sorted_candidates[:15], keywords, errors


# =========================================================
# 4. HELPER IDENTITAS ADMIN
# =========================================================

admin = current_admin() or {}
admin_name = admin.get("name") or admin.get("id") or "Administrator"


# =========================================================
# 5. DIALOG PEMBATALAN VERIFIKASI
# =========================================================


@st.dialog("Batalkan Verifikasi PS DESA")
def show_cancel_dialog(row):
  st.warning(
      "Pembatalan akan mengembalikan data ke antrean Perlu Verifikasi. "
      "Riwayat tindakan tetap disimpan pada audit log."
  )

  st.write(f"**ID PS DESA:** {row.get('ps_desa_id', '-')}")
  st.write(f"**Nama Pelanggan:** {row.get('customer_name') or '-'}")

  reason = st.text_area(
      "Alasan pembatalan",
      placeholder="Tuliskan alasan mengapa verifikasi ini dibatalkan.",
      key=f"cancel_reason_{row.get('ps_desa_id')}",
  )

  c_col1, c_col2 = st.columns(2)

  with c_col1:
    if st.button(
        "Kembali",
        use_container_width=True,
        key=f"cancel_back_{row.get('ps_desa_id')}",
    ):
      st.rerun()

  with c_col2:
    if st.button(
        "Ya, Batalkan",
        type="primary",
        use_container_width=True,
        key=f"cancel_confirm_{row.get('ps_desa_id')}",
        disabled=not reason.strip(),
    ):
      payload = {
          "cancelled_by": str(admin_name),
          "reason": reason.strip(),
      }

      result = api_post(
          f"/api/admin/ps-desa/{row.get('ps_desa_id')}/cancel",
          json=payload,
      )

      if api_has_error(result):
        show_error(result)
      else:
        st.session_state.pop("ps_desa_candidate_cache", None)
        st.success("Verifikasi berhasil dibatalkan.")
        st.info(
            "Status telah diperbarui di Silver. "
            "Jalankan ETL Gold agar gold.ps_desa_final ikut diperbarui."
        )
        st.rerun()


# =========================================================
# 6. NAVIGASI HALAMAN
# =========================================================

if "ps_desa_page" not in st.session_state:
  st.session_state["ps_desa_page"] = "pending"

nav_col1, nav_col2 = st.columns(2)

with nav_col1:
  if st.button(
      "PERLU VERIFIKASI",
      use_container_width=True,
      type=(
          "primary"
          if st.session_state["ps_desa_page"] == "pending"
          else "secondary"
      ),
  ):
    st.session_state["ps_desa_page"] = "pending"
    st.rerun()

with nav_col2:
  if st.button(
      "RIWAYAT VERIFIKASI",
      use_container_width=True,
      type=(
          "primary"
          if st.session_state["ps_desa_page"] == "history"
          else "secondary"
      ),
  ):
    st.session_state["ps_desa_page"] = "history"
    st.rerun()


# =========================================================
# 7. TAB PERLU VERIFIKASI
# =========================================================

if st.session_state["ps_desa_page"] == "pending":
  result = api_get("/api/admin/ps-desa/reviews")

  if api_has_error(result):
    show_error(result)
  else:
    reviews = extract_rows(result)

    perlu_review = sum(
        1 for row in reviews if row.get("match_status") == "PERLU_REVIEW"
    )
    ambigu = sum(1 for row in reviews if row.get("match_status") == "AMBIGU")

    m_col1, m_col2, m_col3 = st.columns(3)
    m_col1.metric("Menunggu Verifikasi", len(reviews))
    m_col2.metric("Perlu Review", perlu_review)
    m_col3.metric("Matching Ambigu", ambigu)

    st.divider()

    if not reviews:
      st.success("Tidak ada data PS DESA yang menunggu verifikasi.")
    else:
      st.subheader("1. Pilih Data PS DESA")

      review_options = {
          row["ps_desa_id"]: row
          for row in reviews
          if row.get("ps_desa_id") is not None
      }

      selected_id = st.selectbox(
          "Pilih pelanggan yang akan diverifikasi",
          options=list(review_options.keys()),
          format_func=lambda ps_id: (
              f"ID {ps_id} — "
              f"{review_options[ps_id].get('customer_name') or 'Tanpa Nama'}"
          ),
          key="selected_ps_desa",
      )

      selected = review_options[selected_id]
      customer_name = selected.get("customer_name") or "-"
      customer_address = selected.get("customer_address") or "-"

      st.subheader("2. Informasi Pelanggan")

      with st.container(border=True):
        st.markdown(f"### {customer_name}")

        info_col1, info_col2 = st.columns(2)
        with info_col1:
          st.caption("ID PS DESA")
          st.write(selected_id)

        with info_col2:
          st.caption("Alamat Pelanggan")
          st.write(customer_address)

        st.caption(f"Status matching: {selected.get('match_status') or '-'}")

      st.subheader("3. Kandidat Desa yang Mungkin Sesuai")
      st.caption(
          "Kandidat dicari otomatis berdasarkan kata penting dari nama "
          "pelanggan. Urutan kandidat hanya menunjukkan relevansi teks, "
          "bukan kepastian bahwa wilayah tersebut benar."
      )

      silver_candidates = selected.get("candidate_desas") or []

      if silver_candidates:
        st.info(
            "Kandidat langsung dari hasil matching Silver"
            f" ({len(silver_candidates)} desa):"
        )
        for sc in silver_candidates:
          st.write(
              f"- **{sc.get('desa_kelurahan', '-')}** — "
              f"Kec. {sc.get('kecamatan', '-')} — "
              f"{sc.get('kabupaten_kota', '-')} (ID: {sc.get('id')})"
          )

      cache = st.session_state.setdefault("ps_desa_candidate_cache", {})

      if selected_id not in cache:
        with st.spinner("Mencari kandidat desa..."):
          auto_cands, keywords, errors = get_auto_candidates(customer_name)
          merged = {}
          for sc in silver_candidates:
            if sc.get("id") is not None:
              merged[sc["id"]] = sc
          for ac in auto_cands:
            if ac.get("id") is not None and ac["id"] not in merged:
              merged[ac["id"]] = ac

          cache[selected_id] = {
              "candidates": list(merged.values()),
              "keywords": keywords,
              "errors": errors,
          }

      candidate_data = cache[selected_id]
      candidates = candidate_data["candidates"]
      keywords = candidate_data["keywords"]
      errors = candidate_data["errors"]

      if keywords:
        st.caption("Kata pencarian otomatis: " + ", ".join(keywords))

      if errors and not candidates:
        st.error(
            "Pencarian kandidat gagal. Periksa koneksi API, "
            "kemudian muat ulang halaman."
        )
      elif not candidates:
        st.warning(
            "Belum ditemukan kandidat desa. Data ini memerlukan "
            "informasi tambahan atau pemeriksaan manual."
        )
      else:
        st.write(f"Ditemukan {len(candidates)} kandidat desa.")

        candidate_options = {
            row["id"]: row for row in candidates if row.get("id") is not None
        }

        def candidate_label(desa_id):
          row = candidate_options[desa_id]
          desa = row.get("desa_kelurahan") or "-"
          kecamatan = row.get("kecamatan") or "-"
          kabupaten = row.get("kabupaten_kota") or "-"
          return f"{desa} — {kecamatan} — {kabupaten}"

        selected_desa_id = st.selectbox(
            "Pilih desa yang paling sesuai",
            options=list(candidate_options.keys()),
            format_func=candidate_label,
            index=None,
            placeholder="Pilih kandidat desa...",
            key=f"candidate_{selected_id}",
        )

        if selected_desa_id is not None:
          desa = candidate_options[selected_desa_id]

          with st.container(border=True):
            st.markdown("### Desa yang Dipilih")
            st.write(
                "**Desa/Kelurahan:** "
                f"{desa.get('desa_kelurahan') or '-'}"
            )
            st.write(f"**Kecamatan:** {desa.get('kecamatan') or '-'}")
            st.write(
                "**Kabupaten/Kota:** "
                f"{desa.get('kabupaten_kota') or '-'}"
            )
            st.caption(f"ID Desa Bronze: {selected_desa_id}")

          st.divider()
          st.subheader("4. Konfirmasi Verifikasi")

          review_note = st.text_area(
              "Catatan Verifikasi (Opsional)",
              placeholder=(
                  "Contoh: Dipilih berdasarkan kesesuaian "
                  "nama desa dan kecamatan."
              ),
              key=f"review_note_{selected_id}",
          )

          confirmation = st.checkbox(
              "Saya telah memeriksa informasi pelanggan "
              "dan memilih desa yang sesuai.",
              key=f"confirm_{selected_id}",
          )

          if st.button(
              "Simpan Verifikasi",
              type="primary",
              use_container_width=True,
              disabled=not confirmation,
          ):
            payload = {
                "verified_desa_id": int(selected_desa_id),
                "verified_by": str(admin_name),
                "review_note": review_note.strip() or None,
            }

            save_result = api_post(
                f"/api/admin/ps-desa/{selected_id}/verify",
                json=payload,
            )

            if api_has_error(save_result):
              show_error(save_result)
            else:
              st.success("Verifikasi PS DESA berhasil disimpan.")
              st.info(
                  "Data telah diperbarui di Silver. "
                  "Jalankan ETL Gold untuk memperbarui "
                  "gold.ps_desa_final."
              )
              st.session_state.pop("ps_desa_candidate_cache", None)
              st.rerun()


# =========================================================
# 8. TAB RIWAYAT VERIFIKASI
# =========================================================

elif st.session_state["ps_desa_page"] == "history":
  st.subheader("Riwayat Verifikasi")

  history_result = api_get("/api/admin/ps-desa/verified")

  if api_has_error(history_result):
    show_error(history_result)
  else:
    history = extract_rows(history_result)

    if not history:
      st.info("Belum ada data PS DESA yang diverifikasi.")
    else:
      st.caption(
          f"Total {len(history)} data telah diverifikasi. "
          "Gunakan tombol Batalkan jika verifikasi perlu dikoreksi."
      )

      header = st.columns([0.7, 1.7, 2.0, 1.5, 1.5, 1.0])
      header[0].markdown("**ID**")
      header[1].markdown("**Nama Pelanggan**")
      header[2].markdown("**Desa Terverifikasi**")
      header[3].markdown("**Kecamatan**")
      header[4].markdown("**Diverifikasi Oleh**")
      header[5].markdown("**Aksi**")

      st.divider()

      for row in history:
        ps_desa_id = row.get("ps_desa_id")
        desa_name = row.get("desa_kelurahan") or "-"

        columns = st.columns([0.7, 1.7, 2.0, 1.5, 1.5, 1.0])

        columns[0].write(ps_desa_id if ps_desa_id is not None else "-")
        columns[1].write(row.get("customer_name") or "-")
        columns[2].write(desa_name)
        columns[3].write(row.get("kecamatan") or "-")
        columns[4].write(row.get("verified_by") or "-")

        if columns[5].button(
            "Batalkan",
            key=f"cancel_verification_{ps_desa_id}",
            use_container_width=True,
        ):
          show_cancel_dialog(row)

        with st.expander(
            f"Detail ID {ps_desa_id}",
            expanded=False,
        ):
          st.write(
              f"**Alamat Pelanggan:** {row.get('customer_address') or '-'}"
          )
          st.write(
              f"**Kabupaten/Kota:** {row.get('kabupaten_kota') or '-'}"
          )
          st.write(
              f"**Tanggal Verifikasi:** {row.get('verified_at') or '-'}"
          )
          st.write(f"**Catatan:** {row.get('review_note') or '-'}")
        st.divider()