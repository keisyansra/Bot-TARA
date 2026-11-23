import streamlit as st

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
    return (
        not result
        or bool(result.get("error"))
        or result.get("ok") is False
    )


# =========================================================
# 3. HELPER PENCARIAN KANDIDAT OTOMATIS
# =========================================================

STOPWORDS = {
    "PEMDES", "DESA", "KELURAHAN", "PEMERINTAH",
    "BALAI", "KANTOR", "JAWA", "TIMUR", "JATIM",
    "KAB", "KABUPATEN", "KOTA",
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

    col1, col2 = st.columns(2)

    with col1:
        if st.button(
            "Kembali",
            use_container_width=True,
            key=f"cancel_back_{row.get('ps_desa_id')}",
        ):
            st.rerun()

    with col2:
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

col1, col2 = st.columns(2)

with col1:
    if st.button(
        "PERLU VERIFIKASI",
        use_container_width=True,
        type="primary" if st.session_state["ps_desa_page"] == "pending" else "secondary"
    ):
        st.session_state["ps_desa_page"] = "pending"
        st.rerun()

with col2:
    if st.button(
        "RIWAYAT VERIFIKASI",
        use_container_width=True,
        type="primary" if st.session_state["ps_desa_page"] == "history" else "secondary"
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

                col1, col2 = st.columns(2)
                with col1:
                    st.caption("ID PS DESA")
                    st.write(selected_id)

                with col2:
                    st.caption("Alamat Pelanggan")
                    st.write(customer_address)

                st.caption(
                    f"Status matching: {selected.get('match_status') or '-'}"
                )

            st.subheader("3. Kandidat Desa yang Mungkin Sesuai")
            st.caption(
                "Kandidat dicari otomatis berdasarkan kata penting dari nama "
                "pelanggan. Urutan kandidat hanya menunjukkan relevansi teks, "
                "bukan kepastian bahwa wilayah tersebut benar."
            )

            cache = st.session_state.setdefault(
                "ps_desa_candidate_cache", {}
            )

            if selected_id not in cache:
                with st.spinner("Mencari kandidat desa..."):
                    candidates, keywords, errors = get_auto_candidates(
                        customer_name
                    )
                    cache[selected_id] = {
                        "candidates": candidates,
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
                    row["id"]: row
                    for row in candidates
                    if row.get("id") is not None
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
                            f"**Desa/Kelurahan:** "
                            f"{desa.get('desa_kelurahan') or '-'}"
                        )
                        st.write(
                            f"**Kecamatan:** {desa.get('kecamatan') or '-'}"
                        )
                        st.write(
                            f"**Kabupaten/Kota:** "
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
                            st.success(
                                "Verifikasi PS DESA berhasil disimpan."
                            )
                            st.info(
                                "Data telah diperbarui di Silver. "
                                "Jalankan ETL Gold untuk memperbarui "
                                "gold.ps_desa_final."
                            )
                            st.session_state.pop(
                                "ps_desa_candidate_cache", None
                            )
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

            # Header tabel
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

                # Detail tambahan tidak memenuhi tabel utama.
                with st.expander(
                    f"Detail ID {ps_desa_id}",
                    expanded=False,
                ):
                    st.write(
                        f"**Alamat Pelanggan:** "
                        f"{row.get('customer_address') or '-'}"
                    )
                    st.write(
                        f"**Kabupaten/Kota:** "
                        f"{row.get('kabupaten_kota') or '-'}"
                    )
                    st.write(
                        f"**Tanggal Verifikasi:** "
                        f"{row.get('verified_at') or '-'}"
                    )
                    st.write(
                        f"**Catatan:** {row.get('review_note') or '-'}"
                    )
                st.divider()
