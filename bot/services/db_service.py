import requests

# FASTAPI_BASE_URL = "http://192.168.1.13:8000"  #(WIFI INDEX)
# FASTAPI_BASE_URL = "http://192.168.15.146:8000"  #(WIFI BGES)
from config import FASTAPI_BASE_URL

def get_nearby_prospects_from_fastapi(lat: float, lon: float, limit: int = 20):
    """Menembak GET /api/prospects/nearby"""
    try:
        url = f"{FASTAPI_BASE_URL}/api/prospects/nearby"
        params = {"lat": lat, "lon": lon, "limit": limit}
        response = requests.get(url, params=params, timeout=10)
        
        if response.status_code == 200:
            res_json = response.json()
            if isinstance(res_json, dict):
                return res_json.get("data", [])
            elif isinstance(res_json, list):
                return res_json
        else:
            print(f"❌ HTTP Error {response.status_code}: {response.text}")
    except Exception as e:
        print(f"❌ Error HTTP (Nearby): {e}")
    return []

def get_nearby_odps_from_fastapi(
    lat: float,
    lon: float,
    limit: int = 5,
    radius: float | None = None
):
    """Menembak GET /api/odp/nearby"""
    try:
        url = f"{FASTAPI_BASE_URL}/api/odp/nearby"

        params = {
            "lat": lat,
            "lon": lon,
            "limit": limit
        }

        # radius bersifat opsional
        if radius is not None:
            params["radius"] = radius

        response = requests.get(
            url,
            params=params,
            timeout=10
        )

        if response.status_code == 200:
            res_json = response.json()

            if isinstance(res_json, dict):
                return res_json.get("data", [])

            elif isinstance(res_json, list):
                return res_json

        else:
            print(
                f"❌ HTTP Error {response.status_code}: "
                f"{response.text}"
            )

    except Exception as e:
        print(f"❌ Error HTTP ke API ODP: {e}")

    return []

def search_prospects_from_fastapi(
        query: str | None = None,
        category: str | None = None,
        wilayah: str | None = None,
        limit: int = 20, 
):
    """Menembak GET /api/prospects/search"""
    try:
        url = f"{FASTAPI_BASE_URL}/api/prospects/search"
        params = {"limit": limit}
        if query:
            params["query"] = query
        if category:
            params["category"] = category
        if wilayah:
            params["wilayah"] = wilayah

        response = requests.get(url, params=params, timeout=10)
        
        if response.status_code == 200:
            res_json = response.json()
            if isinstance(res_json, dict):
                return res_json.get("data", [])
            elif isinstance(res_json, list):
                return res_json
        else:
            print(f"❌ HTTP Error {response.status_code}: {response.text}")
    except Exception as e:
        print(f"❌ Error HTTP ke API (Search): {e}")
    return []

def get_desa_kabupaten_from_fastapi():
    """Mengambil daftar Kabupaten/Kota dari GET /api/desa/kabupaten"""
    try:
        url = f"{FASTAPI_BASE_URL}/api/desa/kabupaten"
        response = requests.get(url, timeout=10)

        if response.status_code == 200:
            res_json = response.json()

            if isinstance(res_json, dict):
                return res_json.get("data", [])

            elif isinstance(res_json, list):
                return res_json

        else:
            print(f"HTTP Error {response.status_code}: {response.text}")

    except Exception as e:
        print(f"Error HTTP ke API Desa (Kabupaten): {e}")

    return []


def get_desa_summary_from_fastapi(kabupaten_kota: str):
    """Mengambil ringkasan status desa berdasarkan Kabupaten/Kota."""
    try:
        url = f"{FASTAPI_BASE_URL}/api/desa/summary"
        params = {"kabupaten_kota": kabupaten_kota}

        response = requests.get(url, params=params, timeout=10)

        if response.status_code == 200:
            res_json = response.json()

            if isinstance(res_json, dict):
                return res_json.get("data", res_json)

        else:
            print(f"HTTP Error {response.status_code}: {response.text}")

    except Exception as e:
        print(f"Error HTTP ke API Desa (Summary): {e}")

    return {}


def get_desa_kecamatan_from_fastapi(
    kabupaten_kota: str,
    status_berlangganan: str
):
    """Mengambil daftar Kecamatan berdasarkan Kabupaten/Kota dan status."""
    try:
        url = f"{FASTAPI_BASE_URL}/api/desa/kecamatan"

        params = {
            "kabupaten_kota": kabupaten_kota,
            "status_berlangganan": status_berlangganan
        }

        response = requests.get(
            url,
            params=params,
            timeout=10
        )

        if response.status_code == 200:
            res_json = response.json()

            if isinstance(res_json, dict):
                return res_json.get("data", [])

            elif isinstance(res_json, list):
                return res_json

        else:
            print(
                f"HTTP Error {response.status_code}: "
                f"{response.text}"
            )

    except Exception as e:
        print(f"Error HTTP ke API Desa (Kecamatan): {e}")

    return []


def get_desa_list_from_fastapi(
    kabupaten_kota: str,
    status_berlangganan: str,
    kecamatan: str | None = None,
    page: int = 1,
    limit: int = 5
):
    """Mengambil daftar desa berdasarkan wilayah dan status berlangganan."""
    try:
        url = f"{FASTAPI_BASE_URL}/api/desa/list"

        params = {
            "kabupaten_kota": kabupaten_kota,
            "status": status_berlangganan,
            "page": page,
            "limit": limit
        }

        if kecamatan:
            params["kecamatan"] = kecamatan

        response = requests.get(url, params=params, timeout=10)

        if response.status_code == 200:
            return response.json()

        else:
            print(
                f"HTTP Error {response.status_code}: "
                f"{response.text}"
            )

    except Exception as e:
        print(f"Error HTTP ke API Desa (List): {e}")

    return {}


def search_desa_from_fastapi(nama: str):
    """Mencari nama desa melalui GET /api/desa/search."""
    try:
        url = f"{FASTAPI_BASE_URL}/api/desa/search"
        params = {"nama": nama}

        response = requests.get(
            url,
            params=params,
            timeout=10
        )

        if response.status_code == 200:
            return response.json()

        print(
            f"HTTP Error {response.status_code}: "
            f"{response.text}"
        )

    except Exception as e:
        print(f"Error HTTP ke API Desa (Search): {e}")

    return {}

async def search_desa_by_location(keyword: str) -> dict:
    resp = requests.get(
        f"{FASTAPI_BASE_URL}/api/desa/location-search",
        params={"nama": keyword},
        timeout=15
    )
    resp.raise_for_status()
    return resp.json()


async def search_ps_desa_by_customer(keyword: str) -> dict:
    resp = requests.get(
        f"{FASTAPI_BASE_URL}/api/desa/customer-search",
        params={"keyword": keyword},
        timeout=15
    )
    resp.raise_for_status()
    return resp.json()

async def search_notaris(keyword: str, wilayah: str | None = None) -> dict:
    params = {"q": keyword}
    if wilayah:
        params["wilayah"] = wilayah
    resp = requests.get(
        f"{FASTAPI_BASE_URL}/api/notaris/search",
        params=params,
        timeout=15
    )
    resp.raise_for_status()
    return resp.json()


async def search_ps_notaris_by_customer(keyword: str) -> dict:
    resp = requests.get(
        f"{FASTAPI_BASE_URL}/api/notaris/customer-search",
        params={"keyword": keyword},
        timeout=15
    )
    resp.raise_for_status()
    return resp.json()

# async def search_desa_by_location(keyword: str) -> dict:
#     resp = requests.get(
#         f"{FASTAPI_BASE_URL}/api/desa/search-location",
#         params={"q": keyword},
#         timeout=15
#     )
#     resp.raise_for_status()
#     return resp.json()

# async def search_ps_desa_by_customer(keyword: str) -> dict:
#     resp = requests.get(
#         f"{FASTAPI_BASE_URL}/api/desa/search-customer",
#         params={"q": keyword},
#         timeout=15
#     )
#     resp.raise_for_status()
#     return resp.json()