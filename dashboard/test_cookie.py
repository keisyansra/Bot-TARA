
import streamlit as st
import time
from utils.auth import validate_login_token
from utils.auth import restore_login_from_cookie

from streamlit_cookies_controller import CookieController

from utils.auth import (
    get_cookie_controller,
    COOKIE_NAME,
    validate_login_token,
)

st.set_page_config(page_title="Test Cookie TARA")

controller = CookieController(key="tara_cookie_test")

st.title("Test Persistent Cookie")

if st.button("1. Simpan Cookie"):
    controller.set(
        "tara_test",
        "COOKIE_BERHASIL",
        max_age=7 * 24 * 60 * 60,
        path="/",
        same_site="lax",
    )
    st.success("Perintah menyimpan cookie sudah dijalankan.")

token = controller.get("tara_admin_session")

st.divider()
st.subheader("Test Validasi Token")

if token:
    result = validate_login_token(token)

    if result:
        st.success("Token valid.")
        st.write("Admin ID:", result["id"])
        st.write("Nama:", result["name"])
    else:
        st.error("Token tidak valid.")
else:
    st.warning("Cookie tara_admin_session tidak ditemukan.")

if st.button("2. Baca Cookie"):
    cookies = controller.getAll()

    time.sleep(1)

    cookies = controller.getAll()

    st.write("Semua cookie:")
    st.write(cookies)

    st.write("Cookie tara_test:")
    st.write(controller.get("tara_test"))

if st.button("3. Hapus Cookie"):
    controller.remove("tara_test", path="/")
    st.success("Perintah menghapus cookie sudah dijalankan.")

st.divider()
st.subheader("Test Restore Login")

restored = restore_login_from_cookie()

st.write("Hasil restore:", restored)
st.write("Status login:", st.session_state.get("tara_logged_in"))
st.write("Data admin:", st.session_state.get("tara_admin"))

st.divider()
st.subheader("Debug Cookie dari auth.py")

auth_controller = get_cookie_controller()

auth_cookies = auth_controller.getAll()
auth_token = auth_controller.get(COOKIE_NAME)

st.write("Semua cookie dari auth.py:", auth_cookies)
st.write("Cookie token ditemukan:", bool(auth_token))

if auth_token:
    st.write(
        "Hasil validasi token:",
        bool(validate_login_token(auth_token))
    )
