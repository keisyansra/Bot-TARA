
import os
import hmac
import time
from datetime import timedelta

import streamlit as st
from dotenv import load_dotenv
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired
from streamlit_cookies_controller import CookieController


# ============================================================
# CONFIGURATION
# ============================================================

load_dotenv()

COOKIE_NAME = "tara_admin_session"
TOKEN_MAX_AGE = 7 * 24 * 60 * 60  # 7 hari

COOKIE_SECURE = (
    os.getenv("COOKIE_SECURE", "false").lower()
    == "true"
)

COOKIE_SAME_SITE = "lax"


# ============================================================
# COOKIE CONTROLLER
# ============================================================

def get_cookie_controller():
    """
    Membuat CookieController satu kali untuk setiap session Streamlit.
    """

    if "_tara_cookie_controller" not in st.session_state:
        st.session_state["_tara_cookie_controller"] = CookieController()

    return st.session_state["_tara_cookie_controller"]


# ============================================================
# TOKEN CONFIGURATION
# ============================================================

def get_serializer():
    """
    Membuat serializer untuk token login.
    """

    secret = os.getenv("AUTH_TOKEN_SECRET")

    if not secret:
        raise RuntimeError(
            "AUTH_TOKEN_SECRET belum dikonfigurasi di .env"
        )

    return URLSafeTimedSerializer(
        secret_key=secret,
        salt="tara-admin-auth",
    )


def create_login_token(admin_id):
    """
    Membuat token login berdasarkan ID admin.
    """

    serializer = get_serializer()

    return serializer.dumps({
        "admin_id": str(admin_id),
    })


def validate_login_token(token):
    """
    Memvalidasi token dan memastikan akun admin masih tersedia.
    """

    if not token:
        return None

    try:
        serializer = get_serializer()

        payload = serializer.loads(
            token,
            max_age=TOKEN_MAX_AGE,
        )

        admin_id = payload.get("admin_id")

        admins = st.secrets["admins"]

        if admin_id not in admins:
            return None

        account = admins[admin_id]

        return {
            "id": admin_id,
            "name": str(account.get("name", "")).strip(),
            "role": "admin",
        }

    except (
        BadSignature,
        SignatureExpired,
        KeyError,
        RuntimeError,
        TypeError,
        ValueError,
    ):
        return None


# ============================================================
# COOKIE MANAGEMENT
# ============================================================

def save_login_cookie(admin_id):
    """
    Menyimpan token login ke browser.
    """

    token = create_login_token(admin_id)

    controller = get_cookie_controller()

    controller.set(
        COOKIE_NAME,
        token,
        max_age=TOKEN_MAX_AGE,
        path="/",
        secure=COOKIE_SECURE,
        same_site=COOKIE_SAME_SITE,
    )

    # Beri waktu browser memproses penyimpanan cookie.
    time.sleep(1)


def restore_login_from_cookie():
    """
    Memulihkan session login dari cookie browser.
    """

    controller = get_cookie_controller()

    # Meminta browser mengirimkan seluruh cookie.
    controller.getAll()

    # Tunggu komponen browser selesai membaca cookie.
    if not st.session_state.get("_tara_cookie_initialized"):
        time.sleep(1)

        st.session_state["_tara_cookie_initialized"] = True

    token = controller.get(COOKIE_NAME)

    admin = validate_login_token(token)

    if admin:
        st.session_state["tara_logged_in"] = True
        st.session_state["tara_admin"] = admin

        return True

    return False

def remove_login_cookie():
    """
    Menghapus cookie login dari browser.
    """

    controller = get_cookie_controller()

    controller.remove(
        COOKIE_NAME,
        path="/",
    )


# ============================================================
# AUTH SESSION
# ============================================================

def init_auth_state():
    """
    Menyiapkan session login TARA.
    """

    st.session_state.setdefault(
        "tara_logged_in",
        False,
    )

    st.session_state.setdefault(
        "tara_admin",
        None,
    )


# ============================================================
# STATUS LOGIN
# ============================================================

def is_logged_in():
    init_auth_state()

    # Jika session masih aktif, tidak perlu membaca ulang cookie.
    if st.session_state.get("tara_logged_in"):
        return True

    # Jika session baru, coba pulihkan dari cookie.
    return restore_login_from_cookie()


# ============================================================
# CURRENT ADMIN
# ============================================================

def current_admin():
    init_auth_state()

    return (
        st.session_state.get("tara_admin")
        or {}
    )


# ============================================================
# AUTHENTICATE
# ============================================================

def authenticate(
    admin_name: str,
    access_code: str,
):
    """
    Login menggunakan nama admin dan kode akses.
    """

    admin_name = str(admin_name or "").strip().lower()
    access_code = str(access_code or "").strip()

    if not admin_name:
        return False, "Nama admin wajib diisi."

    if not access_code:
        return False, "Kode akses wajib diisi."

    try:
        admins = st.secrets["admins"]

    except Exception:
        return (
            False,
            "Konfigurasi akun administrator belum tersedia.",
        )

    for account_key in admins:

        account = admins[account_key]

        stored_name = str(
            account.get("name", "")
        ).strip()

        stored_name_normalized = stored_name.lower()

        stored_code = str(
            account.get("access_code", "")
        )

        name_match = (
            admin_name == stored_name_normalized
        )

        code_match = hmac.compare_digest(
            access_code,
            stored_code,
        )

        if name_match and code_match:

            try:
                # Buat persistent login cookie.
                save_login_cookie(account_key)

                # Simpan status login pada session Streamlit.
                st.session_state["tara_logged_in"] = True

                st.session_state["tara_admin"] = {
                    "id": account_key,
                    "name": stored_name,
                    "role": "admin",
                }

                return True, None

            except Exception:
                return (
                    False,
                    "Login berhasil divalidasi, tetapi sesi login gagal disimpan.",
                )

    return (
        False,
        "Nama admin atau kode akses tidak sesuai.",
    )


# ============================================================
# LOGOUT
# ============================================================

def logout():
    """
    Logout admin dan membersihkan state sensitif.
    """

    try:
        remove_login_cookie()
    except Exception:
        pass

    st.session_state.pop(
        "tara_logged_in",
        None,
    )

    st.session_state.pop(
        "tara_admin",
        None,
    )

    st.session_state.pop(
        "_pending_count_seen",
        None,
    )

    for key in list(st.session_state.keys()):

        if (
            key.startswith("cbase_")
            or key.startswith("odp_")
            or key.startswith("_tara_process_")
        ):

            st.session_state.pop(
                key,
                None,
            )


# ============================================================
# PAGE GUARD
# ============================================================

def require_login():
    """
    Memblokir dashboard jika user belum login.
    """

    if is_logged_in():
        return

    st.switch_page(
        "pages/0_Login.py"
    )

    st.stop()
