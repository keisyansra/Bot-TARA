import html
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ContextTypes

from services.db_service import (
    search_notaris,
    search_ps_notaris_by_customer,
)

FLOW4_PAGE_SIZE = 5


def _menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("⚖️ Cari Kantor Notaris (Nama / Alamat / Kota)", callback_data="flow4_by_notaris")],
        [InlineKeyboardButton("👤 Cari Pelanggan PS Notaris", callback_data="flow4_by_customer")],
        [InlineKeyboardButton("🔙 Kembali ke Menu Utama", callback_data="menu_back_main")],
    ])


def _after_search_keyboard(mode: str) -> InlineKeyboardMarkup:
    again_cb = "flow4_by_notaris" if mode == "notaris" else "flow4_by_customer"
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🔍 Cari Lagi", callback_data=again_cb)],
        [InlineKeyboardButton("📋 Menu Data Notaris", callback_data="flow4_back_menu")],
        [InlineKeyboardButton("🏠 Menu Utama", callback_data="menu_back_main")],
    ])


async def _clear_flow4_messages(context: ContextTypes.DEFAULT_TYPE, chat_id: int):
    old_msg_ids = context.user_data.get("flow4_last_message_ids", [])
    for msg_id in old_msg_ids:
        try:
            await context.bot.delete_message(chat_id=chat_id, message_id=msg_id)
        except Exception:
            pass
    context.user_data["flow4_last_message_ids"] = []


async def send_flow4_notaris_page(context: ContextTypes.DEFAULT_TYPE, chat_id: int, page: int = 0):
    results = context.user_data.get("flow4_notaris_results", [])
    keyword = context.user_data.get("flow4_last_keyword", "")

    if not results:
        return

    max_page = (len(results) - 1) // FLOW4_PAGE_SIZE
    page = max(0, min(page, max_page))
    start_idx = page * FLOW4_PAGE_SIZE
    end_idx = start_idx + FLOW4_PAGE_SIZE
    page_items = results[start_idx:end_idx]

    new_msg_ids = []

    for offset, item in enumerate(page_items):
        nomor_tampil = start_idx + offset + 1

        nama = html.escape(item.get("nama_bisnis") or "-")
        alamat = html.escape(item.get("alamat_lengkap") or "-")
        telda = html.escape(item.get("new_telda") or "-")
        odp = html.escape(item.get("odp_name") or "-")
        telp = html.escape(item.get("telepon") or "-")
        status = item.get("status_berlangganan", "BELUM BERLANGGANAN")
        gmaps_url = (item.get("google_maps_url") or "").strip()
        if not gmaps_url:
            gmaps_query = f"{item.get('nama_bisnis', '')}+{item.get('alamat_lengkap', '')}".replace(" ", "+")
            gmaps_url = f"https://www.google.com/maps/search/?api=1&query={gmaps_query}"

        status_badge = (
            "🟢 <b>SUDAH BERLANGGANAN</b>"
            if status == "SUDAH BERLANGGANAN"
            else "🔴 <b>BELUM BERLANGGANAN</b>"
        )

        lines = [
            f"⚖️ <b>{nomor_tampil}. {nama}</b>",
            f"📍 Alamat: {alamat}",
            f"🏢 Telda: {telda} | 📡 ODP: <b>{odp}</b>",
            f"📞 Telp: {telp}",
            f"📌 Status: {status_badge}",
        ]

        final_customers = item.get("final_customers", [])
        if final_customers:
            for cust in final_customers:
                cname = html.escape(cust.get("customer_name") or "-")
                # pkg = html.escape(cust.get("package_name") or "-")
                lines.append(f"   ✅ Terdaftar: <b>{cname}</b>")

        pending_customers = item.get("pending_customers", [])
        if pending_customers:
            for cand in pending_customers:
                cname = html.escape(cand.get("customer_name") or "-")
                lines.append(f"   ⏳ Kandidat PS: <i>{cname} (Perlu Verifikasi Admin)</i>")

        lines.append(f"🗺️ <a href='{gmaps_url}'>Buka Lokasi Notaris di Google Maps</a>")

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
        prev_start = (page - 1) * FLOW4_PAGE_SIZE + 1
        prev_end = page * FLOW4_PAGE_SIZE
        pagination_row.append(
            InlineKeyboardButton(f"⬅️ Sebelumnya ({prev_start}-{prev_end})", callback_data=f"flow4_notaris_page_{page - 1}")
        )

    if end_idx < len(results):
        next_count = min(FLOW4_PAGE_SIZE, len(results) - end_idx)
        next_range = f"{end_idx + 1}-{end_idx + next_count}"
        pagination_row.append(
            InlineKeyboardButton(f"➡️ Selanjutnya ({next_range})", callback_data=f"flow4_notaris_page_{page + 1}")
        )

    if pagination_row:
        nav_buttons.append(pagination_row)

    nav_buttons.append([InlineKeyboardButton("🔍 Cari Notaris Lain", callback_data="flow4_by_notaris")])
    nav_buttons.append([InlineKeyboardButton("📋 Menu Data Notaris", callback_data="flow4_back_menu")])
    nav_buttons.append([InlineKeyboardButton("🏠 Menu Utama", callback_data="menu_back_main")])

    total_items = len(results)
    current_shown = min(end_idx, total_items)

    nav_msg = await context.bot.send_message(
        chat_id=chat_id,
        text=(
            f"✅ Menampilkan <b>{start_idx + 1}-{current_shown} dari {total_items}</b> kantor notaris "
            f"untuk kata kunci \"<b>{html.escape(keyword)}</b>\":"
        ),
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(nav_buttons),
    )
    new_msg_ids.append(nav_msg.message_id)
    context.user_data["flow4_last_message_ids"] = new_msg_ids


async def send_flow4_customer_page(context: ContextTypes.DEFAULT_TYPE, chat_id: int, page: int = 0):
    results = context.user_data.get("flow4_customer_results", [])
    keyword = context.user_data.get("flow4_last_keyword", "")

    if not results:
        return

    max_page = (len(results) - 1) // FLOW4_PAGE_SIZE
    page = max(0, min(page, max_page))
    start_idx = page * FLOW4_PAGE_SIZE
    end_idx = start_idx + FLOW4_PAGE_SIZE
    page_items = results[start_idx:end_idx]

    new_msg_ids = []

    for offset, row in enumerate(page_items):
        nomor_tampil = start_idx + offset + 1
        cname = html.escape(row.get("customer_name") or "-")
        caddr = html.escape(row.get("customer_address") or "-")
        # pkg = html.escape(row.get("package_name") or "-")
        telda = html.escape(row.get("new_telda") or "-")

        msg = (
            f"👤 <b>{nomor_tampil}. {cname}</b>\n"
            f"📍 Alamat: {caddr}\n"
            # f"📦 Paket: {pkg}\n"
            f"🏢 Telda: {telda} | 📌 Sumber: <b>DATA PS NOTARIS</b>"
        )

        sent_msg = await context.bot.send_message(
            chat_id=chat_id,
            text=msg,
            parse_mode="HTML",
        )
        new_msg_ids.append(sent_msg.message_id)

    nav_buttons = []
    pagination_row = []

    if page > 0:
        prev_start = (page - 1) * FLOW4_PAGE_SIZE + 1
        prev_end = page * FLOW4_PAGE_SIZE
        pagination_row.append(
            InlineKeyboardButton(f"⬅️ Sebelumnya ({prev_start}-{prev_end})", callback_data=f"flow4_cust_page_{page - 1}")
        )

    if end_idx < len(results):
        next_count = min(FLOW4_PAGE_SIZE, len(results) - end_idx)
        next_range = f"{end_idx + 1}-{end_idx + next_count}"
        pagination_row.append(
            InlineKeyboardButton(f"➡️ Selanjutnya ({next_range})", callback_data=f"flow4_cust_page_{page + 1}")
        )

    if pagination_row:
        nav_buttons.append(pagination_row)

    nav_buttons.append([InlineKeyboardButton("🔍 Cari Pelanggan Lain", callback_data="flow4_by_customer")])
    nav_buttons.append([InlineKeyboardButton("📋 Menu Data Notaris", callback_data="flow4_back_menu")])
    nav_buttons.append([InlineKeyboardButton("🏠 Menu Utama", callback_data="menu_back_main")])

    total_items = len(results)
    current_shown = min(end_idx, total_items)

    nav_msg = await context.bot.send_message(
        chat_id=chat_id,
        text=(
            f"✅ Menampilkan <b>{start_idx + 1}-{current_shown} dari {total_items}</b> pelanggan PS Notaris "
            f"untuk kata kunci \"<b>{html.escape(keyword)}</b>\":"
        ),
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(nav_buttons),
    )
    new_msg_ids.append(nav_msg.message_id)
    context.user_data["flow4_last_message_ids"] = new_msg_ids


async def handle_flow4_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data["active_flow"] = "flow4"
    context.user_data.pop("flow4_search_mode", None)

    text = (
        "⚖️ <b>DATA NOTARIS</b>\n\n"
        "Silakan pilih jenis pencarian informasi Notaris:"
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


async def handle_flow4_options(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    context.user_data["active_flow"] = "flow4"

    if query.data == "flow4_by_notaris":
        context.user_data["flow4_search_mode"] = "notaris"
        await query.edit_message_text(
            "⚖️ <b>Cari Kantor Notaris</b>\n\n"
            "Masukkan <b>Nama Notaris</b>, <b>Alamat/Jalan</b>, atau <b>Kota/Telda</b> "
            "(contoh: <code>Wahyu</code>, <code>Blimbing</code>, atau <code>Kediri</code>):",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Kembali", callback_data="flow4_back_menu")]]),
        )
    elif query.data == "flow4_by_customer":
        context.user_data["flow4_search_mode"] = "customer"
        await query.edit_message_text(
            "👤 <b>Cari Pelanggan PS Notaris</b>\n\n"
            "Masukkan <b>Nama Pelanggan</b> atau <b>Alamat Pemasangan</b> "
            "(contoh: <code>Kharisma</code> atau <code>Bojonegoro</code>):",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Kembali", callback_data="flow4_back_menu")]]),
        )


async def handle_flow4_back_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await handle_flow4_menu(update, context)


async def handle_flow4_notaris_search(update: Update, context: ContextTypes.DEFAULT_TYPE):
    keyword = (update.message.text or "").strip()
    chat_id = update.effective_chat.id

    if not keyword:
        await update.message.reply_text("⚠️ Kata kunci tidak boleh kosong. Silakan masukkan nama atau alamat notaris:")
        return

    loading_msg = await update.message.reply_text(
        f"🔍 Mencari data notaris: <b>{html.escape(keyword)}</b>...",
        parse_mode="HTML",
    )

    try:
        data = await search_notaris(keyword)
    except Exception as e:
        await loading_msg.edit_text(
            f"❌ Terjadi gangguan saat mengambil data notaris: <code>{html.escape(str(e))}</code>",
            parse_mode="HTML",
            reply_markup=_after_search_keyboard("notaris"),
        )
        return

    results = data.get("results", [])
    if not results:
        await loading_msg.edit_text(
            f"❌ Kantor Notaris dengan kata kunci <b>{html.escape(keyword)}</b> tidak ditemukan.",
            parse_mode="HTML",
            reply_markup=_after_search_keyboard("notaris"),
        )
        return

    try:
        await loading_msg.delete()
    except Exception:
        pass

    context.user_data["flow4_notaris_results"] = results
    context.user_data["flow4_last_keyword"] = keyword

    await _clear_flow4_messages(context, chat_id)
    await send_flow4_notaris_page(context, chat_id=chat_id, page=0)


async def handle_flow4_customer_search(update: Update, context: ContextTypes.DEFAULT_TYPE):
    keyword = (update.message.text or "").strip()
    chat_id = update.effective_chat.id

    if not keyword:
        await update.message.reply_text("⚠️ Kata kunci tidak boleh kosong. Silakan masukkan nama atau alamat pelanggan:")
        return

    loading_msg = await update.message.reply_text(
        f"🔍 Mencari pelanggan PS Notaris: <b>{html.escape(keyword)}</b>...",
        parse_mode="HTML",
    )

    try:
        data = await search_ps_notaris_by_customer(keyword)
    except Exception as e:
        await loading_msg.edit_text(
            f"❌ Terjadi gangguan saat mencari pelanggan notaris: <code>{html.escape(str(e))}</code>",
            parse_mode="HTML",
            reply_markup=_after_search_keyboard("customer"),
        )
        return

    results = data.get("results", [])
    if not results:
        await loading_msg.edit_text(
            "❌ Data pelanggan tidak ditemukan di DATA PS NOTARIS.",
            reply_markup=_after_search_keyboard("customer"),
        )
        return

    try:
        await loading_msg.delete()
    except Exception:
        pass

    context.user_data["flow4_customer_results"] = results
    context.user_data["flow4_last_keyword"] = keyword

    await _clear_flow4_messages(context, chat_id)
    await send_flow4_customer_page(context, chat_id=chat_id, page=0)


async def handle_flow4_pagination(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    chat_id = update.effective_chat.id

    await _clear_flow4_messages(context, chat_id)

    if query.data.startswith("flow4_notaris_page_"):
        page = int(query.data.replace("flow4_notaris_page_", ""))
        await send_flow4_notaris_page(context, chat_id=chat_id, page=page)
    elif query.data.startswith("flow4_cust_page_"):
        page = int(query.data.replace("flow4_cust_page_", ""))
        await send_flow4_customer_page(context, chat_id=chat_id, page=page)