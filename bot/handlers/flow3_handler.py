import html
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ContextTypes

from services.db_service import (
    search_desa_by_location,
    search_ps_desa_by_customer,
    get_nearby_odps_from_fastapi,
)
from services.external_api import search_location

FLOW3_PAGE_SIZE = 5


def _menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📍 Cari Pelanggan Berdasarkan Lokasi", callback_data="flow3_by_location")],
        [InlineKeyboardButton("👤 Cari Pelanggan Berdasarkan Nama", callback_data="flow3_by_name")],
        [InlineKeyboardButton("🔙 Kembali ke Menu Utama", callback_data="menu_back_main")],
    ])


def _after_search_keyboard(mode: str) -> InlineKeyboardMarkup:
    again_cb = "flow3_by_location" if mode == "location" else "flow3_by_name"
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🔍 Cari Lagi", callback_data=again_cb)],
        [InlineKeyboardButton("📋 Menu Data Desa", callback_data="flow3_back_menu")],
        [InlineKeyboardButton("🏠 Menu Utama", callback_data="menu_back_main")],
    ])


async def _clear_flow3_messages(context: ContextTypes.DEFAULT_TYPE, chat_id: int):
    old_msg_ids = context.user_data.get("flow3_last_message_ids", [])
    for msg_id in old_msg_ids:
        try:
            await context.bot.delete_message(chat_id=chat_id, message_id=msg_id)
        except Exception:
            pass
    context.user_data["flow3_last_message_ids"] = []

async def send_flow3_location_page(context: ContextTypes.DEFAULT_TYPE, chat_id: int, page: int = 0):
    results = context.user_data.get("flow3_location_results", [])
    keyword = context.user_data.get("flow3_last_keyword", "")

    if not results:
        return

    max_page = (len(results) - 1) // FLOW3_PAGE_SIZE
    page = max(0, min(page, max_page))
    start_idx = page * FLOW3_PAGE_SIZE
    end_idx = start_idx + FLOW3_PAGE_SIZE
    page_items = results[start_idx:end_idx]

    new_msg_ids = []

    for offset, item in enumerate(page_items):
        global_idx = start_idx + offset
        nomor_tampil = global_idx + 1

        desa = html.escape(item["nama_desa"])
        kec = html.escape(item["kecamatan"])
        kab = html.escape(item["kab_kota"])
        status_sumber = item.get("status_berlangganan_sumber")
        final_customers = item.get("final_customers", [])
        pending_customers = item.get("pending_customers", [])

        gmaps_query = f"Kantor+Desa+{item['nama_desa']}+{item['kecamatan']}+{item['kab_kota']}".replace(" ", "+")
        gmaps_url = f"https://www.google.com/maps/search/?api=1&query={gmaps_query}"

        lines = [
            f"🏘 <b>{nomor_tampil}. Desa {desa}</b>",
            f"📍 Kecamatan: {kec} ({kab})",
        ]

        if status_sumber:
            lines.append(f"📌 Status: <b>{html.escape(status_sumber)}</b>")

        if not final_customers and not pending_customers:
            lines.append("👤 Pelanggan: <i>Belum ada data pelanggan terpetakan</i>")
        else:
            lines.append("👤 <b>Pelanggan Terpetakan:</b>")
            for idx_c, cust in enumerate(final_customers, start=1):
                cname = html.escape(cust["customer_name"])
                lines.append(f"   {idx_c}. <b>{cname}</b> (Sudah Dimapping)")
            for idx_p, cand in enumerate(pending_customers, start=len(final_customers) + 1):
                cname = html.escape(cand["customer_name"])
                total_cands = cand.get("total_candidates", 0)
                ket = f"Kandidat {total_cands} desa - Perlu Verifikasi Admin" if total_cands > 1 else "Perlu Verifikasi Admin"
                lines.append(f"   {idx_p}. <b>{cname}</b> ({ket})")

        lines.append(f"🗺️ <a href='{gmaps_url}'>Buka Lokasi Desa di Google Maps</a>")


        sent_msg = await context.bot.send_message(
            chat_id=chat_id,
            text="\n".join(lines),
            parse_mode="HTML",
            disable_web_page_preview=True,
        )
        new_msg_ids.append(sent_msg.message_id)

    nav_buttons = []
    pagination_row = []

    if page > 0:
        prev_start = (page - 1) * FLOW3_PAGE_SIZE + 1
        prev_end = page * FLOW3_PAGE_SIZE
        pagination_row.append(
            InlineKeyboardButton(f"⬅️ Sebelumnya ({prev_start}-{prev_end})", callback_data=f"flow3_loc_page_{page - 1}")
        )

    if end_idx < len(results):
        next_count = min(FLOW3_PAGE_SIZE, len(results) - end_idx)
        next_range = f"{end_idx + 1}-{end_idx + next_count}"
        pagination_row.append(
            InlineKeyboardButton(f"➡️ Selanjutnya ({next_range})", callback_data=f"flow3_loc_page_{page + 1}")
        )

    if pagination_row:
        nav_buttons.append(pagination_row)

    nav_buttons.append([InlineKeyboardButton("🔍 Cari Desa Lain", callback_data="flow3_by_location")])
    nav_buttons.append([InlineKeyboardButton("📋 Menu Data Desa", callback_data="flow3_back_menu")])
    nav_buttons.append([InlineKeyboardButton("🏠 Menu Utama", callback_data="menu_back_main")])

    total_items = len(results)
    current_shown = min(end_idx, total_items)

    nav_msg = await context.bot.send_message(
        chat_id=chat_id,
        text=(
            f"✅ Menampilkan <b>{start_idx + 1}-{current_shown} dari {total_items}</b> desa "
            f"untuk kata kunci \"<b>{html.escape(keyword)}</b>\":"
        ),
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(nav_buttons),
    )
    new_msg_ids.append(nav_msg.message_id)
    context.user_data["flow3_last_message_ids"] = new_msg_ids


async def send_flow3_name_page(context: ContextTypes.DEFAULT_TYPE, chat_id: int, page: int = 0):
    results = context.user_data.get("flow3_name_results", [])
    keyword = context.user_data.get("flow3_last_keyword", "")

    if not results:
        return

    max_page = (len(results) - 1) // FLOW3_PAGE_SIZE
    page = max(0, min(page, max_page))
    start_idx = page * FLOW3_PAGE_SIZE
    end_idx = start_idx + FLOW3_PAGE_SIZE
    page_items = results[start_idx:end_idx]

    new_msg_ids = []

    for offset, row in enumerate(page_items):
        global_idx = start_idx + offset
        nomor_tampil = global_idx + 1

        cname = html.escape(row["customer_name"])
        caddr = html.escape(row["customer_address"])
        gmaps_query = f"{row['customer_name']}+{row['customer_address']}".replace(" ", "+")
        gmaps_url = f"https://www.google.com/maps/search/?api=1&query={gmaps_query}"

        msg = (
            f"👤 <b>{nomor_tampil}. {cname}</b>\n"
            f"📍 Alamat: {caddr}\n"
            f"📌 Sumber: <b>DATA PS DESA</b>\n"
            f"🗺️ <a href='{gmaps_url}'>Buka Lokasi di Google Maps</a>"
        )

        sent_msg = await context.bot.send_message(
            chat_id=chat_id,
            text=msg,
            parse_mode="HTML",
            disable_web_page_preview=True,
        )
        new_msg_ids.append(sent_msg.message_id)

    nav_buttons = []
    pagination_row = []

    if page > 0:
        prev_start = (page - 1) * FLOW3_PAGE_SIZE + 1
        prev_end = page * FLOW3_PAGE_SIZE
        pagination_row.append(
            InlineKeyboardButton(f"⬅️ Sebelumnya ({prev_start}-{prev_end})", callback_data=f"flow3_name_page_{page - 1}")
        )

    if end_idx < len(results):
        next_count = min(FLOW3_PAGE_SIZE, len(results) - end_idx)
        next_range = f"{end_idx + 1}-{end_idx + next_count}"
        pagination_row.append(
            InlineKeyboardButton(f"➡️ Selanjutnya ({next_range})", callback_data=f"flow3_name_page_{page + 1}")
        )

    if pagination_row:
        nav_buttons.append(pagination_row)

    nav_buttons.append([InlineKeyboardButton("🔍 Cari Pelanggan Lain", callback_data="flow3_by_name")])
    nav_buttons.append([InlineKeyboardButton("📋 Menu Data Desa", callback_data="flow3_back_menu")])
    nav_buttons.append([InlineKeyboardButton("🏠 Menu Utama", callback_data="menu_back_main")])

    total_items = len(results)
    current_shown = min(end_idx, total_items)

    nav_msg = await context.bot.send_message(
        chat_id=chat_id,
        text=(
            f"✅ Menampilkan <b>{start_idx + 1}-{current_shown} dari {total_items}</b> pelanggan "
            f"untuk kata kunci \"<b>{html.escape(keyword)}</b>\":"
        ),
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(nav_buttons),
    )
    new_msg_ids.append(nav_msg.message_id)
    context.user_data["flow3_last_message_ids"] = new_msg_ids


async def handle_flow3_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data["active_flow"] = "flow3"
    context.user_data.pop("flow3_search_mode", None)

    text = (
        "🏘 <b>DATA DESA</b>\n\n"
        "Silakan pilih jenis pencarian informasi pelanggan:"
    )

    if update.callback_query:
        await update.callback_query.answer()
        await update.callback_query.edit_message_text(
            text=text,
            parse_mode="HTML",
            reply_markup=_menu_keyboard(),
        )
    else:
        await update.message.reply_text(
            text=text,
            parse_mode="HTML",
            reply_markup=_menu_keyboard(),
        )


async def handle_flow3_options(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    context.user_data["active_flow"] = "flow3"

    if query.data == "flow3_by_location":
        context.user_data["flow3_search_mode"] = "location"
        await query.edit_message_text(
            "📍 <b>Cari Pelanggan Berdasarkan Lokasi</b>\n\n"
            "Masukkan nama <b>Desa atau Kelurahan</b> yang ingin dicari (contoh: <code>Mrican</code>):",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Kembali", callback_data="flow3_back_menu")]]),
        )
    elif query.data == "flow3_by_name":
        context.user_data["flow3_search_mode"] = "name"
        await query.edit_message_text(
            "👤 <b>Cari Pelanggan Berdasarkan Nama</b>\n\n"
            "Masukkan <b>Nama Pelanggan</b> atau <b>Alamat Pelanggan</b> (contoh: <code>Balai Desa Mrican</code>):",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Kembali", callback_data="flow3_back_menu")]]),
        )


async def handle_flow3_back_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await handle_flow3_menu(update, context)


async def handle_flow3_location_search(update: Update, context: ContextTypes.DEFAULT_TYPE):
    keyword = (update.message.text or "").strip()
    chat_id = update.effective_chat.id

    if not keyword:
        await update.message.reply_text("⚠️ Kata kunci tidak boleh kosong. Silakan masukkan nama desa:")
        return

    loading_msg = await update.message.reply_text(
        f"🔍 Mencari data desa: <b>{html.escape(keyword)}</b>...",
        parse_mode="HTML",
    )

    try:
        data = await search_desa_by_location(keyword)
    except Exception as e:
        await loading_msg.edit_text(
            f"❌ Terjadi gangguan saat mengambil data desa: <code>{html.escape(str(e))}</code>",
            parse_mode="HTML",
            reply_markup=_after_search_keyboard("location"),
        )
        return

    results = data.get("results", [])
    if not results:
        await loading_msg.edit_text(
            f"❌ Desa dengan kata kunci <b>{html.escape(keyword)}</b> tidak ditemukan pada data master desa.",
            parse_mode="HTML",
            reply_markup=_after_search_keyboard("location"),
        )
        return

    try:
        await loading_msg.delete()
    except Exception:
        pass

    context.user_data["flow3_location_results"] = results
    context.user_data["flow3_last_keyword"] = keyword

    await _clear_flow3_messages(context, chat_id)
    await send_flow3_location_page(context, chat_id=chat_id, page=0)


async def handle_flow3_name_search(update: Update, context: ContextTypes.DEFAULT_TYPE):
    keyword = (update.message.text or "").strip()
    chat_id = update.effective_chat.id

    if not keyword:
        await update.message.reply_text("⚠️ Kata kunci tidak boleh kosong. Silakan masukkan nama atau alamat pelanggan:")
        return

    loading_msg = await update.message.reply_text(
        f"🔍 Mencari pelanggan desa: <b>{html.escape(keyword)}</b>...",
        parse_mode="HTML",
    )

    try:
        data = await search_ps_desa_by_customer(keyword)
    except Exception as e:
        await loading_msg.edit_text(
            f"❌ Terjadi gangguan saat mencari data pelanggan: <code>{html.escape(str(e))}</code>",
            parse_mode="HTML",
            reply_markup=_after_search_keyboard("name"),
        )
        return

    results = data.get("results", [])
    if not results:
        await loading_msg.edit_text(
            "❌ Data pelanggan tidak ditemukan di DATA PS DESA. Silakan periksa kembali nama atau alamat yang dimasukkan.",
            reply_markup=_after_search_keyboard("name"),
        )
        return

    try:
        await loading_msg.delete()
    except Exception:
        pass

    context.user_data["flow3_name_results"] = results
    context.user_data["flow3_last_keyword"] = keyword

    await _clear_flow3_messages(context, chat_id)
    await send_flow3_name_page(context, chat_id=chat_id, page=0)


async def handle_flow3_pagination(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    chat_id = update.effective_chat.id

    await _clear_flow3_messages(context, chat_id)

    if query.data.startswith("flow3_loc_page_"):
        page = int(query.data.replace("flow3_loc_page_", ""))
        await send_flow3_location_page(context, chat_id=chat_id, page=page)
    elif query.data.startswith("flow3_name_page_"):
        page = int(query.data.replace("flow3_name_page_", ""))
        await send_flow3_name_page(context, chat_id=chat_id, page=page)


# async def handle_flow3_odp_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
#     query = update.callback_query
#     await query.answer("⏳ Sedang mengecek ODP terdekat...")

#     data_cb = query.data
#     keyboard_quick_nav = [
#         [
#             InlineKeyboardButton("📋 Menu Data Desa", callback_data="flow3_back_menu"),
#             InlineKeyboardButton("🏠 Menu Utama", callback_data="menu_back_main"),
#         ]
#     ]

#     if data_cb.startswith("desa_odp_loc_"):
#         idx = int(data_cb.replace("desa_odp_loc_", ""))
#         results = context.user_data.get("flow3_location_results", [])
#         if idx >= len(results):
#             await query.message.reply_text("⚠️ Sesi pencarian desa sudah kedaluwarsa, silakan cari ulang.")
#             return

#         item = results[idx]
#         title = f"Desa {item['nama_desa']}, Kec. {item['kecamatan']}"
#         search_queries = [
#             f"Kantor Desa {item['nama_desa']}, {item['kecamatan']}, {item['kab_kota']}",
#             f"{item['nama_desa']}, {item['kecamatan']}, {item['kab_kota']}",
#         ]
#         gmaps_fallback = f"https://www.google.com/maps/search/?api=1&query={title.replace(' ', '+')}"

#     else:
#         idx = int(data_cb.replace("desa_odp_name_", ""))
#         results = context.user_data.get("flow3_name_results", [])
#         if idx >= len(results):
#             await query.message.reply_text("⚠️ Sesi pencarian pelanggan sudah kedaluwarsa, silakan cari ulang.")
#             return

#         row = results[idx]
#         title = row["customer_name"]
#         search_queries = [
#             f"{row['customer_name']}, {row['customer_address']}",
#             row["customer_address"],
#         ]
#         gmaps_fallback = f"https://www.google.com/maps/search/?api=1&query={title.replace(' ', '+')}"

#     geo = None
#     for q in search_queries:
#         geo = search_location(q)
#         if geo:
#             break

#     if not geo:
#         response = (
#             f"📡 <b>HASIL PENGECEKAN ODP TERDEKAT</b>\n"
#             f"🏘 Target: <b>{html.escape(title)}</b>\n\n"
#             f"⚠️ Koordinat titik desa/pelanggan tidak ditemukan secara otomatis di peta.\n"
#             f"🗺️ <a href='{gmaps_fallback}'>Cek Lokasi Manual di Google Maps</a>"
#         )
#     else:
#         odps = get_nearby_odps_from_fastapi(
#             lat=geo["latitude"],
#             lon=geo["longitude"],
#             limit=1,
#         )
#         response = _format_odp_response(
#             title=title,
#             location_label=geo.get("display_name", title),
#             gmaps_fallback=gmaps_fallback,
#             odps=odps,
#         )

#     sent_msg = await query.message.reply_text(
#         text=response,
#         parse_mode="HTML",
#         disable_web_page_preview=True,
#         reply_to_message_id=query.message.message_id,
#         reply_markup=InlineKeyboardMarkup(keyboard_quick_nav),
#     )

#     last_ids = context.user_data.get("flow3_last_message_ids", [])
#     last_ids.append(sent_msg.message_id)
#     context.user_data["flow3_last_message_ids"] = last_ids