import html
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ContextTypes
from services.db_service import get_nearby_prospects_from_fastapi, search_prospects_from_fastapi
from services.visited_service import mark_as_visited, get_visited_prospect_ids, reset_user_visited


MAX_GPS_RADIUS_METERS = 5000 
PAGE_SIZE = 5

VALID_CITIES = [
    "BATU", "KEDIRI", "BLITAR", "TULUNGAGUNG", "NGANJUK", 
    "BOJONEGORO", "TUBAN", "MADIUN", "NGAWI", "PONOROGO", 
    "MAGETAN", "PACITAN", "MALANG", "KEPANJEN"
]

def _classify_odp_tier(nearest_odp: dict | None) -> dict:
  """Memetakan jarak ODP & port menjadi 3 kategori demand prospek."""
  odp = nearest_odp or {}
  raw_dist = odp.get('distance_m') or odp.get('distance')
  dist_val = float(raw_dist) if raw_dist is not None else None
  port = int(odp.get('available_port') or 0)
  has_odp = bool(odp.get('name')) and dist_val is not None

  if has_odp and dist_val <= 250:
    if port > 0:
      return {
          'short_badge': '🟢 Prospek Utama (≤250m)',
          'full_badge': '🟢 <b>[PROSPEK UTAMA — SIAP PASANG]</b>',
          'saran': (
              'Masuk batas dropcore (≤250m) & port tersedia. Prioritas utama'
              ' untuk ditawarkan.'
          ),
          'has_odp': True,
          'dist': round(dist_val, 2),
          'port': port,
      }
    return {
        'short_badge': '🟡 Prospek Utama (Port Penuh)',
        'full_badge': '🟡 <b>[PROSPEK UTAMA — PORT PENUH]</b>',
        'saran': (
            'Jarak ideal (≤250m), namun port ODP penuh. Cek ODP cadangan atau'
            ' ajukan tambah port.'
        ),
        'has_odp': True,
        'dist': round(dist_val, 2),
        'port': port,
    }

  if has_odp and 250 < dist_val <= 500:
    return {
        'short_badge': '🟠 Prospek Potensial (250–500m)',
        'full_badge': '🟠 <b>[PROSPEK POTENSIAL — PERLU SURVEY]</b>',
        'saran': (
            'Jarak 250–500m (di luar batas dropcore reguler). Disarankan survey'
            ' jalur tiang & tarikan tambahan.'
        ),
        'has_odp': True,
        'dist': round(dist_val, 2),
        'port': port,
    }

  if has_odp and dist_val > 500:
    return {
        'short_badge': '🔴 Perlu Bangun Jaringan (>500m)',
        'full_badge': '🔴 <b>[PERLU PEMBANGUNAN JARINGAN]</b>',
        'saran': (
            'Jarak >500m dari ODP eksisting. Disarankan pengajuan pembangunan'
            ' ODP baru / expansion area.'
        ),
        'has_odp': True,
        'dist': round(dist_val, 2),
        'port': port,
    }

  return {
      'short_badge': '🔴 Perlu Bangun Jaringan (Belum Terjangkau)',
      'full_badge': '🔴 <b>[PERLU PEMBANGUNAN JARINGAN]</b>',
      'saran': (
          'Area belum ter-cover ODP dalam radius pencarian. Disarankan'
          ' pengajuan pembangunan jaringan baru.'
      ),
      'has_odp': False,
      'dist': '-',
      'port': 0,
  }

# buat hapus messages
async def clear_previous_messages(context: ContextTypes.DEFAULT_TYPE, chat_id: int):
    """Menghapus pesan bubble prospek sebelumnya agar chat tetap ringkas"""
    old_msg_ids = context.user_data.get('last_message_ids', [])
    for msg_id in old_msg_ids:
        try:
            await context.bot.delete_message(chat_id=chat_id, message_id=msg_id)
        except Exception:
            pass
    context.user_data['last_message_ids'] = []

# buat next prospek yang udah dicentang
async def send_prospect_page(context: ContextTypes.DEFAULT_TYPE, chat_id: int, page: int = 0):
    """Render bubble daftar prospek dengan proteksi real-time visited filter"""
    
    user_id = chat_id 
    visited_ids = get_visited_prospect_ids(user_id)
    
    all_prospects = [
        item for item in context.user_data.get('all_prospects', [])
        if str(item.get('prospect', {}).get('id')) not in visited_ids
    ]
    context.user_data['all_prospects'] = all_prospects

    if not all_prospects:
        keyboard_back = [
            [InlineKeyboardButton("🔙 Kembali ke Fitur 2", callback_data="menu_flow2")],
            [InlineKeyboardButton("🏠 Menu Utama", callback_data="menu_back_main")]
        ]
        nav_msg = await context.bot.send_message(
            chat_id=chat_id,
            text="✅ Semua prospek dalam daftar pencarian ini sudah selesai Anda kunjungi!",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(keyboard_back)
        )
        context.user_data['last_message_ids'] = [nav_msg.message_id]
        return

    # Pastikan index halaman tidak melebihi batas jika data berkurang
    max_page = (len(all_prospects) - 1) // PAGE_SIZE
    if page > max_page:
        page = max_page

    start_idx = page * PAGE_SIZE
    end_idx = start_idx + PAGE_SIZE
    current_page_items = all_prospects[start_idx:end_idx]

    cache_dict = context.user_data.get('prospects_cache', {})
    for item in current_page_items:
        p_id = item.get('prospect', {}).get('id')
        if p_id:
            cache_dict[str(p_id)] = item
    context.user_data['prospects_cache'] = cache_dict

    new_msg_ids = []

    for idx, item in enumerate(current_page_items, start=start_idx + 1):
        prospect = item.get('prospect', {})
        prospect_id = prospect.get('id')

        raw_nama = prospect.get('name') or prospect.get('nama') or '-'
        raw_alamat = str(prospect.get('alamat') or '-').strip()
        raw_wilayah = prospect.get('wilayah', '-')

        nama = html.escape(str(raw_nama))
        alamat = html.escape(str(raw_alamat))
        wilayah = html.escape(str(raw_wilayah))

        gmaps = prospect.get('url_gmaps') or f"https://www.google.com/maps/search/?api=1&query={nama.replace(' ', '+')}"

        # Cek apakah ada data jarak dari GPS sales
        dist_sales = prospect.get('distance_from_sales_m') or prospect.get('distance_m') or prospect.get('distance')
        if dist_sales is not None and str(dist_sales) != '-':
            dist_line = f"📐 Jarak dari Anda: <b>{round(float(dist_sales), 1)} meter</b>\n"
        else:
            dist_line = ""  

        tier = _classify_odp_tier(item.get('nearest_odp'))

        msg = (
            f'🏢 <b>{idx}. {nama}</b>\n'
            f'📍 Alamat: {alamat} ({wilayah})\n'
            f'{dist_line}'
            '📌 Status: <b>BELUM BERLANGGANAN</b>\n'
            f"🎯 Potensi: <b>{tier['short_badge']}</b>\n"
            f"🗺️ <a href='{gmaps}'>Buka Lokasi PT/CV di Google Maps</a>"
        )

        keyboard = [
            [
                InlineKeyboardButton(
                    '📍 Detail ODP & Rekomendasi Jaringan',
                    callback_data=f'check_odp_{prospect_id}',
                )
            ],
            [
                InlineKeyboardButton(
                    '✅ Tandai Sudah Dikunjungi',
                    callback_data=f'visited_{prospect_id}',
                )
            ],
        ]

        sent_msg = await context.bot.send_message(
            chat_id=chat_id,
            text=msg,
            parse_mode="HTML",
            disable_web_page_preview=True,
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
        new_msg_ids.append(sent_msg.message_id)

    nav_buttons = []
    pagination_row = []

    if page > 0:
        prev_start = (page - 1) * PAGE_SIZE + 1
        prev_end = page * PAGE_SIZE
        pagination_row.append(
            InlineKeyboardButton(f"⬅️ Sebelumnya ({prev_start}-{prev_end})", callback_data=f"flow2_page_{page - 1}")
        )

    if end_idx < len(all_prospects):
        next_count = min(PAGE_SIZE, len(all_prospects) - end_idx)
        next_range = f"{end_idx + 1}-{end_idx + next_count}"
        pagination_row.append(
            InlineKeyboardButton(f"➡️ Selanjutnya ({next_range})", callback_data=f"flow2_page_{page + 1}")
        )

    if pagination_row:
        nav_buttons.append(pagination_row)

    nav_buttons.append([InlineKeyboardButton("🔙 Kembali ke Fitur 2", callback_data="menu_flow2")])
    nav_buttons.append([InlineKeyboardButton("🏠 Menu Utama", callback_data="menu_back_main")])

    total_prospects = len(all_prospects)
    current_shown = min(end_idx, total_prospects)

    nav_msg = await context.bot.send_message(
        chat_id=chat_id,
        text=f"✅ Menampilkan <b>{start_idx + 1}-{current_shown} dari {total_prospects}</b> data prospek:",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(nav_buttons)
    )
    new_msg_ids.append(nav_msg.message_id)
    context.user_data['last_message_ids'] = new_msg_ids

async def send_category_prospect_page(context: ContextTypes.DEFAULT_TYPE, chat_id: int, page: int = 0):
    """Render bubble daftar prospek dengan proteksi real-time visited filter"""
    
    user_id = chat_id 
    visited_ids = get_visited_prospect_ids(user_id)
    
    all_prospects = [
        item for item in context.user_data.get('all_prospects', [])
        if str(item.get('prospect', {}).get('id')) not in visited_ids
    ]
    context.user_data['all_prospects'] = all_prospects

    if not all_prospects:
        keyboard_back = [
            [InlineKeyboardButton("🔙 Pilih Jenis Usaha", callback_data="flow2_by_category")],
            [InlineKeyboardButton("🏠 Menu Utama", callback_data="menu_back_main")]
        ]
        nav_msg = await context.bot.send_message(
            chat_id=chat_id,
            text="✅ Semua prospek dalam daftar pencarian ini sudah selesai Anda kunjungi!",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(keyboard_back)
        )
        context.user_data['last_message_ids'] = [nav_msg.message_id]
        return

    # Pastikan index halaman tidak melebihi batas jika data berkurang
    max_page = (len(all_prospects) - 1) // PAGE_SIZE
    if page > max_page:
        page = max_page

    start_idx = page * PAGE_SIZE
    end_idx = start_idx + PAGE_SIZE
    current_page_items = all_prospects[start_idx:end_idx]

    cache_dict = context.user_data.get('prospects_cache', {})
    for item in current_page_items:
        p_id = item.get('prospect', {}).get('id')
        if p_id:
            cache_dict[str(p_id)] = item
    context.user_data['prospects_cache'] = cache_dict

    new_msg_ids = []

    for idx, item in enumerate(current_page_items, start=start_idx + 1):
        prospect = item.get('prospect', {})
        prospect_id = prospect.get('id')

        raw_nama = prospect.get('name') or prospect.get('nama') or '-'
        raw_alamat = str(prospect.get('alamat') or '-').strip()
        raw_wilayah = prospect.get('wilayah', '-')

        nama = html.escape(str(raw_nama))
        alamat = html.escape(str(raw_alamat))
        wilayah = html.escape(str(raw_wilayah))

        gmaps = prospect.get('url_gmaps') or f"https://www.google.com/maps/search/?api=1&query={nama.replace(' ', '+')}"

        # Cek apakah ada data jarak dari GPS sales
        dist_sales = prospect.get('distance_from_sales_m') or prospect.get('distance_m') or prospect.get('distance')
        if dist_sales is not None and str(dist_sales) != '-':
            dist_line = f"📐 Jarak dari Anda: <b>{round(float(dist_sales), 1)} meter</b>\n"
        else:
            dist_line = ""  

        tier = _classify_odp_tier(item.get('nearest_odp'))

        msg = (
            f'🏢 <b>{idx}. {nama}</b>\n'
            f'📍 Alamat: {alamat} ({wilayah})\n'
            f'{dist_line}'
            '📌 Status: <b>BELUM BERLANGGANAN</b>\n'
            f"🎯 Potensi: <b>{tier['short_badge']}</b>\n"
            f"🗺️ <a href='{gmaps}'>Buka Lokasi PT/CV di Google Maps</a>"
        )

        keyboard = [
            [
                InlineKeyboardButton(
                    '📍 Detail ODP & Rekomendasi Jaringan',
                    callback_data=f'check_odp_{prospect_id}',
                )
            ],
            [
                InlineKeyboardButton(
                    '✅ Tandai Sudah Dikunjungi',
                    callback_data=f'visited_{prospect_id}',
                )
            ],
        ]

        sent_msg = await context.bot.send_message(
            chat_id=chat_id,
            text=msg,
            parse_mode="HTML",
            disable_web_page_preview=True,
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
        new_msg_ids.append(sent_msg.message_id)

    nav_buttons = []
    pagination_row = []

    if page > 0:
        prev_start = (page - 1) * PAGE_SIZE + 1
        prev_end = page * PAGE_SIZE
        pagination_row.append(
            InlineKeyboardButton(f"⬅️ Sebelumnya ({prev_start}-{prev_end})", callback_data=f"flow2_page_{page - 1}")
        )

    if end_idx < len(all_prospects):
        next_count = min(PAGE_SIZE, len(all_prospects) - end_idx)
        next_range = f"{end_idx + 1}-{end_idx + next_count}"
        pagination_row.append(
            InlineKeyboardButton(f"➡️ Selanjutnya ({next_range})", callback_data=f"flow2_page_{page + 1}")
        )

    if pagination_row:
        nav_buttons.append(pagination_row)

    nav_buttons.append([InlineKeyboardButton("🔙 Pilih Jenis Usaha", callback_data="flow2_by_category")])
    nav_buttons.append([InlineKeyboardButton("🏠 Menu Utama", callback_data="menu_back_main")])

    total_prospects = len(all_prospects)
    current_shown = min(end_idx, total_prospects)

    nav_msg = await context.bot.send_message(
        chat_id=chat_id,
        text=f"✅ Menampilkan <b>{start_idx + 1}-{current_shown} dari {total_prospects}</b> data prospek:",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(nav_buttons)
    )
    new_msg_ids.append(nav_msg.message_id)
    context.user_data['last_message_ids'] = new_msg_ids


#buat tandain yang udah dikunjungi (checklist)
async def handle_mark_visited(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handler saat sales klik 'Tandai Sudah Dikunjungi'"""
    query = update.callback_query
    await query.answer("✅ Berhasil ditandai sudah dikunjungi!")

    prospect_id = query.data.replace("visited_", "")
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id

    # 1. Simpan ke database SQLite
    mark_as_visited(user_id, prospect_id)

    # 2. Hapus prospek dari list memori sesi saat ini agar tidak muncul lagi saat di-Back/Next
    all_prospects = context.user_data.get('all_prospects', [])
    context.user_data['all_prospects'] = [
        item for item in all_prospects 
        if str(item.get('prospect', {}).get('id')) != str(prospect_id)
    ]

    # 3. Hapus bubble pesan PT tersebut dari layar
    try:
        await query.message.delete()
    except Exception:
        pass

async def handle_flow2_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data["active_flow"] = "flow2"
    query = update.callback_query
    await query.answer()

    text = (
        "🔍 *FITUR 2: CARI PROSPEK & CEK ODP TERDEKAT*\n\n"
        "Silakan pilih metode pencarian prospek yang ingin digunakan:"
    )

    keyboard = [
        [InlineKeyboardButton(
            "🏢 Cari Berdasarkan Nama Prospek",
            callback_data="flow2_by_pt"
        )],
        [InlineKeyboardButton(
            "🏷️ Cari Berdasarkan Jenis Usaha",
            callback_data="flow2_by_category"
        )],
        [InlineKeyboardButton(
            "🌆 Cari Berdasarkan Kota/Witel",
            callback_data="flow2_by_city"
        )],
        [InlineKeyboardButton(
            "📍 Kirim Lokasi Saat Ini (GPS)",
            callback_data="flow2_by_location"
        )],
        [InlineKeyboardButton(
            "🔙 Kembali ke Menu Utama",
            callback_data="menu_back_main"
        )]
    ]

    await query.message.edit_text(
        text,
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )
# flow utama (search pt cv)
async def handle_flow2_options(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data["active_flow"] = "flow2"
    
    query = update.callback_query
    await query.answer()

    keyboard_back = [[InlineKeyboardButton("🔙 Kembali ke Pilihan Fitur 2", callback_data="menu_flow2")]]

    if query.data == "flow2_by_category":
        await handle_flow2_category_menu(update, context)
        return
    elif query.data == "flow2_by_pt":
        context.user_data['search_mode'] = 'PT'
        context.user_data['flow2_searching_pt'] = True
        await query.message.edit_text(
            "🔎 *CARI NAMA USAHA*\n\n"
            "Ketik nama usaha  yang ingin kamu cari.\n\n"
            "Contoh:\n"
            "• CV Bintang\n"
            "• PT Batu Karang Produksi SKT Unit 1\n"
            "• CV Gunung Batu Penjuru",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(keyboard_back)
        )

    elif query.data == "flow2_by_city":
        context.user_data['search_mode'] = 'CITY'
        
        # --- MEMBUAT GRID TOMBOL KOTA (3 KOLOM) ---
        cities = [
            "Malang", "Batu", "Kepanjen", 
            "Kediri", "Blitar", "Tulungagung", 
            "Nganjuk", "Bojonegoro", "Tuban", 
            "Madiun", "Ngawi", "Ponorogo"
        ]
        
        keyboard_cities = []
        row = []
        for city in cities:
            row.append(InlineKeyboardButton(city, callback_data=f"search_city_{city}"))
            if len(row) == 3:
                keyboard_cities.append(row)
                row = []
        if row: 
            keyboard_cities.append(row)
            
        keyboard_cities.append([InlineKeyboardButton("🔙 Kembali ke Pilihan Fitur 2", callback_data="menu_flow2")])

        await query.message.edit_text(
            "📍 *Silakan pilih Kota/Wilayah dari daftar di bawah ini:*", 
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(keyboard_cities)
        )

    elif query.data == "flow2_by_location":
        location_keyboard_back = [[
            InlineKeyboardButton(
                "⬅️ Kembali ke Pilihan Fitur 2",
                callback_data="menu_flow2"
            )
        ]]
        instructions = (
            "📍 *PETUNJUK PENGIRIMAN LOKASI*\n\n"
            "Silakan gunakan fitur lokasi bawaan Telegram:\n\n"
            "1. Tekan ikon Lampiran (📎) di samping kolom pesan.\n"
            "2. Pilih menu Location / Lokasi.\n"
            "3. Pilih Send My Current Location (Lokasi saat ini) ATAU geser peta dan tekan Send selected location (Lokasi pilihan).\n\n"
            "🏢 Setelah lokasi dikirim, Bot akan mencari daftar prospek target di sekitar titik tersebut."
        )
        await query.message.edit_text(
            instructions, 
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(location_keyboard_back)
        )

async def handle_flow2_category_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data["active_flow"] = "flow2"

    query = update.callback_query
    await query.answer()

    keyboard = [
        [
            InlineKeyboardButton("📋 Semua Usaha", callback_data="flow2_category_all"),
            InlineKeyboardButton("🏢 PT / CV / UD", callback_data="flow2_category_company"),
        ],
        [
            InlineKeyboardButton("🍜 Restoran & Kuliner", callback_data="flow2_category_food"),
            InlineKeyboardButton("🛍️ Toko & Retail", callback_data="flow2_category_retail"),
        ],
        [
            InlineKeyboardButton("🏨 Hotel & Penginapan", callback_data="flow2_category_hotel"),
            InlineKeyboardButton("🎓 Pendidikan", callback_data="flow2_category_education"),
        ],
        [
            InlineKeyboardButton("🏥 Kesehatan", callback_data="flow2_category_health"),
            InlineKeyboardButton("🔧 Bengkel & Otomotif", callback_data="flow2_category_automotive"),
        ],
        [
            InlineKeyboardButton("💼 Jasa", callback_data="flow2_category_service"),
            InlineKeyboardButton("🏭 Industri", callback_data="flow2_category_industry"),
        ],
        [
            InlineKeyboardButton("🏢 Kantor / Perusahaan", callback_data="flow2_category_office"),
        ],
        [
            InlineKeyboardButton("🔙 Kembali", callback_data="menu_flow2"),
        ],
    ]

    await query.message.edit_text(
        "🏷️ *PILIH JENIS USAHA*\n\n"
        "Silakan pilih jenis usaha yang ingin dicari:",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

async def handle_flow2_category(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handler saat user memilih kategori jenis usaha."""

    query = update.callback_query
    await query.answer()

    category_map = {
        "flow2_category_all": ("all", "Semua Usaha"),
        "flow2_category_company": ("company", "PT / CV / UD"),
        "flow2_category_food": ("food", "Restoran & Kuliner"),
        "flow2_category_retail": ("retail", "Toko & Retail"),
        "flow2_category_hotel": ("hotel", "Hotel & Penginapan"),
        "flow2_category_education": ("education", "Pendidikan"),
        "flow2_category_health": ("health", "Kesehatan"),
        "flow2_category_automotive": ("automotive", "Bengkel & Otomotif"),
        "flow2_category_service": ("service", "Jasa"),
        "flow2_category_industry": ("industry", "Industri"),
        "flow2_category_office": ("office", "Kantor / Perusahaan"),
    }

    selected_category = category_map.get(query.data)

    if not selected_category:
        await query.message.reply_text(
            "⚠️ Kategori tidak dikenali."
        )
        return

    kategori_key, category_label = selected_category

    # Simpan kategori yang dipilih ke session user
    context.user_data["flow2_category"] = kategori_key
    context.user_data["flow2_category_label"] = category_label

    cities = [
        "Malang", "Batu", "Kepanjen", 
        "Kediri", "Blitar", "Tulungagung",
        "Nganjuk", "Bojonegoro", "Tuban",
        "Madiun", "Ngawi", "Ponorogo"
    ]

    keyboard_cities = []

    row = [
        InlineKeyboardButton(
            "Semua Wilayah", 
            callback_data="flow2_category_city_all"
        )
    ]
    keyboard_cities.append(row)

    row = [] 

    for city in cities: 
        row.append(
            InlineKeyboardButton(
                city,
                callback_data=f"flow2_category_city_{city}"
            )
        )
        if len(row) == 3:
            keyboard_cities.append(row)
            row = []
    if row:
        keyboard_cities.append(row)

    keyboard_cities.append([
        InlineKeyboardButton(
            "🔙 Kembali Pilih Jenis Usaha",
            callback_data="flow2_by_category"
        )
    ])

    keyboard_cities.append([
        InlineKeyboardButton(
            "Kembali ke Pilihan Fitur 2",
            callback_data="menu_flow2"
        )
    ])

    await query.message.edit_text(
        f"🏷️ <b>Jenis Usaha:</b> {html.escape(category_label)}\n\n"
        "🌆 <b>Pilih Kota/Witel</b>\n\n"
        "Silakan pilih wilayah yang ingin dicari:",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(keyboard_cities)
    )

async def handle_flow2_category_city(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handler saat user memilih kota setelah memilih jenis usaha."""

    query = update.callback_query
    await query.answer()

    # Ambil kategori yang sebelumnya dipilih
    kategori_key = context.user_data.get("flow2_category")
    category_label = context.user_data.get("flow2_category_label", "Semua Usaha")

    if not kategori_key:
        await query.message.edit_text(
            "⚠️ Jenis usaha belum dipilih.",
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton(
                        "🔙 Pilih Jenis Usaha",
                        callback_data="flow2_by_category"
                    )
                ],
                [
                    InlineKeyboardButton(
                        "🔙 Kembali ke Pilihan Fitur 2",
                        callback_data="menu_flow2"
                    )
                ]
            ])
        )
        return

    # Ambil kota dari callback
    city_name = query.data.replace("flow2_category_city_", "")

    # "all" berarti semua wilayah
    if city_name == "all":
        wilayah = None
        city_label = "Semua Wilayah"
    else:
        wilayah = city_name
        city_label = city_name

    chat_id = update.effective_chat.id
    user_id = update.effective_user.id

    # Tampilkan loading
    await query.message.edit_text(
        f"🔍 Mencari prospek...\n\n"
        f"🏷️ Jenis Usaha: <b>{html.escape(category_label)}</b>\n"
        f"🌆 Wilayah: <b>{html.escape(city_label)}</b>",
        parse_mode="HTML"
    )

    # Cari berdasarkan kategori + wilayah
    prospects = search_prospects_from_fastapi(
        query=None,
        category=kategori_key,
        wilayah=wilayah,
        limit=20,
    )

    # Hilangkan prospek yang sudah dikunjungi
    visited_ids = get_visited_prospect_ids(user_id)

    prospects = [
        item for item in prospects
        if str(item.get("prospect", {}).get("id")) not in visited_ids
    ]

    # Jika tidak ada hasil
    if not prospects:
        keyboard_back = [
            [
                InlineKeyboardButton(
                    "🔙 Kembali Pilih Kota/Witel",
                    callback_data=f"flow2_category_{kategori_key}"
                )
            ],
            [
                InlineKeyboardButton(
                    "🔙 Kembali Pilih Jenis Usaha",
                    callback_data="flow2_by_category"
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
            f"❌ Tidak ditemukan prospek.\n\n"
            f"🏷️ Jenis Usaha: <b>{html.escape(category_label)}</b>\n"
            f"🌆 Wilayah: <b>{html.escape(city_label)}</b>",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(keyboard_back)
        )
        return

    # Simpan hasil pencarian
    context.user_data["all_prospects"] = prospects
    context.user_data["prospects_cache"] = {}

    # Hapus pesan loading
    try:
        await query.message.delete()
    except Exception:
        pass

    await clear_previous_messages(context, chat_id)

    # Tampilkan daftar prospek
    await send_category_prospect_page(
        context,
        chat_id=chat_id,
        page=0
    )

async def handle_city_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handler ketika salah satu tombol kota diklik"""
    query = update.callback_query
    await query.answer()

    # Ambil nama kota dari callback_data (contoh: "search_city_Malang" -> "Malang")
    city_name = query.data.replace("search_city_", "")
    chat_id = update.effective_chat.id
    user_id = update.effective_user.id

    keyboard_back = [
        [InlineKeyboardButton("🔙 Kembali ke Pilihan Fitur 2", callback_data="menu_flow2")],
        [InlineKeyboardButton("🏠 Menu Utama", callback_data="menu_back_main")]
    ]

    # Ubah teks menu menjadi status loading
    await query.message.edit_text(f"🔍 Mencari data prospek di kota: <b>{html.escape(city_name)}</b>...", parse_mode="HTML")

    # Ambil data dari FastAPI
    prospects = search_prospects_from_fastapi(
        query=None,
        wilayah=city_name,
        limit=20,
    )

    # Filter khusus kota agar lebih akurat
    if prospects:
        filtered_prospects = []
        for item in prospects:
            prospect = item.get('prospect', {})
            p_wilayah = str(prospect.get('wilayah', '')).upper()
            p_alamat = str(prospect.get('alamat', '')).upper()
            if city_name.upper() in p_wilayah or city_name.upper() in p_alamat:
                filtered_prospects.append(item)
        prospects = filtered_prospects

    # Filter out prospek yang sudah pernah dikunjungi oleh sales ini
    visited_ids = get_visited_prospect_ids(user_id)
    prospects = [item for item in prospects if str(item.get('prospect', {}).get('id')) not in visited_ids]

    if not prospects:
        await query.message.edit_text(
            f"❌ Data prospek di kota <b>{html.escape(city_name)}</b> tidak ditemukan atau semua sudah Anda kunjungi.",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(keyboard_back)
        )
        return

    context.user_data['all_prospects'] = prospects
    context.user_data['prospects_cache'] = {}
    
    # Hapus pesan loading dan bubble lama
    try:
        await query.message.delete()
    except:
        pass
    await clear_previous_messages(context, chat_id)
    
    # Tampilkan bubble prospek
    await send_prospect_page(context, chat_id=chat_id, page=0)

# ketika user share live loc
async def handle_location_search(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_location = update.message.location
    lat = user_location.latitude
    lon = user_location.longitude
    chat_id = update.effective_chat.id
    user_id = update.effective_user.id

    keyboard_back = [
        [InlineKeyboardButton("🔙 Kembali ke Pilihan Fitur 2", callback_data="menu_flow2")],
        [InlineKeyboardButton("🏠 Menu Utama", callback_data="menu_back_main")]
    ]

    await update.message.reply_text(f"📍 Lokasi diterima (`{round(lat, 5)}, {round(lon, 5)}`).\nMengambil data..", parse_mode="Markdown")

    prospects = get_nearby_prospects_from_fastapi(lat, lon, limit=20)

    # Filter out prospek yang sudah pernah dikunjungi oleh sales ini
    visited_ids = get_visited_prospect_ids(user_id)
    prospects = [item for item in prospects if str(item.get('prospect', {}).get('id')) not in visited_ids]

    if not prospects:
        await update.message.reply_text(
            "❌ Tidak ditemukan prospek (atau semua prospek terdekat sudah Anda kunjungi).",
            reply_markup=InlineKeyboardMarkup(keyboard_back)
        )
        return

    first_item = prospects[0].get('prospect', {})
    closest_distance = first_item.get('distance_from_sales_m') or first_item.get('distance_m')

    if closest_distance is not None and float(closest_distance) > MAX_GPS_RADIUS_METERS:
        jarak_km = round(float(closest_distance) / 1000, 1)
        await update.message.reply_text(
            f"⚠️ <b>Lokasi di Luar Ruang Lingkup Operasional</b>\n\n"
            f"Titik lokasi Anda saat ini berjarak <b>{jarak_km} km</b> dari wilayah prospek terdekat (Melebihi batas max 5 km).\n\n"
            f"📌 <i>Layanan TARA saat ini hanya mencakup wilayah Witel Jatim Barat (Malang Raya, Kediri Raya, Madiun Raya).</i>",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(keyboard_back)
        )
        return

    context.user_data['all_prospects'] = prospects
    context.user_data['prospects_cache'] = {}
    
    await clear_previous_messages(context, chat_id)
    await send_prospect_page(context, chat_id=chat_id, page=0)

# ketika user search by teks
async def handle_prospect_text_search(update: Update, context: ContextTypes.DEFAULT_TYPE):
    raw_text = update.message.text.strip()
    search_mode = context.user_data.get('search_mode', 'PT')
    chat_id = update.effective_chat.id
    user_id = update.effective_user.id

    keyboard_back = [
        [InlineKeyboardButton("🔙 Kembali ke Pilihan Fitur 2", callback_data="menu_flow2")],
        [InlineKeyboardButton("🏠 Menu Utama", callback_data="menu_back_main")]
    ]

    if search_mode == 'CITY':
        city_input_upper = raw_text.upper()
        is_valid_city = any(city in city_input_upper for city in VALID_CITIES)
        
        if not is_valid_city:
            await update.message.reply_text(
                f"⚠️ Kota/Wilayah <b>{html.escape(raw_text)}</b> tidak termasuk dalam ruang lingkup wilayah operasional.\n\n"
                f"📌 <i>Kota yang tersedia: Malang, Batu, Kepanjen, Kediri, Blitar, Tulungagung, Nganjuk, Bojonegoro, Tuban, Madiun, Ngawi, Ponorogo, Magetan, Pacitan.</i>",
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(keyboard_back)
            )
            return

    await update.message.reply_text(f"🔍 Mencari data prospek: <b>{html.escape(raw_text)}</b>...", parse_mode="HTML")

    # prospects = search_prospects_from_fastapi(raw_text, limit=20)
    if search_mode == 'CITY':
        prospects = search_prospects_from_fastapi(
            query=None,
            wilayah=raw_text,
            limit=20,
        )
    else:
        prospects = search_prospects_from_fastapi(
            query=raw_text,
            limit=20,
        )

    if search_mode == 'CITY' and prospects:
        filtered_prospects = []
        for item in prospects:
            prospect = item.get('prospect', {})
            p_wilayah = str(prospect.get('wilayah', '')).upper()
            p_alamat = str(prospect.get('alamat', '')).upper()
            if raw_text.upper() in p_wilayah or raw_text.upper() in p_alamat:
                filtered_prospects.append(item)
        prospects = filtered_prospects

    # Filter out prospek yang sudah pernah dikunjungi oleh sales ini
    visited_ids = get_visited_prospect_ids(user_id)
    prospects = [item for item in prospects if str(item.get('prospect', {}).get('id')) not in visited_ids]

    if not prospects:
        await update.message.reply_text(
            "❌ Data tidak ditemukan atau sudah Anda tandai dikunjungi.",
            reply_markup=InlineKeyboardMarkup(keyboard_back)
        )
        return

    context.user_data['all_prospects'] = prospects
    context.user_data['prospects_cache'] = {}
    
    await clear_previous_messages(context, chat_id)
    await send_prospect_page(context, chat_id=chat_id, page=0)

# untuk pagination (next prospek)
async def handle_flow2_pagination(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    page = int(query.data.replace("flow2_page_", ""))
    chat_id = update.effective_chat.id

    await clear_previous_messages(context, chat_id)
    await send_prospect_page(context, chat_id=chat_id, page=page)

# cek odp terdekat
async def handle_odp_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    prospect_id = query.data.replace("check_odp_", "")
    cache = context.user_data.get('prospects_cache', {})
    item = cache.get(prospect_id)

    if not item:
        await query.message.reply_text("⚠️ Data prospek tidak ditemukan, silakan lakukan pencarian ulang.")
        return

    prospect = item.get('prospect') or {}
    nearest_odp = item.get('nearest_odp') or {}

    nama_pt = html.escape(
        str(prospect.get('name') or prospect.get('nama') or '-')
    )
    odp_name = html.escape(str(nearest_odp.get('name') or '-'))
    tier = _classify_odp_tier(nearest_odp)

    odp_lat = nearest_odp.get('latitude')
    odp_lon = nearest_odp.get('longitude')

    if odp_lat and odp_lon:
      odp_gmaps = f'https://www.google.com/maps/search/?api=1&query={odp_lat},{odp_lon}'
    else:
      odp_gmaps = (
          prospect.get('url_gmaps')
          or f"https://www.google.com/maps/search/?api=1&query={nama_pt.replace(' ', '+')}"
      )

    if tier['has_odp']:
      odp_info = (
          f'📡 Kode ODP Terdekat: <b>{odp_name}</b>\n'
          f"📏 Jarak ke PT/CV: <b>{tier['dist']} meter</b>\n"
          f"🔌 Sisa Port: <b>{tier['port']}</b>\n"
          f"💡 Saran: <i>{tier['saran']}</i>"
      )
    else:
      odp_info = (
          '⚠️ Belum ditemukan ODP eksisting dalam jangkauan pencarian.\n'
          f"💡 Saran: <i>{tier['saran']}</i>"
      )

    response = (
        '📡 <b>HASIL ANALISIS ODP & POTENSI JARINGAN</b>\n'
        f'🏢 Prospek: <b>{nama_pt}</b>\n\n'
        f"{tier['full_badge']}\n"
        f'{odp_info}\n'
        f"🗺️ <a href='{odp_gmaps}'>Buka Titik Lokasi ODP di Google Maps</a>"
    )

    keyboard_quick_nav = [
        [
            InlineKeyboardButton("🔙 Cari Ulang Fitur 2", callback_data="menu_flow2"),
            InlineKeyboardButton("🏠 Menu Utama", callback_data="menu_back_main")
        ]
    ]

    sent_msg = await query.message.reply_text(
        text=response, 
        parse_mode="HTML", 
        disable_web_page_preview=True,
        reply_to_message_id=query.message.message_id,
        reply_markup=InlineKeyboardMarkup(keyboard_quick_nav)
    )

    last_ids = context.user_data.get('last_message_ids', [])
    last_ids.append(sent_msg.message_id)
    context.user_data['last_message_ids'] = last_ids

# Untuk tombol reset
async def handle_reset_visited(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handler saat sales menjalankan /reset atau menekan tombol reset"""
    user_id = update.effective_user.id
    reset_user_visited(user_id)

    response_text = (
        "✅ <b>Riwayat kunjungan Anda berhasil di-reset!</b>\n\n"
        "Semua prospek yang sebelumnya ditandai kini dapat dicari dan dilihat kembali."
    )
    
    keyboard = [
        [InlineKeyboardButton("🔍 Cari Prospek (Fitur 2)", callback_data="menu_flow2")],
        [InlineKeyboardButton("🏠 Menu Utama", callback_data="menu_back_main")]
    ]

    if update.message:
        await update.message.reply_text(
            response_text,
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
    elif update.callback_query:
        query = update.callback_query
        await query.answer()
        await query.message.edit_text(
            response_text,
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
