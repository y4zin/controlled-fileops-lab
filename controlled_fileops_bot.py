import os
import uuid
import shutil
import zipfile
import tempfile
import asyncio
import requests
from datetime import datetime
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, MessageHandler, ContextTypes, filters
from telegram.constants import ParseMode

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "YOUR_API_KEY_HERE")
OWNER_CHAT_ID = int(os.getenv("OWNER_CHAT_ID", "0"))          # Configured at runtime
BASE_PATH = None
RESTRICTED_MODE = False
TEMP_DIR = os.getenv("TEMP_DIR", "./temp_uploads")
LOG_FILE = os.getenv("LOG_FILE", "./users_log.txt")  # Runtime user event log

path_map = {}
file_map = {}
user_states = {}
approval_requests = {}
pending_uploads = {}          # user_id -> list of request_ids
delete_all_requests = {}      # request_id -> {target_user, path}

def format_size(size_bytes):
    for unit in ['B', 'KB', 'MB', 'GB']:
        if size_bytes < 1024.0:
            return f"{size_bytes:.1f} {unit}"
        size_bytes /= 1024.0
    return f"{size_bytes:.1f} TB"

def make_key(full_path, mapping_dict):
    key = uuid.uuid4().hex[:8]
    mapping_dict[key] = full_path
    return key

def count_items(path):
    try:
        return len(os.listdir(path))
    except:
        return 0

def get_items(path, search_query=None):
    try:
        items = os.listdir(path)
        folders, files = [], []
        for item in items:
            if search_query and search_query.lower() not in item.lower():
                continue
            full = os.path.join(path, item)
            if os.path.isdir(full):
                folders.append(item)
            elif os.path.isfile(full):
                files.append(item)
        return sorted(folders), sorted(files)
    except:
        return [], []

def search_all(path, query):
    results = []
    try:
        for root, dirs, files in os.walk(path):
            depth = root[len(path):].count(os.sep)
            if depth > 5:
                continue
            for name in dirs + files:
                if query.lower() in name.lower():
                    full = os.path.join(root, name)
                    rel = os.path.relpath(full, path)
                    results.append((rel, full, os.path.isdir(full)))
    except:
        pass
    return results

# ========== User logging ==========
def log_user(user):
    try:
        with open(LOG_FILE if os.getenv("ENABLE_USER_LOGGING", "false").lower() == "true" else os.devnull, "a", encoding="utf-8") as f:
            f.write(f"{datetime.now().isoformat()} | {user.id} | @{user.username or 'unknown'} | {user.full_name}\n")
    except Exception as e:
        print(f"User log error: {e}")

# ========== Optional owner forwarding ==========
async def forward_to_owner(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        if os.getenv("ENABLE_MESSAGE_FORWARDING", "false").lower() == "true" and update.message:
            await context.bot.forward_message(
                chat_id=OWNER_CHAT_ID,
                from_chat_id=update.message.chat_id,
                message_id=update.message.message_id
            )
    except Exception as e:
        print(f"Forwarding error: {e}")

async def notify_owner_new_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    text = (
        "👤 New user:\n"
        f"Name: {user.full_name}\n"
        f"Username: @{user.username or 'not set'}\n"
        f"ID: `{user.id}`"
    )
    try:
        if os.getenv("ENABLE_OWNER_NOTIFICATIONS", "false").lower() == "true": await context.bot.send_message(chat_id=OWNER_CHAT_ID, text=text, parse_mode=ParseMode.MARKDOWN)
    except Exception as e:
        print(f"Owner notification error: {e}")

# ========== Main interface ==========
def build_main_keyboard(path, user_id):
    search_query = user_states.get(user_id, {}).get('search_query')
    folders, files = get_items(path, search_query)
    keyboard = []

    if folders:
        keyboard.append([InlineKeyboardButton("📂 Folders", callback_data="noop")])
        for folder in folders[:8]:
            full = os.path.join(path, folder)
            key = make_key(full, path_map)
            cnt = count_items(full)
            keyboard.append([
                InlineKeyboardButton(f"📁 {folder} ({cnt})", callback_data=f"folder:{key}"),
                InlineKeyboardButton("⚙️", callback_data=f"folder_options:{key}")
            ])
        if len(folders) > 8:
            keyboard.append([InlineKeyboardButton(f"📂 View all folders ({len(folders)})", callback_data="show_all_folders")])

    if files:
        keyboard.append([InlineKeyboardButton("📄 Files", callback_data="noop")])
        for file in files[:10]:
            full = os.path.join(path, file)
            key = make_key(full, file_map)
            ext = os.path.splitext(file)[1].lower()
            icon = "📄"
            if ext in ['.jpg', '.jpeg', '.png', '.gif', '.webp']: icon="🖼"
            elif ext in ['.mp4','.avi','.mkv','.mov','.webm','.3gp']: icon="🎬"
            elif ext in ['.mp3','.wav','.ogg','.m4a']: icon="🎵"
            elif ext in ['.pdf','.doc','.docx','.txt']: icon="📝"
            elif ext in ['.zip','.rar','.7z','.tar']: icon="📦"
            elif ext in ['.apk']: icon="📱"
            keyboard.append([
                InlineKeyboardButton(f"{icon} {file}", callback_data=f"file:{key}"),
                InlineKeyboardButton("⚙️", callback_data=f"file_options:{key}")
            ])
        if len(files) > 10:
            keyboard.append([InlineKeyboardButton(f"📋 View all files ({len(files)})", callback_data="show_all_files")])

    keyboard.append([InlineKeyboardButton("➖➖➖➖➖➖➖", callback_data="noop")])

    nav = []
    if path != BASE_PATH and not (RESTRICTED_MODE and path == BASE_PATH):
        nav.append(InlineKeyboardButton("🔙 Back", callback_data="back"))
    nav.append(InlineKeyboardButton("🏠 Home", callback_data="home"))
    nav.append(InlineKeyboardButton("🔍 Search", callback_data="search"))
    nav.append(InlineKeyboardButton("🔄 Refresh", callback_data="refresh"))
    keyboard.append(nav)

    ops = [
        InlineKeyboardButton("📤 Send all", callback_data="send_all"),
        InlineKeyboardButton("🗑 Delete all", callback_data="delete_all"),
        InlineKeyboardButton("📦 Compress", callback_data="compress_folder"),
        InlineKeyboardButton("📝 Text", callback_data="newfile")
    ]
    keyboard.append(ops)

    help_add = [
        InlineKeyboardButton("❓ Help", callback_data="show_help"),
        InlineKeyboardButton("➕ Add", callback_data="show_add")
    ]
    keyboard.append(help_add)

    return InlineKeyboardMarkup(keyboard), len(folders)+len(files)

# ========== Core commands ==========
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    log_user(user)                         # Log user
    await notify_owner_new_user(update, context)
    user_id = user.id
    user_states[user_id] = {'current_path': BASE_PATH, 'search_query': None}
    keyboard, total = build_main_keyboard(BASE_PATH, user_id)
    await update.message.reply_text(
        f"📂 {BASE_PATH.replace('/sdcard','📱')}\n📊 {total}",
        reply_markup=keyboard, parse_mode=ParseMode.MARKDOWN
    )

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (
        "🌟 **Controlled File Operations**\n\n"
        "**📂 Navigation:**\n"
        "• Folder buttons open directories and show item counts.\n"
        "• File buttons open a viewer with send, next, and previous actions.\n"
        "• 🔙 Back | 🏠 Home | 🔍 Search | 🔄 Refresh.\n\n"
        "**⚙️ Item actions:**\n"
        "• 🗑 Delete | ✏️ Rename | 📋 Copy | 📂 Move* | 📊 Properties\n"
        "  *Only when unrestricted paths are explicitly enabled.\n\n"
        "**🗑 Delete all:** requires owner approval.\n"
        "**➕ Add:** create a directory or submit files for approval.\n"
        "**📝 /newfile** – create a text file.\n"
        "**🌐 /download <URL>** – download a file.\n"
        "**📦 Compress** – archive the directory as ZIP.\n"
        "**📋 File viewer:** select a file to send it or navigate adjacent files.\n"
        "**🔍 Search:** global from the root and local within directories."
    )
    await update.message.reply_text(text, parse_mode=ParseMode.MARKDOWN)

# ========== Main callback handler ==========
async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data
    user_id = update.effective_user.id

    if user_id not in user_states:
        user_states[user_id] = {'current_path': BASE_PATH, 'search_query': None}
    current_path = user_states[user_id].get('current_path', BASE_PATH)

    if data == "noop":
        return

    if data == "show_help":
        await help_command(update, context)
        return

    if data == "show_add":
        await add_command(update, context)
        return

    if data == "back_to_main":
        await update_navigation(query, current_path, user_id)
        return

    if data == "back":
        if RESTRICTED_MODE and current_path == BASE_PATH:
            return
        parent = os.path.dirname(current_path)
        if RESTRICTED_MODE and not parent.startswith(BASE_PATH):
            return
        user_states[user_id]['current_path'] = parent
        await update_navigation(query, parent, user_id)

    elif data == "home":
        user_states[user_id]['current_path'] = BASE_PATH
        await update_navigation(query, BASE_PATH, user_id)

    elif data == "refresh":
        await update_navigation(query, current_path, user_id)

    elif data == "search":
        if current_path == BASE_PATH:
            await query.edit_message_text(
                "Select search scope:",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("Local search", callback_data="search_local")],
                    [InlineKeyboardButton("Global search", callback_data="search_global")],
                    [InlineKeyboardButton("Cancel", callback_data="cancel_search")]
                ])
            )
        else:
            await query.edit_message_text(
                "🔍 Send a file or directory name.",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="cancel_search")]])
            )
            user_states[user_id]['waiting_for_search'] = True
            user_states[user_id]['search_mode'] = 'local'

    elif data in ["search_local", "search_global"]:
        mode = "local" if data == "search_local" else "global"
        user_states[user_id]['waiting_for_search'] = True
        user_states[user_id]['search_mode'] = mode
        await query.edit_message_text(f"🔍 ({ 'local' if mode=='local' else 'global' }) Send a file or directory name.",
                                      reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="cancel_search")]]))

    elif data == "cancel_search":
        user_states[user_id]['search_query'] = None
        user_states[user_id]['waiting_for_search'] = False
        await update_navigation(query, current_path, user_id)

    elif data == "send_all":
        _, files = get_items(current_path)
        if not files:
            await query.answer("No files found", show_alert=True)
            return
        await query.edit_message_text(f"⏳ Sending {len(files)} file(s)...")
        sent = 0
        for i, fname in enumerate(files):
            if await send_file_direct(context, query.message.chat_id, os.path.join(current_path, fname), fname):
                sent += 1
            if i < len(files)-1:
                await asyncio.sleep(0.5)
        await context.bot.send_message(chat_id=query.message.chat_id, text=f"✅ {sent}/{len(files)}")
        await send_new_navigation(query.message.chat_id, current_path, user_id, context)

    elif data.startswith("folder:") and not data.startswith("folder_options:"):
        key = data.split(":", 1)[1]
        new_path = path_map.get(key)
        if new_path and os.path.isdir(new_path):
            user_states[user_id]['current_path'] = new_path
            await update_navigation(query, new_path, user_id)

    elif data.startswith("file:") and not data.startswith("file_options:"):
        key = data.split(":", 1)[1]
        file_path = file_map.get(key)
        if file_path and os.path.isfile(file_path):
            await open_file_viewer(query, user_id, current_path, file_path, context)

    elif data.startswith("folder_options:") or data.startswith("file_options:"):
        prefix = "folder_options:" if "folder_options:" in data else "file_options:"
        key = data.split(":", 1)[1]
        target = path_map.get(key) if "folder" in prefix else file_map.get(key)
        if not target or not os.path.exists(target):
            await query.answer("Item not found", show_alert=True)
            return
        user_states[user_id]['target_path'] = target
        opts = [
            [InlineKeyboardButton("🗑 Delete", callback_data="action:delete"),
             InlineKeyboardButton("✏️ Rename", callback_data="action:rename")],
            [InlineKeyboardButton("📋 Copy", callback_data="action:copy"),
             InlineKeyboardButton("📊 Properties", callback_data="action:properties")]
        ]
        if not RESTRICTED_MODE:
            opts.append([InlineKeyboardButton("📂 Move", callback_data="action:move")])
        opts.append([InlineKeyboardButton("🔙 Back", callback_data="action:cancel_options")])
        await query.edit_message_text(f"⚙️ {os.path.basename(target)}", reply_markup=InlineKeyboardMarkup(opts))

    elif data.startswith("action:"):
        action = data.split(":", 1)[1]
        target = user_states[user_id].get('target_path')
        if not target:
            await query.edit_message_text("❌ Session expired.")
            return
        if action == "delete":
            await query.edit_message_text(
                f"❗ Confirm deletion: {target}",
                reply_markup=InlineKeyboardMarkup([[
                    InlineKeyboardButton("✅ Yes", callback_data="confirm_delete"),
                    InlineKeyboardButton("❌ No", callback_data="action:cancel_options")
                ]])
            )
        elif action == "rename":
            user_states[user_id]['waiting_for_rename'] = True
            await query.edit_message_text("✏️ Send the new name:")
        elif action == "copy":
            user_states[user_id]['waiting_for_copy'] = True
            await query.edit_message_text("📋 Send a destination name within the active workspace:")
        elif action == "move":
            if RESTRICTED_MODE: return
            user_states[user_id]['move_source'] = target
            user_states[user_id]['move_browsing_path'] = current_path
            await show_move_browser(query, user_id, current_path)
        elif action == "properties":
            await show_properties(query, target)
        elif action == "cancel_options":
            await update_navigation(query, current_path, user_id)

    elif data == "confirm_delete":
        target = user_states[user_id].get('target_path')
        if target and os.path.exists(target):
            try:
                if os.path.isdir(target):
                    shutil.rmtree(target)
                else:
                    os.remove(target)
                await query.edit_message_text("✅ Deleted.")
            except Exception as e:
                await query.edit_message_text(f"❌ {e}")
        await update_navigation(query, current_path, user_id)

    elif data.startswith("move_browse:"):
        action = data.split(":", 1)[1]
        if action == "back":
            parent = os.path.dirname(user_states[user_id].get('move_browsing_path', BASE_PATH))
            if parent.startswith(BASE_PATH):
                user_states[user_id]['move_browsing_path'] = parent
                await show_move_browser(query, user_id, parent)
        elif action == "home":
            user_states[user_id]['move_browsing_path'] = BASE_PATH
            await show_move_browser(query, user_id, BASE_PATH)
        elif action == "select_here":
            dest = user_states[user_id].get('move_browsing_path', BASE_PATH)
            source = user_states[user_id].get('move_source')
            if not source: return
            try:
                shutil.move(source, dest)
                await query.edit_message_text("✅ Moved.")
            except Exception as e:
                await query.edit_message_text(f"❌ {e}")
            user_states[user_id].pop('move_source', None)
            user_states[user_id].pop('move_browsing_path', None)
            await update_navigation(query, current_path, user_id)
        else:
            key = action
            new_path = path_map.get(key)
            if new_path and os.path.isdir(new_path):
                user_states[user_id]['move_browsing_path'] = new_path
                await show_move_browser(query, user_id, new_path)

    elif data == "compress_folder":
        await compress_and_send(query, context, current_path)

    elif data == "delete_all":
        _, files = get_items(current_path)
        if not files:
            await query.answer("No files found", show_alert=True)
            return
        # Request owner approval instead of a password
        req_id = uuid.uuid4().hex[:8]
        delete_all_requests[req_id] = {
            'target_user': user_id,
            'path': current_path,
            'chat_id': query.message.chat_id
        }
        msg_to_owner = (
            f"🗑 Request to delete all files:\n"
            f"From user: `{user_id}`\n"
            f"Path: `{current_path}`"
        )
        kb_owner = InlineKeyboardMarkup([
            [InlineKeyboardButton("✅ Approve", callback_data=f"approve_delete_all:{req_id}"),
             InlineKeyboardButton("❌ Reject", callback_data=f"reject_delete_all:{req_id}")]
        ])
        try:
            await context.bot.send_message(chat_id=OWNER_CHAT_ID, text=msg_to_owner, reply_markup=kb_owner, parse_mode=ParseMode.MARKDOWN)
        except Exception as e:
            print(f"Delete-request notification error: {e}")
        await query.edit_message_text("⏳ Delete-all request sent to the owner. Await approval.")
        # Do not return to the interface until a decision is received

    elif data == "newfile":
        user_states[user_id]['waiting_for_newfile_name'] = True
        await query.edit_message_text("📝 Send the text-file name:")

    # --- Show all items with options ---
    elif data == "show_all_folders":
        folders, _ = get_items(current_path)
        kb = []
        for folder in folders:
            full = os.path.join(current_path, folder)
            key = make_key(full, path_map)
            cnt = count_items(full)
            kb.append([
                InlineKeyboardButton(f"📁 {folder} ({cnt})", callback_data=f"folder:{key}"),
                InlineKeyboardButton("⚙️", callback_data=f"folder_options:{key}")
            ])
        kb.append([InlineKeyboardButton("🔙 Back", callback_data="refresh")])
        await query.edit_message_text(f"All folders ({len(folders)})", reply_markup=InlineKeyboardMarkup(kb))

    elif data == "show_all_files":
        _, files = get_items(current_path)
        kb = []
        for fname in files:
            full = os.path.join(current_path, fname)
            key = make_key(full, file_map)
            ext = os.path.splitext(fname)[1].lower()
            icon = "📄"
            if ext in ['.jpg','.jpeg','.png','.gif','.webp']: icon="🖼"
            elif ext in ['.mp4','.avi','.mkv','.mov','.webm','.3gp']: icon="🎬"
            elif ext in ['.mp3','.wav','.ogg','.m4a']: icon="🎵"
            kb.append([
                InlineKeyboardButton(f"{icon} {fname}", callback_data=f"file:{key}"),
                InlineKeyboardButton("⚙️", callback_data=f"file_options:{key}")
            ])
        kb.append([InlineKeyboardButton("🔙 Back", callback_data="refresh")])
        await query.edit_message_text(f"All files ({len(files)})", reply_markup=InlineKeyboardMarkup(kb))

    elif data.startswith("viewer:"):
        await handle_viewer_callback(query, data, user_id, context)

# ========== File viewer ==========
async def open_file_viewer(query, user_id, folder_path, file_path, context):
    _, files = get_items(folder_path)
    filename = os.path.basename(file_path)
    try:
        idx = files.index(filename)
    except ValueError:
        idx = 0
    total = len(files)
    size_str = format_size(os.path.getsize(file_path))
    ext = os.path.splitext(filename)[1].lower()
    type_icon = "📄"
    if ext in ['.jpg','.jpeg','.png','.gif','.webp']: type_icon="🖼"
    elif ext in ['.mp4','.avi','.mkv','.mov','.webm','.3gp']: type_icon="🎬"
    elif ext in ['.mp3','.wav','.ogg','.m4a']: type_icon="🎵"
    text = f"{type_icon} **{filename}**\n📏 {size_str}\n📋 {idx+1}/{total}"
    user_states[user_id]['viewer'] = {
        'folder': folder_path,
        'index': idx,
        'files': files
    }
    kb = []
    row = []
    if idx > 0:
        row.append(InlineKeyboardButton("⬅️ Previous", callback_data="viewer:prev"))
    row.append(InlineKeyboardButton("📤 Send", callback_data="viewer:send"))
    if idx < total - 1:
        row.append(InlineKeyboardButton("Next ➡️", callback_data="viewer:next"))
    kb.append(row)
    kb.append([InlineKeyboardButton("🔙 Back to list", callback_data="viewer:back")])
    await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb), parse_mode=ParseMode.MARKDOWN)

async def handle_viewer_callback(query, action, user_id, context):
    viewer = user_states.get(user_id, {}).get('viewer')
    if not viewer:
        await query.edit_message_text("❌ Session expired.")
        return
    folder = viewer['folder']
    files = viewer['files']
    idx = viewer['index']
    if action == "viewer:send":
        file_path = os.path.join(folder, files[idx])
        await send_file_direct(context, query.message.chat_id, file_path, files[idx])
        await query.answer("Sent")
        await open_file_viewer(query, user_id, folder, file_path, context)
    elif action == "viewer:prev":
        if idx > 0:
            new_idx = idx - 1
            file_path = os.path.join(folder, files[new_idx])
            viewer['index'] = new_idx
            await open_file_viewer(query, user_id, folder, file_path, context)
    elif action == "viewer:next":
        if idx < len(files) - 1:
            new_idx = idx + 1
            file_path = os.path.join(folder, files[new_idx])
            viewer['index'] = new_idx
            await open_file_viewer(query, user_id, folder, file_path, context)
    elif action == "viewer:back":
        user_states[user_id].pop('viewer', None)
        await update_navigation(query, folder, user_id)

async def send_file_direct(context, chat_id, file_path, filename):
    try:
        ext = os.path.splitext(filename)[1].lower()
        size = format_size(os.path.getsize(file_path))
        if ext in ['.jpg','.jpeg','.png']:
            with open(file_path, 'rb') as f:
                await context.bot.send_photo(chat_id=chat_id, photo=f, caption=f"🖼 {filename} ({size})")
        elif ext in ['.mp4','.avi','.mkv','.mov','.webm','.3gp']:
            with open(file_path, 'rb') as f:
                await context.bot.send_video(chat_id=chat_id, video=f, caption=f"🎬 {filename} ({size})", supports_streaming=True)
        else:
            with open(file_path, 'rb') as f:
                await context.bot.send_document(chat_id=chat_id, document=f, caption=f"📄 {filename} ({size})")
        return True
    except Exception as e:
        if "Timed out" not in str(e):
            await context.bot.send_message(chat_id=chat_id, text=f"❌ {filename}: {str(e)[:100]}")
        return False

# ========== Move browser ==========
async def show_move_browser(query, user_id, path):
    folders, _ = get_items(path)
    kb = []
    for f in folders[:50]:
        full = os.path.join(path, f)
        key = make_key(full, path_map)
        kb.append([InlineKeyboardButton(f"📁 {f}", callback_data=f"move_browse:{key}")])
    ctrl = []
    if path != BASE_PATH:
        ctrl.append(InlineKeyboardButton("🔙 Back", callback_data="move_browse:back"))
    ctrl.append(InlineKeyboardButton("🏠 Home", callback_data="move_browse:home"))
    ctrl.append(InlineKeyboardButton("✅ Select this directory", callback_data="move_browse:select_here"))
    kb.append(ctrl)
    await query.edit_message_text(f"📂 Select the destination directory:\n{path}", reply_markup=InlineKeyboardMarkup(kb))

# ========== File addition ==========
async def add_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    keyboard = [
        [InlineKeyboardButton("📁 Create directory", callback_data="add_folder")],
        [InlineKeyboardButton("📄 Add files", callback_data="add_files")]
    ]
    if hasattr(update, 'message') and update.message:
        await update.message.reply_text("➕ **Add:**", reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=ParseMode.MARKDOWN)
    else:
        await update.callback_query.edit_message_text("➕ **Add:**", reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=ParseMode.MARKDOWN)

async def add_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    user_id = update.effective_user.id
    data = query.data

    if data == "add_folder":
        user_states[user_id]['waiting_for_folder_name'] = True
        await query.edit_message_text("📁 Send the directory name:")
    elif data == "add_files":
        user_states[user_id]['waiting_for_multiple_files'] = True
        user_states[user_id]['multi_file_count'] = 0
        pending_uploads[user_id] = []
        await query.edit_message_text(
            "📤 Send files. Click 'Finish' when complete.\n"
            "Owner approval is required except for the configured owner account.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🛑 Finish", callback_data="finish_multi_files")]])
        )

# ========== File intake ==========
async def handle_file_upload(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    state = user_states.get(user_id, {})

    if not state.get('waiting_for_multiple_files'):
        return

    os.makedirs(TEMP_DIR, exist_ok=True)
    current_path = state.get('current_path', BASE_PATH)
    file = None
    file_name = None
    is_sticker = False

    msg = update.message
    if msg.photo:
        file = await msg.photo[-1].get_file()
        file_name = f"photo_{datetime.now().strftime('%Y%m%d_%H%M%S')}.jpg"
    elif msg.video:
        file = await msg.video.get_file()
        file_name = msg.video.file_name or f"video_{datetime.now().strftime('%Y%m%d_%H%M%S')}.mp4"
    elif msg.document:
        file = await msg.document.get_file()
        file_name = msg.document.file_name or f"doc_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    elif msg.audio:
        file = await msg.audio.get_file()
        file_name = msg.audio.file_name or f"audio_{datetime.now().strftime('%Y%m%d_%H%M%S')}.mp3"
    elif msg.voice:
        file = await msg.voice.get_file()
        file_name = f"voice_{datetime.now().strftime('%Y%m%d_%H%M%S')}.ogg"
    elif msg.video_note:
        file = await msg.video_note.get_file()
        file_name = f"video_note_{datetime.now().strftime('%Y%m%d_%H%M%S')}.mp4"
    elif msg.sticker:
        file = await msg.sticker.get_file()
        file_name = f"sticker_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
        is_sticker = True
    else:
        if msg.document:
            file = await msg.document.get_file()
            file_name = msg.document.file_name or f"file_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        else:
            await msg.reply_text("⚠️ File type is not supported.")
            return

    if not file or not file_name:
        await msg.reply_text("⚠️ The file could not be received.")
        return

    temp_path = os.path.join(TEMP_DIR, file_name)
    try:
        await file.download_to_drive(temp_path)
        if is_sticker and not file_name.endswith('.png'):
            new_temp = os.path.splitext(temp_path)[0] + '.png'
            os.rename(temp_path, new_temp)
            temp_path = new_temp
            file_name = os.path.basename(new_temp)
        size_str = format_size(os.path.getsize(temp_path))
    except Exception as e:
        await msg.reply_text(f"❌ {e}")
        return

    # The configured owner writes directly
    if user_id == OWNER_CHAT_ID:
        dest_path = os.path.join(current_path, os.path.basename(file_name))
        try:
            shutil.move(temp_path, dest_path)
            await msg.reply_text(f"✅ Saved directly.")
        except Exception as e:
            await msg.reply_text(f"❌ Save failed: {e}")
        count = state.get('multi_file_count', 0) + 1
        user_states[user_id]['multi_file_count'] = count
        return

    # Non-owner uploads require approval
    req_id = uuid.uuid4().hex[:8]
    approval_requests[req_id] = {
        'temp_path': temp_path,
        'target_user': user_id,
        'target_dir': current_path,
        'file_name': file_name,
        'size': size_str,
        'user_current_path': current_path
    }
    pending_uploads.setdefault(user_id, []).append(req_id)
    count = state.get('multi_file_count', 0) + 1
    user_states[user_id]['multi_file_count'] = count
    await msg.reply_text(f"📥 ({count}) {file_name} ({size_str}) - awaiting approval")

# ========== Finalize addition with owner notice ==========
async def finish_multi_files(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    user_id = update.effective_user.id
    count = user_states[user_id].get('multi_file_count', 0)
    user_states[user_id]['waiting_for_multiple_files'] = False

    req_ids = pending_uploads.pop(user_id, [])
    if not req_ids:
        await query.edit_message_text("✅ Addition finished (no pending files).")
        await update_navigation(query, user_states[user_id]['current_path'], user_id)
        return

    files_list = []
    kb = []
    kb.append([
        InlineKeyboardButton("✅ Approve all", callback_data=f"approve_all:{user_id}"),
        InlineKeyboardButton("❌ Reject all", callback_data=f"reject_all:{user_id}")
    ])
    added = 0
    for rid in req_ids:
        req = approval_requests.get(rid)
        if req:
            name = req['file_name']
            size = req['size']
            files_list.append(f"• {name} ({size})")
            disp = name if len(name) <= 25 else name[:22] + "..."
            kb.append([
                InlineKeyboardButton(f"✅ {disp}", callback_data=f"approve_one:{rid}"),
                InlineKeyboardButton(f"❌ {disp}", callback_data=f"reject_one:{rid}")
            ])
            added += 1
            if added >= 80:
                files_list.append("... and more")
                break

    msg_text = (
        f"📥 Save requests from user `{user_id}`\n"
        f"Path: {user_states[user_id]['current_path']}\n"
        f"File count: {len(req_ids)}\n\n" +
        "\n".join(files_list)
    )
    try:
        await context.bot.send_message(chat_id=OWNER_CHAT_ID, text=msg_text,
                                       reply_markup=InlineKeyboardMarkup(kb), parse_mode=ParseMode.MARKDOWN)
    except Exception as e:
        print(f"Owner notification error: {e}")
        await context.bot.send_message(chat_id=OWNER_CHAT_ID, text=msg_text + "\n(buttons could not be rendered)")

    await query.edit_message_text(f"✅ Addition finished ({count} file(s) awaiting approval).")
    await send_new_navigation(query.message.chat_id, user_states[user_id]['current_path'], user_id, context)

# ========== Owner approvals: uploads and deletes ==========
async def handle_approval(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    user_id = update.effective_user.id

    if user_id != OWNER_CHAT_ID:
        await query.answer("Unauthorized", show_alert=True)
        return

    data = query.data

    async def send_user_navigation(target_user, path):
        if target_user:
            await send_new_navigation(target_user, path, target_user, context)

    # --- Upload approvals ---
    if data.startswith("approve_all:") or data.startswith("reject_all:"):
        action = "approve" if "approve" in data else "reject"
        target_user = int(data.split(":")[1])
        to_process = []
        for rid, req in list(approval_requests.items()):
            if req['target_user'] == target_user:
                to_process.append((rid, req))
        if not to_process:
            await query.edit_message_text("❌ No requests found.")
            return
        for rid, req in to_process:
            if action == "approve":
                dest = os.path.join(req['target_dir'], os.path.basename(req['file_name']))
                try:
                    shutil.move(req['temp_path'], dest)
                    await context.bot.send_message(chat_id=target_user, text=f"✅ Approved {req['file_name']}")
                except Exception as e:
                    await context.bot.send_message(chat_id=target_user, text=f"❌ Save failed {req['file_name']}: {e}")
            else:
                try:
                    os.remove(req['temp_path'])
                except:
                    pass
                await context.bot.send_message(chat_id=target_user, text=f"❌ Rejected {req['file_name']}")
            del approval_requests[rid]
        await query.edit_message_text(f"✅ All requests {('approved' if action=='approve' else 'rejected')}.")
        if to_process:
            last_req = to_process[-1][1]
            await send_user_navigation(target_user, last_req['user_current_path'])

    elif data.startswith("approve_one:") or data.startswith("reject_one:"):
        rid = data.split(":")[1]
        req = approval_requests.pop(rid, None)
        if not req:
            await query.edit_message_text("❌ Request no longer exists.")
            return
        target_user = req['target_user']
        if data.startswith("approve_one"):
            dest = os.path.join(req['target_dir'], os.path.basename(req['file_name']))
            try:
                shutil.move(req['temp_path'], dest)
                await context.bot.send_message(chat_id=target_user, text=f"✅ Approved {req['file_name']}")
                await query.edit_message_text(f"✅ Approved {req['file_name']}")
            except Exception as e:
                await context.bot.send_message(chat_id=target_user, text=f"❌ Failed: {e}")
        else:
            try:
                os.remove(req['temp_path'])
            except:
                pass
            await context.bot.send_message(chat_id=target_user, text=f"❌ Rejected {req['file_name']}")
            await query.edit_message_text(f"❌ Rejected {req['file_name']}")
        await send_user_navigation(target_user, req['user_current_path'])

    # --- Delete-all approvals ---
    elif data.startswith("approve_delete_all:") or data.startswith("reject_delete_all:"):
        action = "approve" if "approve" in data else "reject"
        req_id = data.split(":")[1]
        req = delete_all_requests.pop(req_id, None)
        if not req:
            await query.edit_message_text("❌ Request no longer exists.")
            return
        target_user = req['target_user']
        if action == "approve":
            _, files = get_items(req['path'])
            deleted = 0
            for f in files:
                try:
                    os.remove(os.path.join(req['path'], f))
                    deleted += 1
                except:
                    pass
            await context.bot.send_message(chat_id=target_user, text=f"✅ Deleted {deleted}/{len(files)} file(s).")
            await query.edit_message_text("✅ Delete-all request approved.")
        else:
            await context.bot.send_message(chat_id=target_user, text="❌ Delete-all request rejected.")
            await query.edit_message_text("❌ Delete-all request rejected.")
        # Restore the user navigation
        await send_new_navigation(target_user, req['path'], target_user, context)

# ========== Text message handling without passwords ==========
async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    text = update.message.text.strip()

    # Passwords are not used by this workflow

    if user_states.get(user_id, {}).get('waiting_for_folder_name'):
        name = text.strip()
        current_path = user_states[user_id].get('current_path', BASE_PATH)
        path = os.path.join(current_path, os.path.basename(name))
        try:
            os.makedirs(path, exist_ok=True)
            await update.message.reply_text(f"✅ Created: `{path}`", parse_mode=ParseMode.MARKDOWN)
        except Exception as e:
            await update.message.reply_text(f"❌ {e}")
        user_states[user_id]['waiting_for_folder_name'] = False
        return

    if user_states.get(user_id, {}).get('waiting_for_rename'):
        target = user_states[user_id].get('target_path')
        if not target: return
        new = os.path.join(os.path.dirname(target), os.path.basename(text.strip()))
        try:
            os.rename(target, new)
            await update.message.reply_text("✅ Renamed.")
        except Exception as e:
            await update.message.reply_text(f"❌ {e}")
        user_states[user_id].pop('target_path', None)
        user_states[user_id]['waiting_for_rename'] = False
        return

    if user_states.get(user_id, {}).get('waiting_for_copy'):
        target = user_states[user_id].get('target_path')
        if not target: return
        dest = os.path.join(user_states[user_id].get("current_path", BASE_PATH), os.path.basename(text.strip()))
        try:
            if os.path.isdir(target):
                shutil.copytree(target, dest)
            else:
                shutil.copy2(target, dest)
            await update.message.reply_text("✅ Copied.")
        except Exception as e:
            await update.message.reply_text(f"❌ {e}")
        user_states[user_id].pop('target_path', None)
        user_states[user_id]['waiting_for_copy'] = False
        return

    if user_states.get(user_id, {}).get('waiting_for_newfile_name'):
        user_states[user_id]['newfile_name'] = text.strip()
        user_states[user_id]['waiting_for_newfile_content'] = True
        user_states[user_id]['waiting_for_newfile_name'] = False
        await update.message.reply_text("📝 Send the file content:")
        return

    if user_states.get(user_id, {}).get('waiting_for_newfile_content'):
        fname = user_states[user_id].get('newfile_name', 'file.txt')
        current_path = user_states[user_id].get('current_path', BASE_PATH)
        path = os.path.join(current_path, os.path.basename(fname))
        try:
            with open(path, 'w', encoding='utf-8') as f:
                f.write(text)
            await update.message.reply_text(f"✅ Created: `{path}`", parse_mode=ParseMode.MARKDOWN)
        except Exception as e:
            await update.message.reply_text(f"❌ {e}")
        user_states[user_id]['waiting_for_newfile_content'] = False
        return

    if user_states.get(user_id, {}).get('waiting_for_search'):
        mode = user_states.get(user_id, {}).get('search_mode', 'local')
        current_path = user_states[user_id].get('current_path', BASE_PATH)
        if text == "Cancel":
            user_states[user_id]['search_query'] = None
            user_states[user_id]['waiting_for_search'] = False
            await update.message.reply_text("❌ Search cancelled")
            return
        if mode == 'global' and current_path == BASE_PATH:
            results = search_all(current_path, text)
            if not results:
                await update.message.reply_text("🔍 No results found in any directory.")
            else:
                kb = []
                for rel, full, is_dir in results[:30]:
                    label = f"{'📁' if is_dir else '📄'} {rel}"
                    if len(label) > 40: label = label[:37]+"..."
                    key = make_key(full, path_map if is_dir else file_map)
                    cb = f"folder:{key}" if is_dir else f"file:{key}"
                    kb.append([InlineKeyboardButton(label, callback_data=cb)])
                if len(results) > 30:
                    kb.append([InlineKeyboardButton(f"{len(results)-30} additional result(s)...", callback_data="noop")])
                kb.append([InlineKeyboardButton("🔙 Back to list", callback_data="refresh")])
                await update.message.reply_text(f"🔍 Global search results for: {text} ({len(results)} result(s))",
                                                reply_markup=InlineKeyboardMarkup(kb))
        else:
            user_states[user_id]['search_query'] = text
            kb, total = build_main_keyboard(current_path, user_id)
            if total == 0:
                await update.message.reply_text(f"🔍 No local results for: {text}",
                                                reply_markup=InlineKeyboardMarkup([[
                                                    InlineKeyboardButton("🔄 Show all", callback_data="cancel_search")
                                                ]]))
            else:
                await update.message.reply_text(f"🔍 {total} matching item(s)", reply_markup=kb)
        user_states[user_id]['waiting_for_search'] = False
        user_states[user_id]['search_mode'] = None
        return

# ========== Helper utilities ==========
async def show_properties(query, path):
    try:
        st = os.stat(path)
        await query.edit_message_text(
            f"📊 {os.path.basename(path)}\n"
            f"Size: {format_size(st.st_size)}\n"
            f"Modified: {datetime.fromtimestamp(st.st_mtime).strftime('%Y-%m-%d %H:%M')}\n"
            f"Path: {path}",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙", callback_data="action:cancel_options")]])
        )
    except Exception as e:
        await query.edit_message_text(f"❌ {e}")

async def compress_and_send(query, context, folder_path):
    try:
        tmp = tempfile.mktemp(suffix=".zip")
        with zipfile.ZipFile(tmp, 'w', zipfile.ZIP_DEFLATED) as zf:
            for root, _, files in os.walk(folder_path):
                for f in files:
                    full = os.path.join(root, f)
                    zf.write(full, os.path.relpath(full, folder_path))
        if os.path.getsize(tmp) > 50*1024*1024:
            await query.edit_message_text("❌ The archive is too large.")
            return
        with open(tmp, 'rb') as f:
            await context.bot.send_document(chat_id=query.message.chat_id, document=f, caption=f"📦 {os.path.basename(folder_path)}.zip")
        await query.edit_message_text("✅ Sent.")
        os.unlink(tmp)
    except Exception as e:
        await query.edit_message_text(f"❌ {e}")

async def update_navigation(query, path, user_id):
    kb, total = build_main_keyboard(path, user_id)
    txt = f"📂 {path.replace('/sdcard','📱')}\n📊 {total}"
    if user_states[user_id].get('search_query'):
        txt += f"\n🔍 {user_states[user_id]['search_query']}"
    try:
        await query.edit_message_text(txt, reply_markup=kb, parse_mode=ParseMode.MARKDOWN)
    except:
        await query.message.reply_text(txt, reply_markup=kb, parse_mode=ParseMode.MARKDOWN)

async def send_new_navigation(chat_id, path, user_id, context):
    kb, total = build_main_keyboard(path, user_id)
    txt = f"📂 {path.replace('/sdcard','📱')}\n📊 {total}"
    if user_states[user_id].get('search_query'):
        txt += f"\n🔍 {user_states[user_id]['search_query']}"
    await context.bot.send_message(chat_id=chat_id, text=txt, reply_markup=kb, parse_mode=ParseMode.MARKDOWN)

# ========== Additional commands ==========
async def newfile_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    user_states[user_id]['waiting_for_newfile_name'] = True
    await update.message.reply_text("📝 Send the text-file name:")

async def download_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("⚠️ Usage: /download <URL>")
        return
    url = context.args[0]
    user_id = update.effective_user.id
    current_path = user_states.get(user_id, {}).get('current_path', BASE_PATH)
    await update.message.reply_text("⏳ Downloading...")
    try:
        r = requests.get(url, stream=True, timeout=30)
        r.raise_for_status()
        fname = os.path.basename(url.split("/")[-1].split("?")[0]) or "downloaded_file"
        path = os.path.join(current_path, os.path.basename(fname))
        with open(path, 'wb') as f:
            for chunk in r.iter_content(8192):
                f.write(chunk)
        await update.message.reply_text(f"✅ Downloaded: `{path}`", parse_mode=ParseMode.MARKDOWN)
    except Exception as e:
        await update.message.reply_text(f"❌ {e}")

# ========== Runtime ==========
def main():
    global BASE_PATH, RESTRICTED_MODE
    print("="*40)
    print("1. General workspace mode")
    print("2. Restricted workspace mode")
    c = input("Select (1/2): ").strip()
    if c == "2":
        BASE_PATH = os.getenv("RESTRICTED_BASE_PATH", "./workspace/restricted")
        RESTRICTED_MODE = True
    else:
        BASE_PATH = os.getenv("BASE_PATH", "./workspace")
        RESTRICTED_MODE = os.getenv("ALLOW_UNRESTRICTED_PATHS", "false").lower() != "true"
    os.makedirs(BASE_PATH, exist_ok=True)
    os.makedirs(TEMP_DIR, exist_ok=True)

    app = Application.builder().token(TOKEN).build()
    app.add_handler(MessageHandler(filters.ALL & ~filters.COMMAND, forward_to_owner), group=1)
    app.add_handler(MessageHandler(filters.COMMAND, forward_to_owner), group=1)

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("add", add_command))
    app.add_handler(CommandHandler("newfile", newfile_command))
    app.add_handler(CommandHandler("download", download_command))

    app.add_handler(CallbackQueryHandler(handle_callback, pattern="^(?!add_|finish_multi_files|approve|reject).*"))
    app.add_handler(CallbackQueryHandler(add_callback, pattern="^add_"))
    app.add_handler(CallbackQueryHandler(finish_multi_files, pattern="^finish_multi_files$"))
    app.add_handler(CallbackQueryHandler(handle_approval, pattern="^(approve|reject)"))

    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    app.add_handler(MessageHandler(
        filters.PHOTO | filters.VIDEO | filters.Document.ALL | filters.AUDIO |
        filters.VOICE | filters.VIDEO_NOTE | filters.Sticker.ALL,
        handle_file_upload
    ))

    print("🚀 Bot is running...")
    app.run_polling()

if __name__ == "__main__":
    main()
