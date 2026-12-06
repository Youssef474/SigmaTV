import datetime
import re
import threading
import time
import urllib.parse
import requests
import telebot
from telebot import types

# ==========================================
# Publisher Bots Core Settings (Tablet 24/7)
# ==========================================
WEBSITE_DOMAIN = "https://sigmatv.vercel.app"
REQUIRED_CHANNEL = "@Sigma1TV"
FIREBASE_DB_URL = "https://sigma1tv-default-rtdb.firebaseio.com"

active_bot_tokens = set()

# كاش مؤقت لبيانات الحلقات لتسريع التنقل بين المواسم والحلقات
_uploads_cache = {"data": [], "ts": 0.0}
_cache_lock = threading.Lock()
UPLOADS_CACHE_TTL = 30.0


def _sanitize_bot_key(name: str) -> str:
  clean = re.sub(r"[^a-zA-Z0-9_-]+", "_", (name or "publisher_bot").strip())
  return clean.strip("_") or "publisher_bot"


def normalize_host_embed(url: str) -> str:
  clean = (url or "").strip()
  if not clean:
    return ""
  d_m = re.search(
      r"(?:dood|ds2play|myvidplay|d0o0d)\.[a-z0-9.-]+/(?:e|d)/([a-zA-Z0-9_-]+)",
      clean,
      re.I,
  )
  if d_m:
    return f"https://dood.to/e/{d_m.group(1)}"
  u_m = re.search(
      r"uqload\.[a-z0-9.-]+/(?:embed-)?([a-zA-Z0-9_-]+)",
      clean,
      re.I,
  )
  if u_m:
    return f"https://uqload.vc/embed-{u_m.group(1)}.html"
  return clean


def track_publisher_activity(bot_key: str, display_name: str, user_id, username: str = "", first_name: str = ""):
  if not user_id:
    return
  uid = str(user_id)
  now_dt = datetime.datetime.now(datetime.timezone.utc)
  now_iso = now_dt.isoformat()
  day_key = now_dt.strftime("%Y-%m-%d")

  base_url = f"{FIREBASE_DB_URL}/publisher_analytics/{bot_key}"
  user_url = f"{base_url}/users/{uid}.json"
  stats_url = f"{base_url}/stats.json"
  daily_url = f"{base_url}/daily/{day_key}.json"

  try:
    existing_user = requests.get(user_url, timeout=8).json()
    prev_msgs = existing_user.get("messages", 0) if isinstance(existing_user, dict) else 0

    user_payload = {
        "user_id": uid,
        "username": username or "",
        "first_name": first_name or "",
        "last_seen": now_iso,
        "messages": prev_msgs + 1,
    }
    if not isinstance(existing_user, dict) or "first_seen" not in existing_user:
      user_payload["first_seen"] = now_iso

    requests.patch(user_url, json=user_payload, timeout=8)

    existing_stats = requests.get(stats_url, timeout=8).json()
    total_msgs = existing_stats.get("total_messages", 0) if isinstance(existing_stats, dict) else 0

    requests.patch(
        stats_url,
        json={
            "display_name": display_name,
            "total_messages": total_msgs + 1,
            "last_active": now_iso,
        },
        timeout=8,
    )

    existing_day = requests.get(daily_url, timeout=8).json()
    day_count = int(existing_day) if isinstance(existing_day, (int, float)) else 0
    requests.put(daily_url, json=day_count + 1, timeout=8)
  except Exception as e:
    print(f"[TRACK_ERR][{bot_key}] {uid}: {e}")


def track_async(bot_key: str, display_name: str, user):
  if not user:
    return
  threading.Thread(
      target=track_publisher_activity,
      args=(
          bot_key,
          display_name,
          getattr(user, "id", None),
          getattr(user, "username", "") or "",
          getattr(user, "first_name", "") or "",
      ),
      daemon=True,
  ).start()


def natural_sort_key(text: str):
  if not text:
    return (1, "", 0, "")
  match = re.search(r"(\d+)", str(text))
  if match:
    num = int(match.group(1))
    prefix = str(text)[: match.start()].strip().lower()
    return (0, prefix, num, str(text).lower())
  return (1, "", 0, str(text).lower())


def episode_sort_key(text: str):
  s = str(text or "")
  s_match = re.search(r"S(\d+)", s, re.IGNORECASE)
  e_match = re.search(r"E(\d+)", s, re.IGNORECASE)

  s_num = int(s_match.group(1)) if s_match else 999999
  e_num = int(e_match.group(1)) if e_match else 999999

  if not s_match and not e_match:
    nums = [int(n) for n in re.findall(r"\d+", s)]
    return (1, nums, s.lower())

  return (0, [s_num, e_num], s.lower())


def build_uploaded_filename(episode_name: str) -> str:
  clean_name = str(episode_name or "Episode").strip()
  if clean_name.lower().endswith(".mp4"):
    return clean_name
  return f"{clean_name}.mp4"


# ==========================================
# Firebase REST API Fetch Functions
# ==========================================
def get_all_uploads(force_refresh: bool = False):
  now = time.time()
  with _cache_lock:
    if (
        not force_refresh
        and _uploads_cache["data"]
        and (now - _uploads_cache["ts"]) < UPLOADS_CACHE_TTL
    ):
      return _uploads_cache["data"]

  try:
    url = f"{FIREBASE_DB_URL}/uploads.json"
    response = requests.get(url, timeout=15)
    if response.status_code == 200 and response.json():
      data_dict = response.json()
      if isinstance(data_dict, dict):
        items = list(data_dict.values())
      elif isinstance(data_dict, list):
        items = [item for item in data_dict if item is not None]
      else:
        items = []

      with _cache_lock:
        _uploads_cache["data"] = items
        _uploads_cache["ts"] = time.time()
      return items
  except Exception as e:
    print(f"⚠️ Firebase Fetch Uploads Error: {e}")

  with _cache_lock:
    return _uploads_cache["data"]


def get_all_publishers():
  try:
    url = f"{FIREBASE_DB_URL}/publishers.json"
    response = requests.get(url, timeout=15)
    if response.status_code == 200 and response.json():
      data_dict = response.json()
      if isinstance(data_dict, dict):
        return list(data_dict.values())
  except Exception as e:
    print(f"⚠️ Firebase Fetch Publishers Error: {e}")
  return []


# ==========================================
# Publisher Bot Instance Runner
# ==========================================
def check_subscription(bot_instance, user_id):
  try:
    member = bot_instance.get_chat_member(REQUIRED_CHANNEL, user_id)
    return member.status in ["member", "administrator", "creator"]
  except Exception:
    return False


def run_publisher_bot(token, dedicated_series):
  if not token or ":" not in token:
    print(f"⚠️ Invalid bot token skipped: {token}")
    return

  pub_bot = telebot.TeleBot(token)
  bot_id_part = token.split(":")[0]
  try:
    me = pub_bot.get_me()
    bot_username = getattr(me, "username", None)
    display_name = f"{dedicated_series} (@{bot_username})" if bot_username else f"{dedicated_series} (#{bot_id_part})"
  except Exception:
    display_name = f"{dedicated_series} (#{bot_id_part})"

  bot_key = _sanitize_bot_key(f"{dedicated_series}_{bot_id_part}")
  print(f"✅ Started Publisher Bot: {display_name}")

  def build_seasons_view(force_refresh: bool = False):
    all_data = get_all_uploads(force_refresh=force_refresh)
    seasons = sorted(
        list(
            set(
                d.get("season_name")
                for d in all_data
                if d.get("series_name", "").strip().lower()
                == dedicated_series.strip().lower()
                and d.get("season_name")
            )
        ),
        key=natural_sort_key,
    )
    if not seasons:
      return (
          f"⚠️ لا توجد مواسم متاحة حالياً لمسلسل ({dedicated_series}).",
          None,
      )
    markup = types.InlineKeyboardMarkup(row_width=1)
    for s in seasons:
      markup.add(
          types.InlineKeyboardButton(
              f"🎬 {s}", callback_data=f"season_{s}"[:64]
          )
      )
    return f"✨ **مسلسل: {dedicated_series}**\nاختر الموسم:", markup

  def send_seasons(bot_inst, chat_id, force_refresh: bool = False):
    text, markup = build_seasons_view(force_refresh=force_refresh)
    bot_inst.send_message(
        chat_id, text, reply_markup=markup, parse_mode="Markdown"
    )

  @pub_bot.message_handler(commands=["start"])
  def pub_start(message):
    track_async(bot_key, display_name, message.from_user)
    if not check_subscription(pub_bot, message.from_user.id):
      markup = types.InlineKeyboardMarkup(row_width=1)
      markup.add(
          types.InlineKeyboardButton(
              "📢 انضم للقناة الرسمية",
              url=f"https://t.me/{REQUIRED_CHANNEL.replace('@', '')}",
          ),
          types.InlineKeyboardButton(
              "🔄 تحقق من الاشتراك", callback_data="verify_sub"
          ),
      )
      pub_bot.reply_to(
          message, "⚠️ يجب الاشتراك في قناة البوت أولاً!", reply_markup=markup
      )
      return
    send_seasons(pub_bot, message.chat.id, force_refresh=True)

  @pub_bot.callback_query_handler(func=lambda call: call.data == "verify_sub")
  def pub_verify(call):
    track_async(bot_key, display_name, call.from_user)
    if check_subscription(pub_bot, call.from_user.id):
      pub_bot.answer_callback_query(
          call.id, "✅ تم التحقق بنجاح!", show_alert=True
      )
      text, markup = build_seasons_view(force_refresh=True)
      try:
        pub_bot.edit_message_text(
            text,
            chat_id=call.message.chat.id,
            message_id=call.message.message_id,
            reply_markup=markup,
            parse_mode="Markdown",
        )
      except Exception:
        try:
          pub_bot.delete_message(call.message.chat.id, call.message.message_id)
        except Exception:
          pass
        send_seasons(pub_bot, call.message.chat.id, force_refresh=True)
    else:
      pub_bot.answer_callback_query(
          call.id, "❌ لم تقم بالانضمام للقناة بعد!", show_alert=True
      )

  @pub_bot.callback_query_handler(
      func=lambda call: call.data.startswith("season_")
  )
  def pub_select_season(call):
    track_async(bot_key, display_name, call.from_user)
    try:
      pub_bot.answer_callback_query(call.id)
    except Exception:
      pass

    s_name = call.data.replace("season_", "")
    all_data = get_all_uploads()
    episodes = sorted(
        [
            d
            for d in all_data
            if d.get("series_name", "").strip().lower()
            == dedicated_series.strip().lower()
            and d.get("season_name") == s_name
        ],
        key=lambda ep: episode_sort_key(ep.get("episode_name", "")),
    )
    markup = types.InlineKeyboardMarkup(row_width=1)
    for ep in episodes:
      etitle = ep.get("episode_name", "Ep")
      raw_stream = ep.get("stream_link") or ep.get("download_link") or ""
      raw_backup = (ep.get("download_link") or raw_stream or "").strip()
      embed_link = normalize_host_embed(raw_stream)
      download_link = normalize_host_embed(raw_backup) or raw_backup or embed_link
      file_name = build_uploaded_filename(etitle)
      ep_id = str(ep.get("id") or "")
      web_url = (
          f"{WEBSITE_DOMAIN}/?id={urllib.parse.quote(ep_id)}"
          f"&stream={urllib.parse.quote(embed_link)}"
          f"&download={urllib.parse.quote(download_link)}"
          f"&name={urllib.parse.quote(file_name)}"
      )
      markup.add(types.InlineKeyboardButton(f"▶️ {etitle}", url=web_url))
    markup.add(
        types.InlineKeyboardButton(
            "🔙 العودة للمواسم", callback_data="back_seasons"
        )
    )

    try:
      pub_bot.edit_message_text(
          f"📺 **الموسم:** {s_name}\nاختر الحلقة:",
          chat_id=call.message.chat.id,
          message_id=call.message.message_id,
          reply_markup=markup,
          parse_mode="Markdown",
      )
    except Exception:
      pass

  @pub_bot.callback_query_handler(func=lambda call: call.data == "back_seasons")
  def pub_back(call):
    track_async(bot_key, display_name, call.from_user)
    try:
      pub_bot.answer_callback_query(call.id)
    except Exception:
      pass

    text, markup = build_seasons_view()
    try:
      pub_bot.edit_message_text(
          text,
          chat_id=call.message.chat.id,
          message_id=call.message.message_id,
          reply_markup=markup,
          parse_mode="Markdown",
      )
    except Exception:
      send_seasons(pub_bot, call.message.chat.id)

  while True:
    try:
      pub_bot.infinity_polling(timeout=60, long_polling_timeout=60)
    except Exception as e:
      print(f"⚠️ Polling error on {display_name}: {e}")
      time.sleep(5)


# ==========================================
# Auto-Sync & Monitor Loop (24/7)
# ==========================================
def sync_and_start_bots():
  while True:
    publishers = get_all_publishers()
    for pub in publishers:
      token = pub.get("token", "").strip()
      series = pub.get("series", "General").strip()
      if token and ":" in token and token not in active_bot_tokens:
        active_bot_tokens.add(token)
        threading.Thread(
            target=run_publisher_bot, args=(token, series), daemon=True
        ).start()
    time.sleep(60)


if __name__ == "__main__":
  print("🚀 TABLET 24/7 PUBLISHER BOTS ENGINE RUNNING (FIREBASE SYNC)...")
  sync_and_start_bots()
