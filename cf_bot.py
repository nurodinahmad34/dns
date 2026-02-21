#!/usr/bin/env python3
import os
# Set timezone sebelum import lainnya
os.environ['TZ'] = 'UTC'

import logging
import json
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, ContextTypes, ConversationHandler, MessageHandler, filters, CallbackQueryHandler
import requests

# File konfigurasi
CONFIG_FILE = 'config.json'

# ========== MANAJEMEN KONFIGURASI ==========
def load_config():
    """Membaca file konfigurasi JSON"""
    if os.path.exists(CONFIG_FILE):
        with open(CONFIG_FILE, 'r') as f:
            return json.load(f)
    return None

def save_config(config):
    """Menyimpan konfigurasi ke file JSON"""
    with open(CONFIG_FILE, 'w') as f:
        json.dump(config, f, indent=4)

# Jika file konfigurasi belum ada, minta input di terminal
config = load_config()
if not config or 'bot_token' not in config:
    print("🔧 Konfigurasi pertama kali. Masukkan data berikut:")
    bot_token = input("BOT_TOKEN: ").strip()
    cf_api_token = input("CF_API_TOKEN: ").strip()
    cf_zone_id = input("CF_ZONE_ID: ").strip()
    allowed_ids = input("ALLOWED_USER_IDS (pisahkan koma, misal: 123456,789012): ").strip()
    allowed_user_ids = [int(x.strip()) for x in allowed_ids.split(',') if x.strip()]
    
    config = {
        'bot_token': bot_token,
        'cf_api_token': cf_api_token,
        'cf_zone_id': cf_zone_id,
        'allowed_user_ids': allowed_user_ids,
        'required_group_id': -1001922430335   # ID grup yang diwajibkan
    }
    save_config(config)
    print("✅ Konfigurasi tersimpan di config.json")

# Ambil nilai dari konfigurasi
BOT_TOKEN = config['bot_token']
CF_API_TOKEN = config['cf_api_token']
CF_ZONE_ID = config['cf_zone_id']
ALLOWED_USER_IDS = config['allowed_user_ids']
REQUIRED_GROUP_ID = config['required_group_id']

# Cloudflare API URL
CF_API_URL = f"https://api.cloudflare.com/client/v4/zones/{CF_ZONE_ID}/dns_records"

# Conversation states
GETTING_NAME, GETTING_IP, CONFIRM_DELETE = range(3)

# Setup logging
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)

# ========== FUNGSI OTORISASI ==========
def is_user_allowed_sync(user_id):
    """Cek apakah user termasuk dalam daftar ALLOWED_USER_IDS (synchronous)"""
    return user_id in ALLOWED_USER_IDS

async def is_user_in_group(user_id, context):
    """Cek apakah user adalah anggota grup REQUIRED_GROUP_ID"""
    try:
        member = await context.bot.get_chat_member(chat_id=REQUIRED_GROUP_ID, user_id=user_id)
        return member.status in ['member', 'administrator', 'creator']
    except Exception as e:
        logging.error(f"Gagal memeriksa keanggotaan grup: {e}")
        return False

async def is_user_authorized(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Gabungan: user diperbolehkan jika ada di ALLOWED_USER_IDS atau anggota grup wajib"""
    user_id = update.effective_user.id
    if is_user_allowed_sync(user_id):
        return True
    return await is_user_in_group(user_id, context)

# ========== FUNGSI CLOUDFLARE ==========
def get_all_records():
    """Ambil semua DNS records"""
    headers = {
        'Authorization': f'Bearer {CF_API_TOKEN}',
        'Content-Type': 'application/json'
    }
    
    try:
        response = requests.get(CF_API_URL, headers=headers)
        result = response.json()
        
        if result.get('success'):
            return result.get('result', [])
        return []
    except Exception as e:
        print(f"Error getting records: {e}")
        return []

def get_existing_records(name, record_type='A'):
    """Cari record dengan nama tertentu"""
    headers = {
        'Authorization': f'Bearer {CF_API_TOKEN}',
        'Content-Type': 'application/json'
    }
    
    params = {
        'name': f'{name}',
        'type': record_type
    }
    
    try:
        response = requests.get(CF_API_URL, headers=headers, params=params)
        result = response.json()
        
        if result.get('success'):
            return result.get('result', [])
        return []
    except Exception as e:
        print(f"Error checking existing records: {e}")
        return []

def create_new_dns_record(name, ip_address):
    """Buat DNS A record baru"""
    headers = {
        'Authorization': f'Bearer {CF_API_TOKEN}',
        'Content-Type': 'application/json'
    }
    
    data = {
        'type': 'A',
        'name': name,
        'content': ip_address,
        'ttl': 1,  # Auto
        'proxied': False  # Proxy disabled
    }
    
    try:
        response = requests.post(CF_API_URL, headers=headers, json=data)
        result = response.json()
        
        if result.get('success'):
            return True, f"✅ Record BARU {name} → {ip_address} berhasil dibuat!"
        else:
            errors = result.get('errors', [])
            error_msg = errors[0].get('message', 'Unknown error') if errors else 'Unknown error'
            return False, error_msg
            
    except Exception as e:
        return False, str(e)

def delete_dns_record(record_id):
    """Hapus DNS record"""
    headers = {
        'Authorization': f'Bearer {CF_API_TOKEN}',
        'Content-Type': 'application/json'
    }
    
    try:
        response = requests.delete(f"{CF_API_URL}/{record_id}", headers=headers)
        result = response.json()
        
        if result.get('success'):
            return True, "✅ Record berhasil dihapus!"
        else:
            errors = result.get('errors', [])
            error_msg = errors[0].get('message', 'Unknown error') if errors else 'Unknown error'
            return False, error_msg
            
    except Exception as e:
        return False, str(e)

def is_valid_ip(ip):
    """Validasi format IP address sederhana"""
    parts = ip.split('.')
    if len(parts) != 4:
        return False
    for part in parts:
        if not part.isdigit() or not 0 <= int(part) <= 255:
            return False
    return True

# ========== HANDLER BOT ==========
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_user_authorized(update, context):
        await update.message.reply_text("❌ Anda tidak diizinkan menggunakan bot ini. Harap bergabung dengan grup terlebih dahulu.")
        return
    
    await update.message.reply_text(
        "🤖 **Cloudflare DNS Bot**\n\n"
        "Perintah yang tersedia:\n"
        "/addrecord - Tambah DNS record A baru\n"
        "/listrecords - Lihat SEMUA DNS records\n" 
        "/deleterecord - Hapus DNS record\n"
        "/help - Bantuan\n\n"
        "Gunakan /listrecords untuk melihat semua record yang ada."
    )

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_user_authorized(update, context):
        await update.message.reply_text("❌ Anda tidak diizinkan menggunakan bot ini.")
        return
    
    help_text = """
📖 **Cara Penggunaan:**

1. **Lihat Semua Records:**
   - /listrecords - Tampilkan SEMUA records (A, CNAME, dll)

2. **Tambah Record Baru:**
   - /addrecord - Hanya untuk buat record BARU
   - Jika nama sudah ada: akan ditolak

3. **Hapus Record:**
   - /deleterecord - Hapus record berdasarkan nama

⚙️ **Konfigurasi Default:**
   - Type: A Record  
   - TTL: Auto
   - Proxy: Disabled (Gray Cloud)
"""
    await update.message.reply_text(help_text)

async def add_record_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_user_authorized(update, context):
        await update.message.reply_text("❌ Anda tidak diizinkan menggunakan bot ini.")
        return ConversationHandler.END
    
    await update.message.reply_text(
        "📝 **Tambah DNS Record A BARU**\n\n"
        "Masukkan nama subdomain:\n"
        "(contoh: `server`, `www`, `api` atau `@` untuk root domain)"
    )
    return GETTING_NAME

async def get_name(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_user_authorized(update, context):
        await update.message.reply_text("❌ Anda tidak diizinkan menggunakan bot ini.")
        return ConversationHandler.END
    
    subdomain_name = update.message.text
    
    # Cek apakah record sudah ada
    existing_records = get_existing_records(subdomain_name, 'A')
    
    if existing_records:
        await update.message.reply_text(
            f"❌ Record {subdomain_name} sudah ada!\n"
            f"Gunakan /deleterecord jika ingin menghapus yang lama.\n\n"
            f"Masukkan nama subdomain BARU:"
        )
        return GETTING_NAME
    
    context.user_data['subdomain_name'] = subdomain_name
    await update.message.reply_text(
        "🔗 Masukkan IP address VPS:\n"
        "(contoh: `103.145.200.55`)"
    )
    return GETTING_IP

async def get_ip_and_create(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_user_authorized(update, context):
        await update.message.reply_text("❌ Anda tidak diizinkan menggunakan bot ini.")
        return ConversationHandler.END
    
    ip_address = update.message.text
    subdomain_name = context.user_data['subdomain_name']
    
    # Validasi IP address
    if not is_valid_ip(ip_address):
        await update.message.reply_text("❌ Format IP address tidak valid!")
        return ConversationHandler.END
    
    await update.message.reply_text(
        f"🔄 Membuat record baru...\n\n"
        f"📛 Name: {subdomain_name}\n"
        f"📍 IP: {ip_address}"
    )
    
    # Buat record baru
    success, message = create_new_dns_record(subdomain_name, ip_address)
    
    if success:
        await update.message.reply_text(f"✅ {message}")
    else:
        await update.message.reply_text(f"❌ Gagal: {message}")
    
    return ConversationHandler.END

async def list_records(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_user_authorized(update, context):
        await update.message.reply_text("❌ Anda tidak diizinkan menggunakan bot ini.")
        return
    
    records = get_all_records()
    
    if not records:
        await update.message.reply_text("❌ Gagal mengambil data records")
        return
    
    # Group records by type
    a_records = [r for r in records if r.get('type') == 'A']
    cname_records = [r for r in records if r.get('type') == 'CNAME']
    other_records = [r for r in records if r.get('type') not in ['A', 'CNAME']]
    
    message = "📋 **SEMUA DNS RECORDS:**\n\n"
    
    # A Records
    message += "🔹 **A RECORDS:**\n"
    if a_records:
        for record in a_records:
            name = record.get('name', '')
            content = record.get('content', '')
            proxied = "🟠" if record.get('proxied') else "⚫"
            message += f"• {name} → {content} {proxied}\n"
    else:
        message += "• (Tidak ada A records)\n"
    
    # CNAME Records  
    message += "\n🔹 **CNAME RECORDS:**\n"
    if cname_records:
        for record in cname_records[:5]:
            name = record.get('name', '')
            content = record.get('content', '')
            proxied = "🟠" if record.get('proxied') else "⚫"
            message += f"• {name} → {content} {proxied}\n"
        if len(cname_records) > 5:
            message += f"• ... dan {len(cname_records) - 5} lainnya\n"
    else:
        message += "• (Tidak ada CNAME records)\n"
    
    # Other Records
    message += "\n🔹 **RECORD LAINNYA:**\n"
    if other_records:
        for record in other_records[:3]:
            name = record.get('name', '')
            record_type = record.get('type', '')
            content = record.get('content', '')
            message += f"• {name} ({record_type}) → {content}\n"
        if len(other_records) > 3:
            message += f"• ... dan {len(other_records) - 3} lainnya\n"
    else:
        message += "• (Tidak ada record lainnya)\n"
    
    message += f"\n📊 Total: {len(records)} records"
    
    await update.message.reply_text(message)

async def delete_record_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_user_authorized(update, context):
        await update.message.reply_text("❌ Anda tidak diizinkan menggunakan bot ini.")
        return ConversationHandler.END
    
    # Tampilkan A records saja untuk dipilih
    records = get_all_records()
    a_records = [r for r in records if r.get('type') == 'A']
    
    if not a_records:
        await update.message.reply_text("❌ Tidak ada A records yang bisa dihapus.")
        return ConversationHandler.END
    
    # Buat keyboard inline
    keyboard = []
    for record in a_records:
        name = record.get('name', '')
        content = record.get('content', '')
        record_id = record.get('id', '')
        button_text = f"{name} → {content}"
        keyboard.append([InlineKeyboardButton(button_text, callback_data=record_id)])
    
    keyboard.append([InlineKeyboardButton("❌ Batal", callback_data="cancel")])
    
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    await update.message.reply_text(
        "🗑️ **Pilih record yang ingin dihapus:**",
        reply_markup=reply_markup
    )
    
    return CONFIRM_DELETE

async def handle_delete_selection(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    if not await is_user_authorized(update, context):
        await query.edit_message_text("❌ Anda tidak diizinkan menggunakan bot ini.")
        return ConversationHandler.END
    
    if query.data == "cancel":
        await query.edit_message_text("❌ Penghapusan dibatalkan.")
        return ConversationHandler.END
    
    # Dapatkan record info
    record_id = query.data
    records = get_all_records()
    record_to_delete = next((r for r in records if r.get('id') == record_id), None)
    
    if not record_to_delete:
        await query.edit_message_text("❌ Record tidak ditemukan.")
        return ConversationHandler.END
    
    name = record_to_delete.get('name', '')
    content = record_to_delete.get('content', '')
    
    # Konfirmasi penghapusan
    keyboard = [
        [
            InlineKeyboardButton("✅ Ya, Hapus", callback_data=f"confirm_delete_{record_id}"),
            InlineKeyboardButton("❌ Batal", callback_data="cancel")
        ]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    await query.edit_message_text(
        f"⚠️ **Konfirmasi Penghapusan**\n\n"
        f"Apakah Anda yakin ingin menghapus record:\n"
        f"📛 **{name}** → **{content}**\n\n"
        f"Tindakan ini tidak dapat dibatalkan!",
        reply_markup=reply_markup
    )
    
    return CONFIRM_DELETE

async def confirm_delete(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    if not await is_user_authorized(update, context):
        await query.edit_message_text("❌ Anda tidak diizinkan menggunakan bot ini.")
        return ConversationHandler.END
    
    if query.data == "cancel":
        await query.edit_message_text("❌ Penghapusan dibatalkan.")
        return ConversationHandler.END
    
    # Ekstrak record_id dari callback_data
    record_id = query.data.replace("confirm_delete_", "")
    
    # Hapus record
    success, message = delete_dns_record(record_id)
    
    if success:
        await query.edit_message_text(f"✅ {message}")
    else:
        await query.edit_message_text(f"❌ Gagal menghapus: {message}")
    
    return ConversationHandler.END

async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # Perintah cancel tetap bisa dijalankan tanpa otorisasi (untuk keluar dari dialog)
    await update.message.reply_text("❌ Dibatalkan.")
    return ConversationHandler.END

def main():
    # Set timezone
    os.environ['TZ'] = 'UTC'
    
    # Create application
    application = Application.builder().token(BOT_TOKEN).build()
    
    # Conversation handler for adding record
    add_conv_handler = ConversationHandler(
        entry_points=[CommandHandler('addrecord', add_record_start)],
        states={
            GETTING_NAME: [MessageHandler(filters.TEXT & ~filters.COMMAND, get_name)],
            GETTING_IP: [MessageHandler(filters.TEXT & ~filters.COMMAND, get_ip_and_create)]
        },
        fallbacks=[CommandHandler('cancel', cancel)]
    )
    
    # Conversation handler for deleting record
    delete_conv_handler = ConversationHandler(
        entry_points=[CommandHandler('deleterecord', delete_record_start)],
        states={
            CONFIRM_DELETE: [
                CallbackQueryHandler(handle_delete_selection, pattern="^(?!confirm_delete_).*$"),
                CallbackQueryHandler(confirm_delete, pattern="^confirm_delete_")
            ]
        },
        fallbacks=[CommandHandler('cancel', cancel)]
    )
    
    # Add handlers
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(CommandHandler("listrecords", list_records))
    application.add_handler(add_conv_handler)
    application.add_handler(delete_conv_handler)
    application.add_handler(CallbackQueryHandler(cancel, pattern="^cancel$"))
    
    # Start bot
    print("🤖 Bot started! Press Ctrl+C to stop.")
    application.run_polling()

if __name__ == '__main__':
    main()
