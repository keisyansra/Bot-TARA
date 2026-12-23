import streamlit as st
import os
import requests

from utils.api_client import api_get, api_post, show_error
from utils.auth import current_admin
from utils.ui import (
    inject_css,
    render_sidebar,
    render_topbar,
    render_header,
)


# =========================================================
# 1. KONFIGURASI HALAMAN
# =========================================================

st.set_page_config(
    page_title="Verifikasi PS NOTARIS | TARA",
    layout="wide",
)

inject_css()
render_sidebar("Verifikasi PS NOTARIS")
render_topbar(["Verifikasi PS NOTARIS"])

render_header(
    "Verifikasi PS NOTARIS",
    "Kelola verifikasi data pelanggan Notaris dan lihat riwayat verifikasi.",
)


# =========================================================
# 2. HELPER API RESPONSE
# =========================================================

def extract_rows(result):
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
    return (
        not result
        or bool(result.get("error"))
        or result.get("ok") is False
    )


# =========================================================
# 3. HELPER PENCARIAN KANDIDAT OTOMATIS
# =========================================================

STOPWORDS = {
    "KANTOR", "NOTARIS", "PPAT", "NOTARY", "PUBLIC",
    "DAN", "JAWA", "TIMUR", "JATIM", "KAB", "KABUPATEN", "KOTA",
}


def get_search_keywords(customer_name, telda):
    words = (customer_name or "").upper().replace(",", " ").split()
    keywords = []

    for word in words:
        word = word.strip(".,/-()")
        if len(word) < 4 or word in STOPWORDS:
            continue
        if word not in keywords:
            keywords.append(word)

    if not keywords and telda and str(telda).strip() not in ("", "-"):
        keywords.append(str(telda).strip().upper())

    return keywords[:4]


def get_auto_candidates(customer_name, telda):
    keywords = get_search_keywords(customer_name, telda)
    candidates = {}
    errors = []

    for keyword in keywords:
        result = api_get(
            "/api/admin/ps-notaris/notaris-search",
            params={"q": keyword},
        )

        if api_has_error(result):
            errors.append(str(result.get("error") or "Gagal menghubungi API"))
            continue

        for row in extract_rows(result):
            nid = row.get("notaris_id")
            if nid is not None:
                candidates[nid] = row

    def calculate_relevance(row):
        nama = str(row.get("nama_bisnis") or "").upper()
        alamat = str(row.get("alamat_lengkap") or "").upper()
        row_telda = str(row.get("new_telda") or "").upper()

        score = 0
        if telda and str(telda).upper() == row_telda:
            score += 4

        for keyword in keywords:
            if keyword in nama:
                score += 5
            if keyword in alamat:
                score += 2

        return score

    sorted_candidates = sorted(
        candidates.values(),
        key=calculate_relevance,
        reverse=True,
    )

    return sorted_candidates[:20], keywords, errors


# =========================================================
# 4. HELPER IDENTITAS ADMIN
# =========================================================

admin = current_admin() or {}
admin_name = admin.get("name") or admin.get("id") or "Administrator"


# =========================================================
# 5. DIALOG PEMBATALAN VERIFIKASI
# =========================================================

@st.dialog("Batalkan Verifikasi PS NOTARIS")
def show_cancel_dialog(row):
    st.warning(
        "Pembatalan akan mengembalikan data ke antrean Perlu Verifikasi dan "
        "memperbarui status langganan di Bot TARA."
    )

    st.write(f"**ID PS NOTARIS:** {row.get('ps_notaris_id', '-')}")
    st.write(f"**Nama Pelanggan:** {row.get('customer_name') or '-'}")

    reason = st.text_area(
        "Alasan pembatalan",
        placeholder="Tuliskan alasan mengapa verifikasi ini dibatalkan.",
        key=f"cancel_notaris_reason_{row.get('ps_notaris_id')}",
    )

    col1, col2 = st.columns(2)

    with col1:
        if st.button(
            "Kembali",
            use_container_width=True,
            key=f"cancel_notaris_back_{row.get('ps_notaris_id')}",
        ):
            st.rerun()

    with col2:
        if st.button(
            "Ya, Batalkan",
            type="primary",
            use_container_width=True,
            key=f"cancel_notaris_confirm_{row.get('ps_notaris_id')}",
            disabled=not reason.strip(),
        ):
            payload = {
                "cancelled_by": str(admin_name),
                "reason": reason.strip(),
            }

            result = api_post(
                f"/api/admin/ps-notaris/{row.get('ps_notaris_id')}/cancel",
                json=payload,
            )

            if api_has_error(result):
                show_error(result)
            else:
                st.session_state.pop("ps_notaris_candidate_cache", None)
                st.success("Verifikasi berhasil dibatalkan dan data Gold telah disinkronkan.")
                st.rerun()

# =========================================================
# 5B. DIALOG HASIL SINKRONISASI / IMPORT & AKSI DATA
# =========================================================

API_BASE_URL = os.getenv("API_BASE_URL", "http://api:8000").rstrip("/")


@st.dialog("Hasil Proses Data — PS NOTARIS")
def show_notaris_ingest_result_dialog(res: dict):
  st.success(res.get("message") or "Proses data PS Notaris berhasil.")
  detail = res.get("detail") or {}
  ps_info = detail.get("ps_notaris") or {}
  mst_info = detail.get("master_notaris") or {}

  c1, c2 = st.columns(2)
  with c1:
    with st.container(border=True):
      st.caption("Data Baru (Inserted)")
      st.markdown(f"### {ps_info.get('inserted', 0)}")
  with c2:
    with st.container(border=True):
      st.caption("Data Diperbarui (Updated)")
      st.markdown(f"### {ps_info.get('updated', 0)}")

  if mst_info:
    st.caption(
        f"Master Notaris — Baru: {mst_info.get('inserted', 0)}, "
        f"Diperbarui: {mst_info.get('updated', 0)}"
    )

  st.info(
      "Sinkronisasi data PS Notaris selesai (Bronze → Silver → Gold)."
  )
  if st.button("Tutup", type="primary", use_container_width=True):
    st.session_state.pop("notaris_ingest_result", None)
    st.rerun()


@st.dialog("Sinkronisasi Google Sheet — PS NOTARIS")
def show_notaris_sync_dialog():
  st.write(
      "Sistem akan menarik data terbaru dari Google Sheets **DATA PS NOTARIS** "
      "yang terdaftar di konfigurasi server dan memperbarui lapisan Bronze,"
      " Silver, serta Gold."
  )
  if st.button(
      "Jalankan Sinkronisasi Sekarang",
      type="primary",
      use_container_width=True,
  ):
    with st.spinner("Menyinkronkan data PS Notaris dari Google Sheets..."):
      payload = {"triggered_by": str(admin_name)}
      res = api_post("/api/admin/ps-notaris/sync-sheet", json=payload)
      if api_has_error(res):
        show_error(res)
      else:
        st.session_state.pop("ps_notaris_candidate_cache", None)
        st.session_state["notaris_ingest_result"] = res.get("data") or {}
        st.rerun()


@st.dialog("Import File Data — PS NOTARIS")
def show_notaris_import_dialog():
  st.write(
      "Unggah file Excel (`.xlsx`/`.xls`) atau `.csv` yang berisi sheet "
      "**DATA PS NOTARIS** (dan **NOTARIS** jika memperbarui master)."
  )
  uploaded = st.file_uploader(
      "Pilih file data PS Notaris",
      type=["xlsx", "xls", "csv"],
      key="notaris_import_uploader",
  )
  if st.button(
      "Proses Import Sekarang",
      type="primary",
      use_container_width=True,
      disabled=uploaded is None,
  ):
    with st.spinner("Mengimpor dan mencocokkan data PS Notaris..."):
      try:
        resp = requests.post(
            f"{API_BASE_URL}/api/admin/ps-notaris/import",
            files={
                "file": (
                    uploaded.name,
                    uploaded.getvalue(),
                    uploaded.type or "application/octet-stream",
                )
            },
            data={"uploaded_by": str(admin_name)},
            timeout=120,
        )
        if resp.status_code >= 400:
          err_detail = resp.json().get("detail", resp.text)
          st.error(f"Gagal import: {err_detail}")
        else:
          st.session_state.pop("ps_notaris_candidate_cache", None)
          st.session_state["notaris_ingest_result"] = resp.json()
          st.rerun()
      except Exception as exc:
        st.error(f"Terjadi kesalahan saat mengunggah file: {exc}")


if "notaris_ingest_result" in st.session_state:
  show_notaris_ingest_result_dialog(st.session_state["notaris_ingest_result"])

_, col_sync, col_imp = st.columns([4, 1.3, 1.3])
with col_sync:
  if st.button("🔄 Sync Google Sheet", use_container_width=True):
    show_notaris_sync_dialog()
with col_imp:
  if st.button("📤 Import Data", type="primary", use_container_width=True):
    show_notaris_import_dialog()


# =========================================================
# 6. NAVIGASI HALAMAN
# =========================================================

if "ps_notaris_page" not in st.session_state:
    st.session_state["ps_notaris_page"] = "pending"

col1, col2 = st.columns(2)

with col1:
    if st.button(
        "PERLU VERIFIKASI",
        use_container_width=True,
        type="primary" if st.session_state["ps_notaris_page"] == "pending" else "secondary",
    ):
        st.session_state["ps_notaris_page"] = "pending"
        st.rerun()

with col2:
    if st.button(
        "RIWAYAT VERIFIKASI",
        use_container_width=True,
        type="primary" if st.session_state["ps_notaris_page"] == "history" else "secondary",
    ):
        st.session_state["ps_notaris_page"] = "history"
        st.rerun()


# =========================================================
# 7. TAB PERLU VERIFIKASI
# =========================================================

if st.session_state["ps_notaris_page"] == "pending":
    result = api_get("/api/admin/ps-notaris/reviews")

    if api_has_error(result):
        show_error(result)
    else:
        reviews = extract_rows(result)

        perlu_review = sum(
            1 for row in reviews
            if row.get("match_status") == "PERLU_REVIEW"
        )
        ambigu = sum(
            1 for row in reviews
            if row.get("match_status") == "AMBIGU"
        )

        col1, col2, col3 = st.columns(3)
        col1.metric("Menunggu Verifikasi", len(reviews))
        col2.metric("Perlu Review", perlu_review)
        col3.metric("Matching Ambigu", ambigu)

        st.divider()

        if not reviews:
            st.success("Tidak ada data PS NOTARIS yang menunggu verifikasi.")
        else:
            st.subheader("1. Pilih Data PS NOTARIS")

            review_options = {
                row["ps_notaris_id"]: row
                for row in reviews
                if row.get("ps_notaris_id") is not None
            }

            selected_id = st.selectbox(
                "Pilih pelanggan yang akan diverifikasi",
                options=list(review_options.keys()),
                format_func=lambda ps_id: (
                    f"ID {ps_id} — [{review_options[ps_id].get('new_telda') or '-'}] "
                    f"{review_options[ps_id].get('customer_name') or 'Tanpa Nama'}"
                ),
                key="selected_ps_notaris",
            )

            selected = review_options[selected_id]
            customer_name = selected.get("customer_name") or "-"
            customer_address = selected.get("customer_address") or "-"
            telda = selected.get("new_telda") or "-"

            st.subheader("2. Informasi Pelanggan PS Notaris")

            with st.container(border=True):
                st.markdown(f"### {customer_name}")

                c1, c2, c3 = st.columns(3)
                with c1:
                    st.caption("ID PS NOTARIS / Telda")
                    st.write(f"ID {selected_id} — **{telda}**")

                with c2:
                    st.caption("Alamat Pemasangan")
                    st.write(customer_address)

                with c3:
                    st.caption("Paket / Order Date")
                    st.write(
                        f"{selected.get('package_name') or '-'} "
                        f"({selected.get('order_date') or '-'})"
                    )

                st.caption(
                    f"Status matching: {selected.get('match_status') or '-'}"
                )

            st.subheader("3. Kandidat Kantor Notaris yang Mungkin Sesuai")

            silver_candidates = selected.get("candidate_notaris") or []

            if silver_candidates:
                st.info(
                    f"Kandidat langsung dari hasil matching Silver ({len(silver_candidates)} kantor notaris):"
                )
                for sc in silver_candidates:
                    st.write(
                        f"- **{sc.get('nama_bisnis', '-')}** (ID: {sc.get('notaris_id')}) — "
                        f"Telda {sc.get('new_telda', '-')} — {sc.get('alamat_lengkap', '-')}"
                    )

            cache = st.session_state.setdefault(
                "ps_notaris_candidate_cache", {}
            )

            if selected_id not in cache:
                with st.spinner("Mencari kandidat kantor notaris..."):
                    auto_cands, keywords, errors = get_auto_candidates(
                        customer_name, telda
                    )
                    merged = {}
                    for sc in silver_candidates:
                        if sc.get("notaris_id") is not None:
                            merged[sc["notaris_id"]] = sc
                    for ac in auto_cands:
                        if ac.get("notaris_id") is not None and ac["notaris_id"] not in merged:
                            merged[ac["notaris_id"]] = ac

                    cache[selected_id] = {
                        "candidates": list(merged.values()),
                        "keywords": keywords,
                        "errors": errors,
                    }

            candidate_data = cache[selected_id]
            candidates = candidate_data["candidates"]
            keywords = candidate_data["keywords"]
            errors = candidate_data["errors"]

            # Pencarian manual tambahan jika kandidat otomatis belum memuat notaris yang dimaksud
            manual_q = st.text_input(
                "Cari kantor notaris lain secara manual (opsional, min. 2 huruf)",
                placeholder="Ketik nama notaris, jalan, atau kota...",
                key=f"manual_notaris_search_{selected_id}",
            )

            if manual_q and len(manual_q.strip()) >= 2:
                manual_res = api_get(
                    "/api/admin/ps-notaris/notaris-search",
                    params={"q": manual_q.strip()},
                )
                manual_rows = extract_rows(manual_res)
                if manual_rows:
                    merged_manual = {c["notaris_id"]: c for c in candidates if c.get("notaris_id") is not None}
                    for mr in manual_rows:
                        if mr.get("notaris_id") is not None:
                            merged_manual[mr["notaris_id"]] = mr
                    candidates = list(merged_manual.values())

            if keywords:
                st.caption("Kata pencarian otomatis: " + ", ".join(keywords))

            if errors and not candidates:
                st.error("Pencarian kandidat gagal. Periksa koneksi API, lalu muat ulang halaman.")
            elif not candidates:
                st.warning("Belum ditemukan kandidat notaris. Gunakan kolom pencarian manual di atas.")
            else:
                st.write(f"Ditemukan {len(candidates)} kandidat kantor notaris.")

                candidate_options = {
                    row["notaris_id"]: row
                    for row in candidates
                    if row.get("notaris_id") is not None
                }

                def candidate_label(nid):
                    row = candidate_options[nid]
                    nama = row.get("nama_bisnis") or "-"
                    ntelda = row.get("new_telda") or "-"
                    alamat = row.get("alamat_lengkap") or "-"
                    return f"[ID {nid} | {ntelda}] {nama} — {alamat}"

                selected_notaris_id = st.selectbox(
                    "Pilih kantor notaris yang paling sesuai",
                    options=list(candidate_options.keys()),
                    format_func=candidate_label,
                    index=None,
                    placeholder="Pilih kandidat kantor notaris...",
                    key=f"candidate_notaris_{selected_id}",
                )

                if selected_notaris_id is not None:
                    notaris = candidate_options[selected_notaris_id]

                    with st.container(border=True):
                        st.markdown("### Kantor Notaris yang Dipilih")
                        st.write(f"**Nama Bisnis:** {notaris.get('nama_bisnis') or '-'}")
                        st.write(f"**Telda:** {notaris.get('new_telda') or '-'}")
                        st.write(f"**Alamat Lengkap:** {notaris.get('alamat_lengkap') or '-'}")
                        st.write(f"**ODP Terdekat:** {notaris.get('odp_name') or '-'}")
                        st.caption(f"ID Notaris Bronze: {selected_notaris_id}")

                    st.divider()
                    st.subheader("4. Konfirmasi Verifikasi")

                    review_note = st.text_area(
                        "Catatan Verifikasi (Opsional)",
                        placeholder="Contoh: Dipilih berdasarkan kesesuaian alamat kantor dan wilayah Telda.",
                        key=f"review_notaris_note_{selected_id}",
                    )

                    confirmation = st.checkbox(
                        "Saya telah memeriksa informasi pelanggan dan memilih kantor notaris yang sesuai.",
                        key=f"confirm_notaris_{selected_id}",
                    )

                    if st.button(
                        "Simpan Verifikasi",
                        type="primary",
                        use_container_width=True,
                        disabled=not confirmation,
                    ):
                        payload = {
                            "verified_notaris_id": int(selected_notaris_id),
                            "verified_by": str(admin_name),
                            "review_note": review_note.strip() or None,
                        }

                        save_result = api_post(
                            f"/api/admin/ps-notaris/{selected_id}/verify",
                            json=payload,
                        )

                        if api_has_error(save_result):
                            show_error(save_result)
                        else:
                            st.success(
                                "Verifikasi PS NOTARIS berhasil disimpan dan langsung aktif di Bot TARA!"
                            )
                            st.session_state.pop("ps_notaris_candidate_cache", None)
                            st.rerun()


# =========================================================
# 8. TAB RIWAYAT VERIFIKASI
# =========================================================

elif st.session_state["ps_notaris_page"] == "history":
    st.subheader("Riwayat Verifikasi")

    history_result = api_get("/api/admin/ps-notaris/verified")

    if api_has_error(history_result):
        show_error(history_result)
    else:
        history = extract_rows(history_result)

        if not history:
            st.info("Belum ada data PS NOTARIS yang diverifikasi.")
        else:
            st.caption(
                f"Total {len(history)} data telah diverifikasi. "
                "Gunakan tombol Batalkan jika verifikasi perlu dikoreksi."
            )

            header = st.columns([0.7, 1.7, 2.0, 1.2, 1.4, 1.0])
            header[0].markdown("**ID**")
            header[1].markdown("**Nama Pelanggan**")
            header[2].markdown("**Notaris Terverifikasi**")
            header[3].markdown("**Telda**")
            header[4].markdown("**Diverifikasi Oleh**")
            header[5].markdown("**Aksi**")

            st.divider()

            for row in history:
                ps_notaris_id = row.get("ps_notaris_id")
                notaris_name = row.get("nama_bisnis") or "-"

                columns = st.columns([0.7, 1.7, 2.0, 1.2, 1.4, 1.0])

                columns[0].write(ps_notaris_id if ps_notaris_id is not None else "-")
                columns[1].write(row.get("customer_name") or "-")
                columns[2].write(notaris_name)
                columns[3].write(row.get("notaris_telda") or row.get("new_telda") or "-")
                columns[4].write(row.get("verified_by") or "-")

                if columns[5].button(
                    "Batalkan",
                    key=f"cancel_notaris_verification_{ps_notaris_id}",
                    use_container_width=True,
                ):
                    show_cancel_dialog(row)

                with st.expander(
                    f"Detail ID {ps_notaris_id}",
                    expanded=False,
                ):
                    st.write(f"**Alamat Pelanggan:** {row.get('customer_address') or '-'}")
                    st.write(f"**Alamat Kantor Notaris:** {row.get('notaris_address') or '-'}")
                    st.write(f"**Tanggal Verifikasi:** {row.get('verified_at') or '-'}")
                    st.write(f"**Catatan:** {row.get('review_note') or '-'}")
                st.divider()