
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ContextTypes
from services.db_service import (
    get_desa_kabupaten_from_fastapi, 
    search_desa_from_fastapi,
    get_desa_summary_from_fastapi,
    get_desa_kecamatan_from_fastapi
)


# ==========================================
# FLOW 3: DATA DESA
# ==========================================

async def handle_flow3_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Menampilkan menu utama DATA DESA."""

    context.user_data["active_flow"] = "flow3"

    query = update.callback_query
    await query.answer()

    keyboard = [
        [
            InlineKeyboardButton(
                "🔎 Cari Berdasarkan Nama Desa",
                callback_data="flow3_by_name"
            )
        ],
        [
            InlineKeyboardButton(
                "🌐 Cari Berdasarkan Wilayah Administratif",
                callback_data="flow3_by_region"
            )
        ],
        [
            InlineKeyboardButton(
                "🔙 Kembali ke Menu Utama",
                callback_data="menu_back_main"
            )
        ]
    ]

    await query.message.edit_text(
        "🏘️ <b>FITUR 3: DATA DESA</b>\n\n"
        "Fitur ini digunakan untuk mencari informasi desa "
        "dan mengetahui status berlangganan layanan.\n\n"
        "Silakan pilih metode pencarian:",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )


# ==========================================
# PILIHAN METODE PENCARIAN
# ==========================================

async def handle_flow3_options(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Menangani pilihan metode pencarian DATA DESA."""

    query = update.callback_query
    await query.answer()

    if query.data == "flow3_by_name":

        context.user_data["flow3_search_mode"] = "name"

        keyboard = [
            [
                InlineKeyboardButton(
                    "🔙 Kembali ke DATA DESA",
                    callback_data="menu_flow3"
                )
            ],
            [
                InlineKeyboardButton(
                    "🏠 Menu Utama",
                    callback_data="menu_back_main"
                )
            ]
        ]

        await query.message.edit_text(
            "🔎 <b>CARI BERDASARKAN NAMA DESA</b>\n\n"
            "Silakan ketik nama desa atau kelurahan yang ingin dicari.\n\n"
            "Contoh:\n"
            "• Amadanom\n"
            "• Sitiarjo\n"
            "• Kromengan",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(keyboard)
        )

    elif query.data == "flow3_by_region":

        context.user_data["flow3_search_mode"] = "region"

        await handle_flow3_kabupaten(update, context)


async def handle_flow3_kabupaten(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Menampilkan daftar Kabupaten/Kota."""

    query = update.callback_query
    await query.answer()

    # Ambil data Kabupaten/Kota dari FastAPI
    kabupaten_list = get_desa_kabupaten_from_fastapi()

    if not kabupaten_list:
        await query.message.edit_text(
            "Data Kabupaten/Kota belum tersedia atau gagal diambil dari server."
        )
        return

    keyboard = []

    # Setiap tombol berisi nama Kabupaten/Kota
    for i in range(0, len(kabupaten_list), 2):
        row = []
        for item in kabupaten_list[i:i + 2]:
            nama_kabupaten = item["kabupaten_kota"]
            row.append(
                InlineKeyboardButton(
                    nama_kabupaten,
                    callback_data=f"flow3_kab_{nama_kabupaten}"
                )
            )
        keyboard.append(row)

    keyboard.append([
        InlineKeyboardButton(
            "Kembali",
            callback_data="menu_flow3"
        )
    ])

    await query.message.edit_text(
        "<b>PILIH KABUPATEN/KOTA</b>\n\n"
        "Silakan pilih wilayah yang ingin kamu cari:",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )


async def handle_flow3_pilih_kabupaten(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    """Menangani pilihan Kabupaten/Kota."""

    query = update.callback_query
    await query.answer()

    # Ambil nama Kabupaten/Kota dari callback_data
    nama_kabupaten = query.data.replace("flow3_kab_", "", 1)

    context.user_data["flow3_kabupaten"] = nama_kabupaten

    # Ambil ringkasan status berlangganan
    result = get_desa_summary_from_fastapi(nama_kabupaten)

    if not result:
        await query.message.edit_text(
            "Maaf, data wilayah gagal diambil. Silakan coba lagi."
        )
        return

    # Ambil jumlah berdasarkan status
    belum = result.get("belum_berlangganan", 0)
    sudah = result.get("sudah_berlangganan", 0)
    total = result.get("total_desa", 0)

    keyboard = [
        [
            InlineKeyboardButton(
                "BELUM BERLANGGANAN",
                callback_data="flow3_status_BELUM"
            )
        ],
        [
            InlineKeyboardButton(
                "SUDAH BERLANGGANAN",
                callback_data="flow3_status_SUDAH"
            )
        ],
        [
            InlineKeyboardButton(
                "⬅️ Kembali Pilih Kabupaten/Kota",
                callback_data="flow3_by_region"
            )
        ]
    ]

    await query.message.edit_text(
        f"<b>WILAYAH: {nama_kabupaten}</b>\n\n"
        f"Total data: {total}\n"
        f"Belum berlangganan: {belum}\n"
        f"Sudah berlangganan: {sudah}\n\n"
        "Silakan pilih status berlangganan:",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

async def handle_flow3_pilih_status(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    """Menangani pilihan status berlangganan."""

    query = update.callback_query
    await query.answer()

    pilihan_status = query.data.replace("flow3_status_", "", 1)

    if pilihan_status == "BELUM":
        status = "BELUM BERLANGGANAN"
    else:
        status = "SUDAH BERLANGGANAN"

    context.user_data["flow3_status"] = status

    nama_kabupaten = context.user_data.get("flow3_kabupaten")

    if not nama_kabupaten:
        await query.message.edit_text(
            "Kabupaten/Kota belum dipilih. Silakan ulangi pencarian."
        )
        return

    result = get_desa_kecamatan_from_fastapi(
        nama_kabupaten,
        status
    )

    if not result:
        await query.message.edit_text(
            "Maaf, daftar Kecamatan gagal diambil. Silakan coba lagi."
        )
        return

    daftar_kecamatan = [
        item.get("kecamatan")
        for item in result
        if isinstance(item, dict) and item.get("kecamatan")
    ]

    if not daftar_kecamatan:
        await query.message.edit_text(
            "Tidak ditemukan Kecamatan untuk wilayah tersebut."
        )
        return

    # Simpan daftar Kecamatan dan halaman aktif
    context.user_data["flow3_daftar_kecamatan"] = daftar_kecamatan
    context.user_data["flow3_halaman_kecamatan"] = 1

    await tampilkan_daftar_kecamatan(query, context, 1)


async def tampilkan_daftar_kecamatan(query, context, halaman):
    """Menampilkan daftar Kecamatan berdasarkan halaman."""

    daftar_kecamatan = context.user_data.get(
        "flow3_daftar_kecamatan", []
    )

    nama_kabupaten = context.user_data.get("flow3_kabupaten")
    status = context.user_data.get("flow3_status")

    jumlah_per_halaman = 10
    total_halaman = (
        len(daftar_kecamatan) + jumlah_per_halaman - 1
    ) // jumlah_per_halaman

    # Pastikan halaman tidak melebihi batas
    halaman = max(1, min(halaman, total_halaman))

    context.user_data["flow3_halaman_kecamatan"] = halaman

    # Mengambil Kecamatan sesuai halaman
    mulai = (halaman - 1) * jumlah_per_halaman
    akhir = mulai + jumlah_per_halaman

    kecamatan_halaman = daftar_kecamatan[mulai:akhir]

    # Tombol Semua Kecamatan
    keyboard = [
        [
            InlineKeyboardButton(
                "SEMUA KECAMATAN",
                callback_data="flow3_kec_semua"
            )
        ]
    ]

    # Tombol Kecamatan dalam 2 kolom
    for i in range(0, len(kecamatan_halaman), 2):
        baris = []

        for kecamatan in kecamatan_halaman[i:i + 2]:
            baris.append(
                InlineKeyboardButton(
                    kecamatan,
                    callback_data=f"flow3_kec_{kecamatan}"
                )
            )

        keyboard.append(baris)

    # Tombol navigasi halaman
    navigasi = []

    if halaman > 1:
        navigasi.append(
            InlineKeyboardButton(
                "⬅️ Sebelumnya",
                callback_data=f"flow3_kec_page_{halaman - 1}"
            )
        )

    if halaman < total_halaman:
        navigasi.append(
            InlineKeyboardButton(
                "Berikutnya ➡️",
                callback_data=f"flow3_kec_page_{halaman + 1}"
            )
        )

    if navigasi:
        keyboard.append(navigasi)

    keyboard.append([
        InlineKeyboardButton(
            "⬅️ Kembali Pilih Status",
            callback_data="flow3_by_region"
        )
    ])

    await query.message.edit_text(
        f"<b>WILAYAH: {nama_kabupaten}</b>\n"
        f"<b>STATUS: {status}</b>\n\n"
        f"Ditemukan {len(daftar_kecamatan)} Kecamatan.\n"
        f"Halaman {halaman} dari {total_halaman}.\n\n"
        "Silakan pilih Kecamatan:",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

async def handle_flow3_kembali_status(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    """Kembali ke halaman pilihan status berlangganan."""

    query = update.callback_query
    await query.answer()

    nama_kabupaten = context.user_data.get("flow3_kabupaten")

    if not nama_kabupaten:
        await query.message.edit_text(
            "Kabupaten/Kota belum dipilih. Silakan ulangi pencarian."
        )
        return

    result = get_desa_summary_from_fastapi(nama_kabupaten)

    if not result:
        await query.message.edit_text(
            "Maaf, data wilayah gagal diambil."
        )
        return

    belum = result.get("belum_berlangganan", 0)
    sudah = result.get("sudah_berlangganan", 0)
    total = result.get("total_desa", 0)

    keyboard = [
        [
            InlineKeyboardButton(
                "BELUM BERLANGGANAN",
                callback_data="flow3_status_BELUM"
            )
        ],
        [
            InlineKeyboardButton(
                "SUDAH BERLANGGANAN",
                callback_data="flow3_status_SUDAH"
            )
        ],
        [
            InlineKeyboardButton(
                "Kembali Pilih Kabupaten/Kota",
                callback_data="flow3_by_region"
            )
        ]
    ]

    await query.message.edit_text(
        f"<b>WILAYAH: {nama_kabupaten}</b>\n\n"
        f"Total data desa: {total}\n"
        f"Belum berlangganan: {belum}\n"
        f"Sudah berlangganan: {sudah}\n\n"
        "Silakan pilih status berlangganan:",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

async def handle_flow3_paginasi_kecamatan(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    """Menangani navigasi halaman daftar Kecamatan."""

    query = update.callback_query
    await query.answer()

    halaman = int(query.data.replace("flow3_kec_page_", "", 1))

    await tampilkan_daftar_kecamatan(query, context, halaman)



# ==========================================
# PENCARIAN DESA BERDASARKAN NAMA
# ==========================================


async def handle_flow3_name_search(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    """Menangani pencarian desa berdasarkan nama."""

    nama_desa = update.message.text.strip()

    if not nama_desa:
        await update.message.reply_text(
            "Silakan masukkan nama desa yang ingin dicari."
        )
        return

    # Keyboard tombol kembali
    keyboard = [
        [
            InlineKeyboardButton(
                "⬅️ Kembali ke Menu DATA DESA",
                callback_data="flow3_back_menu"
            )
        ]
    ]

    reply_markup = InlineKeyboardMarkup(keyboard)

    # Panggil API FastAPI
    result = search_desa_from_fastapi(nama_desa)

    if not result:
        await update.message.reply_text(
            "Maaf, terjadi kendala saat mengambil data desa. "
            "Silakan coba beberapa saat lagi.",
            reply_markup=reply_markup
        )
        return

    match_type = result.get("match_type")
    data = result.get("data", [])
    suggestions = result.get("suggestions", [])

    # Jika nama desa ditemukan
    if match_type == "exact" and data:

        pesan = (
            f"🔎 <b>HASIL PENCARIAN DESA</b>\n\n"
            f"Kata kunci: {nama_desa}\n"
            f"Jumlah hasil: {len(data)}\n\n"
        )

        for i, desa in enumerate(data, start=1):
            pesan += (
                f"<b>{i}. {desa['desa_kelurahan']}</b>\n"
                f"Kecamatan: {desa['kecamatan']}\n"
                f"Kabupaten/Kota: {desa['kabupaten_kota']}\n"
                f"Status: {desa['status_berlangganan']}\n\n"
            )

        await update.message.reply_text(
            pesan,
            parse_mode="HTML",
            reply_markup=reply_markup
        )
        return

    # Jika nama tidak ditemukan tetapi ada saran
    if match_type == "suggestion" and suggestions:

        keyboard_saran = []

        for item in suggestions:
            nama_saran = item["nama_desa"]

            keyboard_saran.append([
                InlineKeyboardButton(
                    nama_saran,
                    callback_data=f"flow3_suggest_{nama_saran}"
                )
            ])

        # Tambahkan tombol kembali
        keyboard_saran.append([
            InlineKeyboardButton(
                "⬅️ Kembali ke Menu DATA DESA",
                callback_data="flow3_back_menu"
            )
        ])

        await update.message.reply_text(
            f"Maaf, desa dengan nama <b>{nama_desa}</b> "
            "tidak ditemukan.\n\n"
            "Apakah yang kamu maksud salah satu desa berikut?",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(keyboard_saran)
        )
        return

    # Jika benar-benar tidak ditemukan
    await update.message.reply_text(
        f"Maaf, desa dengan nama <b>{nama_desa}</b> "
        "tidak ditemukan.\n\n"
        "Silakan periksa kembali penulisan nama desa.",
        parse_mode="HTML",
        reply_markup=reply_markup
    )


async def handle_flow3_back_menu(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    query = update.callback_query
    await query.answer()

    await handle_flow3_menu(update, context)
