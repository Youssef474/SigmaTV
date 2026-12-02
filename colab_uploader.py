import os
import time
import telebot
from telebot import types
import datetime
import requests
import zipfile
import rarfile
import shutil
import re
import subprocess

# استيراد ميزة الـ Extractor لاستخراج الروابط المباشرة (1cloudfile & updown.cam)
from extractor import get_direct_download_link

# ==========================================
# Uploader Bot Core Settings (Google Colab)
# ==========================================
TELEGRAM_BOT_TOKEN = "9052379107:AAHdqwdK_hZ9RMpOytiiYCJjDjroxa7Xl5Q"
BOT_UPLOADER = telebot.TeleBot(TELEGRAM_BOT_TOKEN)
GOFILE_TOKEN = "KKZQ3y3CmjNB950FCwg5KXtxsfrKUsxV"
ADMIN_IDS = [7679712660]
CHANNEL_ID = "@Sigma1TV"
STATS_DASHBOARD_URL = "https://sigmatv.vercel.app/stats.html"

# إعدادات رابط Firebase Realtime Database
FIREBASE_DB_URL = "https://sigma1tv-default-rtdb.firebaseio.com"

# الحد الأدنى لحجم الملف الحقيقي (1 ميجابايت) لتجنب رفع صفحات HTML أو ملفات نصية
MIN_VALID_FILE_BYTES = 1 * 1024 * 1024

user_states = {}


def _parse_iso_ts(iso_str: str) -> float:
    if not iso_str:
        return 0.0
    try:
        return datetime.datetime.fromisoformat(str(iso_str).replace("Z", "+00:00")).timestamp()
    except Exception:
        return 0.0


def build_publishers_analytics_report() -> str:
    try:
        res = requests.get(f"{FIREBASE_DB_URL}/publisher_analytics.json", timeout=20)
        data = res.json() if res.status_code == 200 else None
    except Exception as e:
        return f"❌ تعذر جلب إحصائيات بوتات النشر:\n`{e}`"

    if not isinstance(data, dict) or not data:
        return "📊 **إحصائيات بوتات النشر**\n\nلا توجد بيانات استخدام مسجلة لبوتات النشر حتى الآن."

    now_ts = datetime.datetime.now(datetime.timezone.utc).timestamp()
    day_sec = 86400
    week_sec = 7 * 86400

    rows = []
    global_unique = set()
    global_active_24h = set()
    grand_total_msgs = 0

    for bot_key, bot_obj in data.items():
        if not isinstance(bot_obj, dict):
            continue
        users = bot_obj.get("users") if isinstance(bot_obj.get("users"), dict) else {}
        stats = bot_obj.get("stats") if isinstance(bot_obj.get("stats"), dict) else {}

        u_total = 0
        u_24h = 0
        u_7d = 0

        for uid, udata in users.items():
            if not isinstance(udata, dict):
                continue
            clean_uid = str(udata.get("user_id") or uid)
            u_total += 1
            global_unique.add(clean_uid)

            last_ts = _parse_iso_ts(udata.get("last_seen", ""))
            if last_ts and (now_ts - last_ts) <= day_sec:
                u_24h += 1
                global_active_24h.add(clean_uid)
            if last_ts and (now_ts - last_ts) <= week_sec:
                u_7d += 1

        total_msgs = int(stats.get("total_messages", 0) or 0)
        grand_total_msgs += total_msgs
        display_name = stats.get("display_name") or bot_key
        last_active = str(stats.get("last_active") or "غير متاح")[:19].replace("T", " ")

        rows.append({
            "name": display_name,
            "u_total": u_total,
            "u_24h": u_24h,
            "u_7d": u_7d,
            "total_msgs": total_msgs,
            "last_active": last_active,
        })

    if not rows:
        return "📊 **إحصائيات بوتات النشر**\n\nلا توجد بيانات صالحة لعرضها."

    rows.sort(key=lambda r: (r["u_24h"], r["total_msgs"], r["u_total"]), reverse=True)
    top = rows[0]

    lines = [
        "📊 **إحصائيات بوتات النشر فقط**\n",
        f"🏆 **الأكثر نشاطاً:** `{top['name']}`",
        f"👥 **إجمالي المستخدمين:** `{len(global_unique)}` | 🟢 **نشطين (24س):** `{len(global_active_24h)}`",
        f"💬 **إجمالي التفاعلات:** `{grand_total_msgs}`",
        "────────────────────────",
    ]

    medals = ["🥇", "🥈", "🥉"]
    for idx, r in enumerate(rows, start=1):
        badge = medals[idx - 1] if idx <= 3 else f"#{idx}"
        lines.append(
            f"{badge} **{r['name']}**\n"
            f"   • المستخدمون: `{r['u_total']}` | نشط 24س: `{r['u_24h']}` | نشط 7أيام: `{r['u_7d']}`\n"
            f"   • التفاعلات: `{r['total_msgs']}` | آخر نشاط: `{r['last_active']}`"
        )

    return "\n".join(lines)


def _extract_number(text: str):
    if not text:
        return None
    m = re.search(r"(\d+)", str(text))
    return int(m.group(1)) if m else None


def format_episode_names(series_name: str, season_name: str, episode_name: str, quality: str = "720p") -> tuple[str, str]:
    clean_series = re.sub(r"\s+", " ", (series_name or "Series")).strip()
    s_num = _extract_number(season_name)
    e_num = _extract_number(episode_name)

    if s_num is not None and e_num is not None:
        base_name = f"{clean_series}-S{s_num}-E{e_num}-{quality}"
    else:
        clean_ep = re.sub(r"\s+", "-", (episode_name or "Episode")).strip("-")
        base_name = f"{clean_series}-{clean_ep}-{quality}"

    return base_name, f"{base_name}.mp4"


def is_valid_downloaded_file(file_path: str) -> tuple[bool, str]:
    if not os.path.exists(file_path):
        return False, "الملف غير موجود بعد التحميل."

    size = os.path.getsize(file_path)
    if size < MIN_VALID_FILE_BYTES:
        return False, f"حجم الملف صغير جداً ({size} بايت) — غالباً صفحة HTML أو رسالة خطأ وليس ملف فيديو/أرشيف حقيقي."

    try:
        with open(file_path, "rb") as f:
            header = f.read(512).lstrip().lower()
        if header.startswith((b"<!doctype html", b"<html", b"<head", b"<body", b"<script")):
            return False, "محتوى الملف عبارة عن صفحة HTML وليس ملفاً حقيقياً."
    except Exception as e:
        return False, f"تعذر فحص رأس الملف: {e}"

    return True, "OK"


# ==========================================
# Firebase REST Database Functions
# ==========================================
def save_upload(user_id, series_name, season_name, episode_name, file_name, download_link, main_id, season_id, ep_id):
    entry_id = str(int(datetime.datetime.utcnow().timestamp() * 1000))
    new_entry = {
        "id": entry_id,
        "user_id": user_id,
        "series_name": series_name,
        "season_name": season_name,
        "episode_name": episode_name,
        "file_name": file_name,
        "download_link": download_link,
        "main_id": main_id,
        "season_id": season_id,
        "ep_id": ep_id,
        "upload_date": str(datetime.datetime.utcnow())
    }
    try:
        url = f"{FIREBASE_DB_URL}/uploads/{entry_id}.json"
        res = requests.put(url, json=new_entry, timeout=20)
        if res.status_code == 200:
            print("💾 Saved to Firebase successfully!")
            return True
        else:
            print(f"⚠️ Firebase Save Status: {res.status_code} | {res.text}")
    except Exception as e:
        print(f"⚠️ Firebase Save Error: {e}")
    return False


def get_all_uploads():
    try:
        url = f"{FIREBASE_DB_URL}/uploads.json"
        response = requests.get(url, timeout=20)
        if response.status_code == 200 and response.json():
            data_dict = response.json()
            if isinstance(data_dict, dict):
                return list(data_dict.values())
            elif isinstance(data_dict, list):
                return [item for item in data_dict if item is not None]
    except Exception as e:
        print(f"⚠️ Firebase Fetch Error: {e}")
    return []


def delete_upload_by_id(entry_id):
    try:
        url = f"{FIREBASE_DB_URL}/uploads.json"
        response = requests.get(url, timeout=20)
        if response.status_code == 200 and response.json():
            data_dict = response.json()
            for key, val in data_dict.items():
                if isinstance(val, dict) and str(val.get("id")) == str(entry_id):
                    del_url = f"{FIREBASE_DB_URL}/uploads/{key}.json"
                    requests.delete(del_url, timeout=20)
                    return True
    except Exception as e:
        print(f"⚠️ Firebase Delete Error: {e}")
    return False


def clear_all_uploads():
    try:
        url = f"{FIREBASE_DB_URL}/uploads.json"
        requests.delete(url, timeout=20)
    except Exception as e:
        print(f"⚠️ Firebase Clear Error: {e}")


def get_cached_triple_ids(series_name, season_name, episode_name):
    data = get_all_uploads()
    main_id = season_id = ep_id = None

    for d in data:
        if d.get("series_name") == series_name:
            main_id = d.get("main_id")
            if d.get("season_name") == season_name:
                season_id = d.get("season_id")
                if d.get("episode_name") == episode_name:
                    ep_id = d.get("ep_id")
                    return main_id, season_id, ep_id

    for d in data:
        if d.get("series_name") == series_name:
            main_id = d.get("main_id")
            if d.get("season_name") == season_name:
                season_id = d.get("season_id")
                break
    return main_id, season_id, None


# ==========================================
# Publishers Management in Firebase
# ==========================================
def save_publisher_bot(bot_token, assigned_series):
    data = get_all_publishers()
    for item in data:
        if item.get("token") == bot_token:
            return False
    pub_id = str(int(datetime.datetime.utcnow().timestamp() * 1000))
    try:
        url = f"{FIREBASE_DB_URL}/publishers/{pub_id}.json"
        res = requests.put(url, json={"id": pub_id, "token": bot_token, "series": assigned_series}, timeout=20)
        return res.status_code == 200
    except Exception as e:
        print(f"⚠️ Firebase Save Publisher Error: {e}")
    return False


def get_all_publishers():
    try:
        url = f"{FIREBASE_DB_URL}/publishers.json"
        response = requests.get(url, timeout=20)
        if response.status_code == 200 and response.json():
            data_dict = response.json()
            if isinstance(data_dict, dict):
                return list(data_dict.values())
    except Exception as e:
        print(f"⚠️ Firebase Fetch Publishers Error: {e}")
    return []


def delete_publisher_bot(token):
    try:
        url = f"{FIREBASE_DB_URL}/publishers.json"
        response = requests.get(url, timeout=20)
        if response.status_code == 200 and response.json():
            data_dict = response.json()
            for key, val in data_dict.items():
                if isinstance(val, dict) and val.get("token") == token:
                    del_url = f"{FIREBASE_DB_URL}/publishers/{key}.json"
                    requests.delete(del_url, timeout=20)
                    return True
    except Exception as e:
        print(f"⚠️ Firebase Delete Publisher Error: {e}")
    return False


# ==========================================
# Gofile Nested Upload Functions
# ==========================================
def get_gofile_server():
    try:
        response = requests.get("https://api.gofile.io/servers", timeout=20)
        if response.status_code == 200:
            data = response.json()
            if data.get("status") == "ok":
                return data.get("data", {}).get("servers", [{}])[0].get("name")
        return None
    except Exception as e:
        print(f"Error server: {e}")
        return None


def create_gofile_folder(folder_name, parent_folder_id, token):
    url = "https://api.gofile.io/contents/createFolder"
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    payload = {"parentFolderId": parent_folder_id, "folderName": folder_name, "public": "true"}
    try:
        response = requests.post(url, json=payload, headers=headers, timeout=20)
        res_json = response.json()
        if response.status_code == 200 and res_json.get("status") == "ok":
            return res_json.get("data", {}).get("id")
    except Exception as e:
        print(f"Error folder creation: {e}")
    return None


def upload_single_file_to_gofile(file_path, series_name, season_name, folder_episode_name, file_display_name, token):
    server = get_gofile_server()
    if not server:
        return None, None, None, None

    BASE_PARENT_ID = "e1501792-651b-4a78-a060-e71734d9fe0b"
    main_id, season_id, ep_id = get_cached_triple_ids(series_name, season_name, folder_episode_name)

    if not main_id:
        main_id = create_gofile_folder(series_name, BASE_PARENT_ID, token)
        if not main_id:
            return None, None, None, None

    if not season_id:
        season_id = create_gofile_folder(season_name, main_id, token)
        if not season_id:
            return None, None, None, None

    if not ep_id:
        ep_id = create_gofile_folder(folder_episode_name, season_id, token)
        if not ep_id:
            return None, None, None, None

    upload_url = f"https://{server}.gofile.io/contents/uploadfile"
    try:
        with open(file_path, "rb") as file_data:
            files = {"file": (file_display_name, file_data)}
            headers = {"Authorization": f"Bearer {token}"}
            data = {"folderId": ep_id}
            response = requests.post(upload_url, data=data, files=files, headers=headers, timeout=120)
            res_json = response.json()

        if response.status_code == 200 and res_json.get("status") == "ok":
            return res_json.get("data", {}).get("downloadPage"), main_id, season_id, ep_id
        return None, None, None, None
    except Exception as e:
        print(f"Upload exception: {e}")
        return None, None, None, None


# ==========================================
# Archive Extraction Handler (ZIP & RAR)
# ==========================================
def extract_archive(file_path, extract_dir):
    if os.path.exists(extract_dir):
        shutil.rmtree(extract_dir)
    os.makedirs(extract_dir, exist_ok=True)

    try:
        if zipfile.is_zipfile(file_path):
            with zipfile.ZipFile(file_path, "r") as zip_ref:
                zip_ref.extractall(extract_dir)
            return True
        elif rarfile.is_rarfile(file_path):
            with rarfile.RarFile(file_path, "r") as rar_ref:
                rar_ref.extractall(extract_dir)
            return True
    except Exception as e:
        print(f"Extraction error: {e}")
    return False


# ==========================================
# Uploader Bot Handlers (Colab)
# ==========================================
def main_menu_markup():
    markup = types.InlineKeyboardMarkup(row_width=2)
    markup.add(
        types.InlineKeyboardButton("➕ حلقة منفردة (رابط)", callback_data="single_link_start"),
        types.InlineKeyboardButton("📦 موسم مضغوط (ZIP/RAR)", callback_data="bulk_zip_start"),
        types.InlineKeyboardButton("📢 إرسال رسالة للقناة", callback_data="send_channel_msg_start"),
        types.InlineKeyboardButton("📊 إحصائيات بوتات النشر", callback_data="pub_analytics_panel"),
        types.InlineKeyboardButton("🗄️ إدارة Firebase", callback_data="manage_db_panel"),
        types.InlineKeyboardButton("🤖 إدارة بوتات النشر", callback_data="list_publishers"),
        types.InlineKeyboardButton("➕ إضافة بوت نشر", callback_data="add_publisher_start"),
        types.InlineKeyboardButton(
            f"🧹 مسح الدخول/الخروج: {'شغال ✅' if auto_clean_join_leave else 'مقفول ⏸️'}",
            callback_data="toggle_clean_join_leave",
        ),
    )
    return markup


@BOT_UPLOADER.message_handler(commands=["start", "help"])
def send_welcome(message):
    if message.from_user.id not in ADMIN_IDS:
        return
    BOT_UPLOADER.reply_to(
        message,
        "🚀 **أهلاً يا سيجما! (نسخة الرفع)**\n\n• ابعت فيديو/ملف مباشرة مع التسمية `المسلسل / الموسم / الحلقة`\n• أو اختار من القائمة تحت للرفع من الروابط:",
        reply_markup=main_menu_markup(),
        parse_mode="Markdown"
    )


@BOT_UPLOADER.callback_query_handler(func=lambda call: call.data == "pub_analytics_panel")
def pub_analytics_panel_callback(call):
    if call.from_user.id not in ADMIN_IDS:
        return
    report_text = build_publishers_analytics_report()
    markup = types.InlineKeyboardMarkup(row_width=2)
    markup.add(
        types.InlineKeyboardButton("📈 فتح صفحة الرسوم البيانية", url=STATS_DASHBOARD_URL),
    )
    markup.add(
        types.InlineKeyboardButton("🔄 تحديث", callback_data="pub_analytics_panel"),
        types.InlineKeyboardButton("🔙 القائمة الرئيسية", callback_data="manage_main_menu"),
    )
    try:
        BOT_UPLOADER.edit_message_text(
            report_text,
            chat_id=call.message.chat.id,
            message_id=call.message.message_id,
            reply_markup=markup,
            parse_mode="Markdown",
        )
    except Exception:
        BOT_UPLOADER.send_message(
            call.message.chat.id,
            report_text,
            reply_markup=markup,
            parse_mode="Markdown",
        )
    BOT_UPLOADER.answer_callback_query(call.id)


@BOT_UPLOADER.callback_query_handler(func=lambda call: call.data == "manage_main_menu")
def manage_main_menu_callback(call):
    if call.from_user.id not in ADMIN_IDS:
        return
    try:
        BOT_UPLOADER.edit_message_text(
            "🚀 **لوحة تحكم الرفع (Firebase + GoFile)**\nاختر العملية المطلوبة:",
            chat_id=call.message.chat.id, message_id=call.message.message_id, reply_markup=main_menu_markup(), parse_mode="Markdown"
        )
    except Exception:
        pass
    BOT_UPLOADER.answer_callback_query(call.id)


# --- Database Management Handlers ---
@BOT_UPLOADER.callback_query_handler(func=lambda call: call.data == "manage_db_panel")
def manage_db_panel_callback(call):
    if call.from_user.id not in ADMIN_IDS:
        return
    all_data = get_all_uploads()
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(
        types.InlineKeyboardButton(f"📋 استعراض الحلقات ({len(all_data)})", callback_data="db_list_uploads"),
        types.InlineKeyboardButton("🗑️ تفريغ قاعدة البيانات بالكامل", callback_data="db_clear_confirm"),
        types.InlineKeyboardButton("🔙 القائمة الرئيسية", callback_data="manage_main_menu")
    )
    try:
        BOT_UPLOADER.edit_message_text(
            f"🗄️ **إدارة Firebase Realtime Database**\n\n• إجمالي الحلقات المسجلة: `{len(all_data)}`",
            chat_id=call.message.chat.id, message_id=call.message.message_id, reply_markup=markup, parse_mode="Markdown"
        )
    except Exception:
        pass
    BOT_UPLOADER.answer_callback_query(call.id)


@BOT_UPLOADER.callback_query_handler(func=lambda call: call.data == "db_list_uploads")
def db_list_uploads_callback(call):
    if call.from_user.id not in ADMIN_IDS:
        return
    all_data = get_all_uploads()
    markup = types.InlineKeyboardMarkup(row_width=1)

    if not all_data:
        markup.add(types.InlineKeyboardButton("🔙 عودة", callback_data="manage_db_panel"))
        BOT_UPLOADER.edit_message_text("⚠️ لا توجد حلقات مسجلة في Firebase حالياً.", chat_id=call.message.chat.id, message_id=call.message.message_id, reply_markup=markup)
        BOT_UPLOADER.answer_callback_query(call.id)
        return

    for item in all_data[-10:]:
        entry_id = item.get("id", "0")
        label = f"❌ حذف: {item.get('series_name')} - {item.get('episode_name')}"
        markup.add(types.InlineKeyboardButton(label[:64], callback_data=f"db_del_{entry_id}"))

    markup.add(types.InlineKeyboardButton("🔙 عودة", callback_data="manage_db_panel"))
    try:
        BOT_UPLOADER.edit_message_text(
            "📋 **آخر 10 حلقات مسجلة في Firebase:**\nاضغط على الحلقة لحذفها:",
            chat_id=call.message.chat.id, message_id=call.message.message_id, reply_markup=markup, parse_mode="Markdown"
        )
    except Exception:
        pass
    BOT_UPLOADER.answer_callback_query(call.id)


@BOT_UPLOADER.callback_query_handler(func=lambda call: call.data.startswith("db_del_"))
def db_delete_single_item(call):
    if call.from_user.id not in ADMIN_IDS:
        return
    entry_id = call.data.replace("db_del_", "")
    if delete_upload_by_id(entry_id):
        BOT_UPLOADER.answer_callback_query(call.id, "✅ تم حذف الحلقة من Firebase!", show_alert=True)
    else:
        BOT_UPLOADER.answer_callback_query(call.id, "❌ لم يتم العثور على الحلقة.", show_alert=True)
    db_list_uploads_callback(call)


@BOT_UPLOADER.callback_query_handler(func=lambda call: call.data == "db_clear_confirm")
def db_clear_confirm_callback(call):
    if call.from_user.id not in ADMIN_IDS:
        return
    markup = types.InlineKeyboardMarkup(row_width=2)
    markup.add(
        types.InlineKeyboardButton("⚠️ نعم، امسح الكل!", callback_data="db_clear_exec"),
        types.InlineKeyboardButton("🔙 إلغاء", callback_data="manage_db_panel")
    )
    try:
        BOT_UPLOADER.edit_message_text(
            "⚠️ **تحذير:** هل أنت متأكد من مسح كل الحلقات من Firebase؟",
            chat_id=call.message.chat.id, message_id=call.message.message_id, reply_markup=markup, parse_mode="Markdown"
        )
    except Exception:
        pass
    BOT_UPLOADER.answer_callback_query(call.id)


@BOT_UPLOADER.callback_query_handler(func=lambda call: call.data == "db_clear_exec")
def db_clear_exec_callback(call):
    if call.from_user.id not in ADMIN_IDS:
        return
    clear_all_uploads()
    BOT_UPLOADER.answer_callback_query(call.id, "🧹 تم تصفير Firebase بنجاح!", show_alert=True)
    manage_db_panel_callback(call)


# --- Publisher Management in Firebase ---
@BOT_UPLOADER.callback_query_handler(func=lambda call: call.data == "add_publisher_start")
def add_publisher_start_callback(call):
    if call.from_user.id not in ADMIN_IDS:
        return
    user_states[call.from_user.id] = {"step": "waiting_for_publisher_info"}
    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton("🔙 إلغاء", callback_data="manage_main_menu"))
    try:
        BOT_UPLOADER.edit_message_text(
            "➕ **إضافة بوت نشر جديد (يُحفظ في Firebase)**\n\nأرسل توكن البوت واسم المسلسل بهذا الشكل:\n`Bot_Token / Series Name`",
            chat_id=call.message.chat.id, message_id=call.message.message_id, reply_markup=markup, parse_mode="Markdown"
        )
    except Exception:
        pass
    BOT_UPLOADER.answer_callback_query(call.id)


@BOT_UPLOADER.message_handler(func=lambda m: isinstance(user_states.get(m.from_user.id), dict) and user_states.get(m.from_user.id).get("step") == "waiting_for_publisher_info")
def receive_publisher_info(message):
    if message.from_user.id not in ADMIN_IDS:
        return
    parts = [p.strip() for p in message.text.strip().split("/")]
    if len(parts) < 2 or ":" not in parts[0]:
        BOT_UPLOADER.reply_to(message, "❌ صيغة غير صحيحة! أرسل بهذا الشكل:\n`123456:ABCdef / Series Name`", parse_mode="Markdown")
        return
    token, series = parts[0], parts[1]
    user_states.pop(message.from_user.id, None)
    if save_publisher_bot(token, series):
        BOT_UPLOADER.reply_to(message, f"✅ **تم حفظ بوت النشر في Firebase للمسلسل:** `{series}`", parse_mode="Markdown")
    else:
        BOT_UPLOADER.reply_to(message, "⚠️ هذا التوكن مسجل مسبقاً!")


@BOT_UPLOADER.callback_query_handler(func=lambda call: call.data == "list_publishers")
def list_publishers_callback(call):
    if call.from_user.id not in ADMIN_IDS:
        return
    publishers = get_all_publishers()
    markup = types.InlineKeyboardMarkup(row_width=1)
    for pub in publishers:
        token = pub.get("token", "")
        series = pub.get("series", "General")
        masked = token[:8] + "..." if len(token) > 8 else token
        markup.add(types.InlineKeyboardButton(f"🗑 حذف: {series} ({masked})", callback_data=f"del_pub_{token[:20]}"))
    markup.add(types.InlineKeyboardButton("🔙 القائمة الرئيسية", callback_data="manage_main_menu"))
    try:
        BOT_UPLOADER.edit_message_text(
            f"🤖 **بوتات النشر في Firebase ({len(publishers)}):**",
            chat_id=call.message.chat.id, message_id=call.message.message_id, reply_markup=markup, parse_mode="Markdown"
        )
    except Exception:
        pass
    BOT_UPLOADER.answer_callback_query(call.id)


@BOT_UPLOADER.callback_query_handler(func=lambda call: call.data.startswith("del_pub_"))
def delete_publisher_callback(call):
    if call.from_user.id not in ADMIN_IDS:
        return
    prefix = call.data.replace("del_pub_", "")
    for pub in get_all_publishers():
        if pub.get("token", "").startswith(prefix):
            if delete_publisher_bot(pub.get("token")):
                BOT_UPLOADER.answer_callback_query(call.id, "✅ تم حذف البوت!", show_alert=True)
                break
    list_publishers_callback(call)


# --- 1. Single Episode Link Wizard ---
@BOT_UPLOADER.callback_query_handler(func=lambda call: call.data == "single_link_start")
def single_link_start_callback(call):
    if call.from_user.id not in ADMIN_IDS:
        return
    user_states[call.from_user.id] = {"step": "waiting_for_single_link"}
    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton("🔙 إلغاء", callback_data="manage_main_menu"))
    try:
        BOT_UPLOADER.edit_message_text(
            "➕ **رفع حلقة منفردة (الخطوة 1/2)**\n\nأرسل الآن **رابط الحلقة المنفصلة**:",
            chat_id=call.message.chat.id, message_id=call.message.message_id, reply_markup=markup, parse_mode="Markdown"
        )
    except Exception:
        pass
    BOT_UPLOADER.answer_callback_query(call.id)


@BOT_UPLOADER.message_handler(
    func=lambda m: isinstance(user_states.get(m.from_user.id), dict)
    and user_states.get(m.from_user.id).get("step") == "waiting_for_single_link"
)
def receive_single_link(message):
    if message.from_user.id not in ADMIN_IDS:
        return
    raw_text = (message.text or "").strip()
    url_match = re.search(r'href=[\'"]?([^\'" >]+)', raw_text) or re.search(
        r'\[url=([^\]]+)\]', raw_text, re.IGNORECASE
    )
    ep_url = url_match.group(1) if url_match else raw_text

    user_states[message.from_user.id] = {"step": "waiting_for_single_naming", "ep_url": ep_url}
    BOT_UPLOADER.reply_to(
        message,
        f"🔗 **تم التقاط الرابط:**\n`{ep_url}`\n\n🎬 **الخطوة الأخيرة (2/2):**\nأرسل التسمية بالصيغة:\n`Series Name / Season Name / Episode Name`",
        parse_mode="Markdown"
    )


@BOT_UPLOADER.message_handler(
    func=lambda m: isinstance(user_states.get(m.from_user.id), dict)
    and user_states.get(m.from_user.id).get("step") == "waiting_for_single_naming"
)
def process_single_link_download_and_upload(message):
    if message.from_user.id not in ADMIN_IDS:
        return
    naming_input = (message.text or "").strip()
    state_data = user_states.pop(message.from_user.id, None) or {}
    ep_url = state_data.get("ep_url")
    page_referer = ep_url

    parts = [p.strip() for p in naming_input.split("/")]
    series_name = parts[0] if len(parts) > 0 and parts[0] else "General Series"
    season_name = parts[1] if len(parts) > 1 and parts[1] else "Season 1"
    folder_ep_name = parts[2] if len(parts) > 2 and parts[2] else "Episode 1"
    db_ep_name, file_display_name = format_episode_names(series_name, season_name, folder_ep_name, "720p")

    status_msg = BOT_UPLOADER.reply_to(message, "⏳ جاري استخراج الرابط المباشر للحلقة...")
    try:
        resolved_link = get_direct_download_link(ep_url)
        if resolved_link:
            ep_url = resolved_link
    except Exception as e:
        print(f"Extractor error: {e}")

    BOT_UPLOADER.edit_message_text(
        "🚀 جاري تحميل الحلقة بـ aria2c...",
        chat_id=status_msg.chat.id,
        message_id=status_msg.message_id,
    )

    tpath = "temp_single_episode.mp4"
    if os.path.exists(tpath):
        os.remove(tpath)

    try:
        download_cmd = (
            f'aria2c -x 16 -s 16 -k 1M '
            f'--min-split-size=5M '
            f'--file-allocation=none '
            f'--max-tries=5 --retry-wait=3 '
            f'--user-agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36" '
            f'--referer="{page_referer}" '
            f'--check-certificate=false '
            f'"{ep_url}" -o "{tpath}"'
        )
        process = subprocess.Popen(
            download_cmd, shell=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
        )
        for line in process.stdout:
            print(line, end="")
        process.wait()

        is_valid, reason = is_valid_downloaded_file(tpath)
        if not is_valid:
            if os.path.exists(tpath):
                os.remove(tpath)
            BOT_UPLOADER.edit_message_text(
                f"❌ تم إيقاف الرفع لأن الملف غير صالح: {reason}",
                chat_id=status_msg.chat.id,
                message_id=status_msg.message_id,
            )
            return

        BOT_UPLOADER.edit_message_text(
            "📤 جاري الرفع إلى GoFile...",
            chat_id=status_msg.chat.id,
            message_id=status_msg.message_id,
        )
        glink, m_id, s_id, e_id = upload_single_file_to_gofile(
            tpath, series_name, season_name, folder_ep_name, file_display_name, GOFILE_TOKEN
        )
        if os.path.exists(tpath):
            os.remove(tpath)

        if glink:
            save_upload(
                message.from_user.id,
                series_name,
                season_name,
                db_ep_name,
                file_display_name,
                glink,
                m_id,
                s_id,
                e_id,
            )
            BOT_UPLOADER.edit_message_text(
                f"✅ **تم رفع وحفظ الحلقة في Firebase بنجاح!**\n\n• المسلسل: **{series_name}**\n• الموسم: **{season_name}**\n• الحلقة: `{db_ep_name}`\n• اسم الملف: `{file_display_name}`\n• رابط GoFile: `{glink}`",
                chat_id=status_msg.chat.id,
                message_id=status_msg.message_id,
                parse_mode="Markdown",
            )
        else:
            BOT_UPLOADER.edit_message_text(
                "❌ فشل الرفع إلى GoFile!",
                chat_id=status_msg.chat.id,
                message_id=status_msg.message_id,
            )
    except Exception as e:
        if os.path.exists(tpath):
            os.remove(tpath)
        BOT_UPLOADER.edit_message_text(
            f"❌ خطأ أثناء المعالجة: {e}",
            chat_id=status_msg.chat.id,
            message_id=status_msg.message_id,
        )


@BOT_UPLOADER.callback_query_handler(func=lambda call: call.data == "bulk_zip_start")
def bulk_zip_start_callback(call):
    if call.from_user.id not in ADMIN_IDS:
        return
    user_states[call.from_user.id] = {"step": "waiting_for_zip_url"}
    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton("🔙 إلغاء", callback_data="manage_main_menu"))
    try:
        BOT_UPLOADER.edit_message_text(
            "📦 رفع موسم مضغوط (الخطوة 1/2)\n\nأرسل الرابط المباشر للملف المضغوط أو رابط الصفحة:",
            chat_id=call.message.chat.id,
            message_id=call.message.message_id,
            reply_markup=markup
        )
    except Exception as e:
        print(f"⚠️ edit_message_text error: {e}")
        BOT_UPLOADER.send_message(
            call.message.chat.id,
            "📦 رفع موسم مضغوط (الخطوة 1/2)\n\nأرسل الرابط المباشر للملف المضغوط أو رابط الصفحة:",
            reply_markup=markup
        )
    finally:
        try:
            BOT_UPLOADER.answer_callback_query(call.id)
        except Exception:
            pass


@BOT_UPLOADER.message_handler(
    func=lambda m: isinstance(user_states.get(m.from_user.id), dict)
    and user_states.get(m.from_user.id).get("step") == "waiting_for_zip_url"
)
def receive_zip_url(message):
    if message.from_user.id not in ADMIN_IDS:
        return
    raw_text = (message.text or "").strip()
    url_match = re.search(r'href=[\'"]?([^\'" >]+)', raw_text) or re.search(
        r'\[url=([^\]]+)\]', raw_text, re.IGNORECASE
    )
    zip_url = url_match.group(1) if url_match else raw_text

    user_states[message.from_user.id] = {
        "step": "waiting_for_zip_naming",
        "zip_url": zip_url,
    }
    BOT_UPLOADER.reply_to(
        message,
        f"🔗 **تم استخراج الرابط:**\n`{zip_url}`\n\n🎬 **الخطوة الأخيرة (2/2):**\nأرسل التسمية بالصيغة:\n`Series Name / Season Name`",
        parse_mode="Markdown",
    )


@BOT_UPLOADER.message_handler(
    func=lambda m: isinstance(user_states.get(m.from_user.id), dict)
    and user_states.get(m.from_user.id).get("step") == "waiting_for_zip_naming"
)
def process_zip_download_and_upload(message):
    if message.from_user.id not in ADMIN_IDS:
        return
    naming_input = (message.text or "").strip()
    state_data = user_states.pop(message.from_user.id, None) or {}
    zip_url = state_data.get("zip_url")
    page_referer = zip_url

    parts = [p.strip() for p in naming_input.split("/")]
    series_name = parts[0] if len(parts) > 0 and parts[0] else "General Series"
    season_name = parts[1] if len(parts) > 1 and parts[1] else "Season 1"

    status_msg = BOT_UPLOADER.reply_to(message, "⏳ جاري فحص الرابط والاستخراج...")
    try:
        resolved_link = get_direct_download_link(zip_url)
        if resolved_link:
            zip_url = resolved_link
    except Exception as e:
        print(f"Extractor error: {e}")

    BOT_UPLOADER.edit_message_text(
        "🚀 جاري تحميل الأرشيف بـ aria2c...",
        chat_id=status_msg.chat.id,
        message_id=status_msg.message_id,
    )

    archive_path = "temp_season_archive"
    extract_dir = "extracted_season"
    page_referer = zip_url

    try:
        if os.path.exists(archive_path):
            os.remove(archive_path)
        if os.path.exists(extract_dir):
            shutil.rmtree(extract_dir, ignore_errors=True)

        download_cmd = (
            f'aria2c --max-connection-per-server=16 -s 16 '
            f'--continue=true '
            f'--min-split-size=30M '
            f'--file-allocation=none '
            f'--max-tries=10 --retry-wait=5 '
            f'--user-agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36" '
            f'--referer="{page_referer}" '
            f'--check-certificate=false '
            f'"{zip_url}" -o "{archive_path}"'
        )
        process = subprocess.Popen(
            download_cmd, shell=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
        )
        for line in process.stdout:
            print(line, end="")
        process.wait()

        is_valid, reason = is_valid_downloaded_file(archive_path)
        if not is_valid:
            if os.path.exists(archive_path):
                os.remove(archive_path)
            BOT_UPLOADER.edit_message_text(
                f"❌ تم إيقاف معالجة الأرشيف: {reason}",
                chat_id=status_msg.chat.id,
                message_id=status_msg.message_id,
            )
            return

        BOT_UPLOADER.edit_message_text(
            "📦 جاري فك الضغط (ZIP/RAR)...",
            chat_id=status_msg.chat.id,
            message_id=status_msg.message_id,
        )
        if not extract_archive(archive_path, extract_dir):
            BOT_UPLOADER.edit_message_text(
                "❌ الملف المحمل ليس أرشيف ZIP أو RAR صالح!",
                chat_id=status_msg.chat.id,
                message_id=status_msg.message_id,
            )
            if os.path.exists(archive_path):
                os.remove(archive_path)
            return

        video_extensions = (".mp4", ".mkv", ".avi", ".mov")
        extracted_files = []
        for root, dirs, files in os.walk(extract_dir):
            for file in files:
                if file.lower().endswith(video_extensions):
                    extracted_files.append(os.path.join(root, file))

        print(f"📂 Found {len(extracted_files)} video files:", extracted_files)

        if not extracted_files:
            BOT_UPLOADER.edit_message_text(
                "⚠️ لم يتم العثور على ملفات فيديو داخل الأرشيف!",
                chat_id=status_msg.chat.id,
                message_id=status_msg.message_id,
            )
            return

        BOT_UPLOADER.edit_message_text(
            f"🚀 تم العثور على {len(extracted_files)} حلقة. جاري الرفع والحفظ في Firebase...",
            chat_id=status_msg.chat.id,
            message_id=status_msg.message_id,
        )

        success_count = 0
        for idx, file_path in enumerate(sorted(extracted_files), 1):
            folder_ep_name = f"Episode {idx}"
            db_ep_name, file_display_name = format_episode_names(series_name, season_name, folder_ep_name, "720p")
            print(f"⬆️ Uploading [{idx}/{len(extracted_files)}]: {file_path} as {file_display_name}")
            try:
                glink, m_id, s_id, e_id = upload_single_file_to_gofile(
                    file_path, series_name, season_name, folder_ep_name, file_display_name, GOFILE_TOKEN
                )
                if glink:
                    save_upload(
                        message.from_user.id,
                        series_name,
                        season_name,
                        db_ep_name,
                        file_display_name,
                        glink,
                        m_id,
                        s_id,
                        e_id,
                    )
                    success_count += 1
                    print(f"✅ Uploaded {db_ep_name}: {glink}")
                else:
                    print(f"⚠️ GoFile returned empty link for {db_ep_name} ({file_path})")
            except Exception as ep_err:
                print(f"❌ Failed uploading {db_ep_name} ({file_path}): {ep_err}")

        if os.path.exists(archive_path):
            os.remove(archive_path)
        if os.path.exists(extract_dir):
            shutil.rmtree(extract_dir, ignore_errors=True)

        BOT_UPLOADER.edit_message_text(
            f"✅ **تم رفع الموسم وحفظه في Firebase بنجاح!**\n\n• المسلسل: **{series_name}**\n• الموسم: **{season_name}**\n• الحلقات المرفوعة: `{success_count}/{len(extracted_files)}`",
            chat_id=status_msg.chat.id,
            message_id=status_msg.message_id,
            parse_mode="Markdown",
        )
    except Exception as e:
        if os.path.exists(archive_path):
            os.remove(archive_path)
        if os.path.exists(extract_dir):
            shutil.rmtree(extract_dir, ignore_errors=True)
        BOT_UPLOADER.edit_message_text(
            f"❌ خطأ أثناء المعالجة: {e}",
            chat_id=status_msg.chat.id,
            message_id=status_msg.message_id,
        )


# --- 3. Direct Telegram Video/Document Handler ---
@BOT_UPLOADER.message_handler(content_types=["video", "document"])
def handle_docs_videos(message):
    if message.from_user.id not in ADMIN_IDS:
        return
    ca = message.caption or ""
    parts = [p.strip() for p in ca.split("/")]
    series_name = parts[0] if len(parts) >= 1 and parts[0] else "General"
    season_name = parts[1] if len(parts) >= 2 and parts[1] else "Season 1"
    folder_ep_name = parts[2] if len(parts) >= 3 and parts[2] else "Episode 1"
    db_ep_name, dis_name = format_episode_names(series_name, season_name, folder_ep_name, "720p")

    sent_msg = BOT_UPLOADER.reply_to(message, "⏳ جاري تحميل الفيديو ورفعه لـ GoFile...")
    fid = message.video.file_id if message.video else message.document.file_id
    finfo = BOT_UPLOADER.get_file(fid)
    dfile = BOT_UPLOADER.download_file(finfo.file_path)

    tpath = "temp_video.mp4"
    with open(tpath, "wb") as nf:
        nf.write(dfile)

    glink, m_id, s_id, e_id = upload_single_file_to_gofile(tpath, series_name, season_name, folder_ep_name, dis_name, GOFILE_TOKEN)
    if os.path.exists(tpath):
        os.remove(tpath)
    if glink:
        save_upload(message.from_user.id, series_name, season_name, db_ep_name, dis_name, glink, m_id, s_id, e_id)
        BOT_UPLOADER.edit_message_text(
            f"✅ تم الرفع والحفظ في Firebase بنجاح!\n\n• الحلقة: `{db_ep_name}`\n• اسم الملف: `{dis_name}`\n• الرابط: {glink}",
            chat_id=sent_msg.chat.id,
            message_id=sent_msg.message_id,
            parse_mode="Markdown",
        )
    else:
        BOT_UPLOADER.edit_message_text("❌ خطأ أثناء الرفع!", chat_id=sent_msg.chat.id, message_id=sent_msg.message_id)


@BOT_UPLOADER.callback_query_handler(
    func=lambda call: call.data == "send_channel_msg_start"
)
def send_channel_msg_start_callback(call):
    if call.from_user.id not in ADMIN_IDS:
        return
    user_states[call.from_user.id] = {"step": "waiting_for_channel_post"}
    markup = types.InlineKeyboardMarkup()
    markup.add(
        types.InlineKeyboardButton("🔙 إلغاء", callback_data="manage_main_menu")
    )
    prompt_text = (
        "📢 **إرسال رسالة للقناة باسم البوت**\n\n"
        "أرسل الآن **نص الرسالة**، أو **صورة مع كابشن**، أو **صورة فقط** ليتم نشرها في القناة:"
    )
    try:
        BOT_UPLOADER.edit_message_text(
            prompt_text,
            chat_id=call.message.chat.id,
            message_id=call.message.message_id,
            reply_markup=markup,
            parse_mode="Markdown",
        )
    except Exception:
        BOT_UPLOADER.send_message(
            call.message.chat.id,
            prompt_text,
            reply_markup=markup,
            parse_mode="Markdown",
        )
    BOT_UPLOADER.answer_callback_query(call.id)


@BOT_UPLOADER.message_handler(
    content_types=["text", "photo"],
    func=lambda m: isinstance(user_states.get(m.from_user.id), dict)
    and user_states.get(m.from_user.id).get("step")
    == "waiting_for_channel_post",
)
def handle_channel_post_text(message):
    if message.from_user.id not in ADMIN_IDS:
        return

    user_states.pop(message.from_user.id, None)

    try:
        if message.content_type == "photo":
            photo_file_id = message.photo[-1].file_id
            caption_text = (message.caption or "").strip()

            if not caption_text:
                BOT_UPLOADER.send_photo(CHANNEL_ID, photo_file_id)
            elif len(caption_text) <= 1024:
                BOT_UPLOADER.send_photo(CHANNEL_ID, photo_file_id, caption=caption_text)
            else:
                BOT_UPLOADER.send_photo(CHANNEL_ID, photo_file_id)
                BOT_UPLOADER.send_message(CHANNEL_ID, caption_text)

            BOT_UPLOADER.reply_to(
                message,
                "✅ **تم نشر الصورة في القناة باسم البوت بنجاح!**",
                reply_markup=main_menu_markup(),
                parse_mode="Markdown",
            )
            return

        post_text = (message.text or "").strip()
        if not post_text:
            BOT_UPLOADER.reply_to(
                message,
                "⚠️ الرسالة فاضية، تم الإلغاء.",
                reply_markup=main_menu_markup(),
            )
            return

        BOT_UPLOADER.send_message(CHANNEL_ID, post_text)
        BOT_UPLOADER.reply_to(
            message,
            "✅ **تم نشر الرسالة في القناة باسم البوت بنجاح!**",
            reply_markup=main_menu_markup(),
            parse_mode="Markdown",
        )
    except Exception as e:
        BOT_UPLOADER.reply_to(
            message,
            f"❌ تعذر إرسال المحتوى للقناة:\n`{e}`",
            reply_markup=main_menu_markup(),
            parse_mode="Markdown",
        )


auto_clean_join_leave = True  # شغال أوتوماتيك من البداية، وتقدر تتحكم فيه من الزرار


@BOT_UPLOADER.message_handler(content_types=["new_chat_members", "left_chat_member"])
def delete_join_leave_messages(message):
    if not auto_clean_join_leave:
        return
    try:
        BOT_UPLOADER.delete_message(message.chat.id, message.message_id)
    except Exception as e:
        print(f"Could not delete service message: {e}")




@BOT_UPLOADER.callback_query_handler(func=lambda call: call.data == "toggle_clean_join_leave")
def toggle_clean_join_leave_callback(call):
    global auto_clean_join_leave
    if call.from_user.id not in ADMIN_IDS:
        return

    auto_clean_join_leave = not auto_clean_join_leave
    status_label = "شغال أوتوماتيك ✅" if auto_clean_join_leave else "مقفول ⏸️"

    BOT_UPLOADER.answer_callback_query(
        call.id,
        f"تم تحديث وضع مسح رسائل الدخول/الخروج: {status_label}",
        show_alert=True,
    )

    try:
        BOT_UPLOADER.edit_message_text(
            f"🚀 **لوحة تحكم الرفع (Firebase + GoFile)**\n• مسح رسائل الدخول/الخروج: **{status_label}**\nاختر العملية المطلوبة:",
            chat_id=call.message.chat.id,
            message_id=call.message.message_id,
            reply_markup=main_menu_markup(),
            parse_mode="Markdown",
        )
    except Exception:
        pass



        
if __name__ == "__main__":
    print("🚀 COLAB UPLOADER BOT RUNNING (FIREBASE + GOFILE)...")
    while True:
        try:
            BOT_UPLOADER.infinity_polling(timeout=60, long_polling_timeout=60)
        except Exception as e:
            print(f"Polling error: {e}")
            time.sleep(5)
