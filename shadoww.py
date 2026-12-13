# language: Python 3.10+
# file: shadoww.py
# target: Termux / Linux / Windows / Railway (spawned by hoster.py)
# deps:
#   pip install telethon yt-dlp gTTS requests
# run:
#   spawned by hoster.py with SHADOW_* env vars
#
# required env:
#   SHADOW_API_ID, SHADOW_API_HASH, SHADOW_PHONE, SHADOW_OWNER_ID
# optional env:
#   SHADOW_SESSION, SHADOW_STATE, SHADOW_DL, SHADOW_TMP

# ============================================================
#  👾  S H A D O W W  —  empire of chaos   [v3]
#  manual auth · persisted state · flood-retry · clean shutdown
# ============================================================

import asyncio
import atexit
import copy
import glob
import io
import json
import logging
import os
import random
import re
import signal
import sys
import time
import traceback
import zipfile
from getpass import getpass
from io import BytesIO
from typing import Dict, Optional, Set

import requests
import yt_dlp
from gtts import gTTS

from telethon import TelegramClient, events, functions, types
from telethon.errors import (
    FloodWaitError, RPCError, SessionPasswordNeededError,
    PhoneCodeInvalidError, PhoneCodeExpiredError,
)
from telethon.tl.functions.channels import CreateChannelRequest
from telethon.tl.functions.messages import ExportChatInviteRequest
from telethon.tl.types import ChatAdminRights

# ------------------------------------------------------------
#  logging
# ------------------------------------------------------------
logging.disable(logging.WARNING)
for _n in ("telethon", "telethon.network", "telethon.network.mtprotosender",
           "telethon.extensions", "telethon.client", "telethon.crypto"):
    logging.getLogger(_n).setLevel(logging.CRITICAL)

LOG = logging.getLogger("shadoww")
LOG.setLevel(logging.INFO)
if not LOG.handlers:
    _h = logging.StreamHandler()
    _h.setFormatter(logging.Formatter("[%(asctime)s] %(levelname)s %(message)s",
                                      datefmt="%H:%M:%S"))
    LOG.addHandler(_h)

# ------------------------------------------------------------
#  config — env-driven (no fallback; hoster must supply)
# ------------------------------------------------------------
API_ID   = int(os.environ["SHADOW_API_ID"])
API_HASH =     os.environ["SHADOW_API_HASH"]
OWNER_ID = int(os.environ["SHADOW_OWNER_ID"])
PHONE    =     os.environ["SHADOW_PHONE"]
BRAND    = "𝐒 𝐇 𝐀 𝐃 𝐎 𝐖 𝐖"

BASE_DIR   = os.path.dirname(os.path.abspath(__file__))
SESSION    = os.environ.get("SHADOW_SESSION", os.path.join(BASE_DIR, "shadoww"))
STATE_FILE = os.environ.get("SHADOW_STATE",   os.path.join(BASE_DIR, "shadow_state.json"))
DL_DIR     = os.environ.get("SHADOW_DL",      os.path.join(BASE_DIR, "downloads"))
TMP_DIR    = os.environ.get("SHADOW_TMP",     os.path.join(BASE_DIR, "temp"))

os.makedirs(DL_DIR, exist_ok=True)
os.makedirs(TMP_DIR, exist_ok=True)

ADD_BOTS_LIST = [
    "shadowspmbot", "shadowspm1bot", "shadowspm2bot", "shadowspm3bot", "shadowspm4bot",
    "shadowspm5bot", "shadowspm6bot", "shadowspm7bot", "shadowspm8bot", "shadowspm9bot",
]

FASTGC_EMOJIS    = ["👾"] * 23
GC_FAST_INTERVAL = 0.30
MSG_CACHE_LIMIT  = 300
SNIPE_LIMIT      = 50
EDIT_LIMIT       = 30

# ------------------------------------------------------------
#  persisted state
# ------------------------------------------------------------
_DEFAULT_STATE = {
    "admins":         [],
    "mutes":          {},
    "gmutes":         [],
    "locks":          [],
    "banner":         None,
    "reply_targets":  [],
    "rr_targets":     [],
    "flag_targets":   [],
    "shadow_targets": [],
    "auto_react":     None,
    "config": {
        "spray_delay": 0.25,
        "raid_delay":  0.25,
        "cooldown":    1.0,
        "debug":       False,
    },
}

class _State:
    def __init__(self, path: str):
        self.path = path
        self.data = copy.deepcopy(_DEFAULT_STATE)
        self.load()

    def load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                disk = json.load(f)
            for k, v in disk.items():
                self.data[k] = v
        except FileNotFoundError:
            pass
        except json.JSONDecodeError:
            LOG.warning("state file corrupt — starting fresh")
        except Exception as e:
            LOG.warning(f"state load failed: {e}")

    def save(self):
        try:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self.path)
        except Exception as e:
            LOG.warning(f"state save failed: {e}")

ST = _State(STATE_FILE)

def _as_int_set(seq):
    out = set()
    for x in seq or []:
        try: out.add(int(x))
        except Exception: pass
    return out

admins: Set[int]         = _as_int_set(ST.data.get("admins"))
global_muted: Set[int]   = _as_int_set(ST.data.get("gmutes"))
group_locks: Set[int]    = _as_int_set(ST.data.get("locks"))
muted_users: Dict[int, Set[int]] = {
    int(k): _as_int_set(v) for k, v in (ST.data.get("mutes") or {}).items()
    if str(k).lstrip("-").isdigit()
}
reply_users: Set[int]       = _as_int_set(ST.data.get("reply_targets"))
rr_users: Set[int]          = _as_int_set(ST.data.get("rr_targets"))
flag_users: Set[int]        = _as_int_set(ST.data.get("flag_targets"))
replyshadow_users: Set[int] = _as_int_set(ST.data.get("shadow_targets"))

menu_banner_msg: Optional[tuple] = tuple(ST.data["banner"]) if ST.data.get("banner") else None
auto_react_emoji: Optional[str]  = ST.data.get("auto_react")

def persist():
    ST.data["admins"]         = sorted(admins)
    ST.data["gmutes"]         = sorted(global_muted)
    ST.data["locks"]          = sorted(group_locks)
    ST.data["mutes"]          = {str(k): sorted(v) for k, v in muted_users.items() if v}
    ST.data["reply_targets"]  = sorted(reply_users)
    ST.data["rr_targets"]     = sorted(rr_users)
    ST.data["flag_targets"]   = sorted(flag_users)
    ST.data["shadow_targets"] = sorted(replyshadow_users)
    ST.data["auto_react"]     = auto_react_emoji
    ST.data["banner"]         = list(menu_banner_msg) if menu_banner_msg else None
    ST.save()

# ------------------------------------------------------------
#  client + runtime state
# ------------------------------------------------------------
bot = TelegramClient(
    SESSION, API_ID, API_HASH,
    auto_reconnect=True, connection_retries=10, retry_delay=2,
    request_retries=5, timeout=30,
)

START_TIME = time.time()

raid_tasks:  Dict[int, asyncio.Task] = {}
spray_tasks: Dict[int, asyncio.Task] = {}
swipe_tasks: Dict[int, asyncio.Task] = {}

snipe_msgs:  Dict[int, Dict[int, dict]] = {}
snipe_cache: Dict[int, list]            = {}
edit_cache:  Dict[int, list]            = {}

CLONE_ACTIVE  = False
LAST_CLONE_ID = None
CLONE_DATA    = {"name": None, "last": None, "bio": None, "photo_bytes": None}

FASTGC_STATE = {"active": False, "template": None, "task": None, "chat_id": None}

_cooldowns: Dict[tuple, float] = {}

# ------------------------------------------------------------
#  message pools
# ------------------------------------------------------------
RAID_MESSAGES = [
    "👾 ʀᴀɴᴅɪ ᴋᴇ ʙᴀᴄʜʜᴇ ᴛᴇʀɪ ᴍᴀᴀ ᴋɪ ᴄʜᴜᴛ ᴍᴇ ᴀᴀɢ ʟᴀɢᴀ ᴅᴜɴɢᴀ 👾",
    "👾 ʜᴀʀ ᴍᴇꜱꜱᴀɢᴇ ᴘᴇ ᴛᴇʀɪ ʙᴇʜᴇɴ ᴋɪ ʏᴀᴀᴅ ᴅɪʟᴀᴛᴀ ʜᴜ 👾",
    "👾 ᴛᴇʀᴇ ʙᴀᴀᴘ ᴋᴀ ɴᴀᴀᴍ ʟᴇᴋᴇ ᴛᴇʀɪ ᴍᴀᴀ ᴋᴏ ᴄʜᴏᴅ ᴅᴜɴɢᴀ 👾",
    "👾 ᴋʏᴀ ʀᴇ ᴄʜᴏᴅᴜ ᴛʏᴘɪɴɢ ʀᴏᴋ ɢᴀʏɪ ᴋʏᴀ ᴛᴇʀɪ 👾",
    "👾 ɴᴀꜱᴀ ꜱᴇ ɴᴇᴡꜱ ᴀᴀʏɪ ᴛᴇʀɪ ᴍᴀᴀ ɢᴀʟɪ ɢᴀʟɪ ᴄʜᴜᴅ ʀᴀʜɪ ʜᴀɪ 👾",
    "👾 ᴛᴇʀɪ ʙᴇʜᴇɴ ᴋɪ ᴘɪᴄ ᴅᴇᴋʜɪ ᴏʀ ʟᴜɴᴅ ᴋʜᴀᴅᴀ ʜᴏ ɢᴀʏᴀ 👾",
    "👾 ᴛᴇʀɪ ᴍᴀᴀ ᴋᴏ ᴍᴇɴᴇ ʀᴀɴᴅɪ ʙᴀɴᴀ ᴋᴇ ᴛᴇʀᴇ ᴄʜᴀᴄʜᴀ ᴋᴇ ꜱᴀᴛʜ ʙᴇᴄʜ ᴅɪʏᴀ 👾",
    "👾 ʙʜᴏꜱᴅɪᴋᴇ ᴛᴇʀɪ ᴍᴀᴀ ᴋᴀ ʙʜᴏꜱᴅᴀ ᴍᴇʀᴀ ʜᴀɪ ᴊᴀʙ ᴄʜᴀʜᴇ ᴄʜᴏᴅ ᴅᴜɴɢᴀ 👾",
    "👾 ᴋʏᴀ ʀᴇ ᴍᴀᴅᴀʀᴄʜᴏᴅ ᴛᴇʀɪ ɢᴀᴀɴᴅ ᴍᴇ ᴍᴇʀᴀ ʟᴜɴᴅ ɢʜᴜꜱᴀ ᴅᴜɴɢᴀ 👾",
    "👾 ᴛᴇʀᴇ ᴋʜᴀɴᴅᴀɴ ᴋɪ ʟᴀꜱʜ ᴋᴏ ɢᴀʟɪ ɢᴀʟɪ ɢʜᴜᴍᴀᴜɴɢᴀ 👾",
    "👾 ᴛᴇʀɪ ᴍᴀᴀ ᴋɪ ᴄʜᴜᴛ ᴍᴇ ᴍᴇʀᴀ ʙᴇᴛᴀ ʜᴀɪ ᴊᴀɴᴛᴀ ʜᴀɪ ᴋʏᴀ 👾",
    "👾 ʀᴀɴᴅɪ ᴋᴇ ʙᴀᴄʜʜᴇ ᴀᴋᴀʟ ᴀᴀᴛɪ ᴛᴏ ʙᴏʟ ᴡʀɴᴀ ᴛᴇʀɪ ɢᴀᴀɴᴅ ᴍᴀᴀʀ ᴅᴜɴɢᴀ 👾",
]

SWIPE_MESSAGES = [
    "👾 ᴛᴇʀɪ ᴍᴀᴀ ᴋᴏ ᴄʜᴏᴅ ᴋᴇ ᴋᴏᴛʜɪ ᴍᴇ ꜰᴇᴋ ᴀᴀᴜɴɢᴀ 👾",
    "👾 ᴛᴇʀɪ ʙᴇʜᴇɴ ᴋɪ ᴄʜᴜᴛ ᴍᴇ ꜱᴜᴘᴇʀᴄᴀʀ ɢʜᴜꜱᴀ ᴅᴜɴɢᴀ 👾",
    "👾 ᴋʏᴀ ʀᴇ ʀᴀɴᴅɪ ᴋᴇ ʀᴇᴘʟʏ ɴᴀʜɪ ᴋᴀʀᴛᴀ 👾",
    "👾 ᴛᴇʀᴀ ʙᴀᴀᴘ ʜᴜ ᴍᴀɪ ᴄʜᴜᴘ ᴋᴀʀ ʀᴀɴᴅɪᴋᴇ 👾",
    "👾 ᴛᴇʀɪ ᴍᴀᴀ ᴋᴀ ʙʜᴏꜱᴅᴀ ᴛᴇʀᴇ ʜᴀᴡᴀʟᴇ ᴋᴀʀ ᴅᴜɴɢᴀ 👾",
    "👾 ᴛᴇʀɪ ᴍᴀᴀ ᴋɪ ᴄʜᴜᴛ ᴍᴇ ᴀᴀɢ ʟᴀɢᴀ ᴋᴇ ʀᴀᴀᴋʜ ᴋᴀʀ ᴅᴜɴɢᴀ 👾",
    "👾 ᴇᴋ ᴍᴇꜱꜱᴀɢᴇ ᴏʀ ᴛᴇʀɪ ᴍᴀᴀ ᴋɪ ʟᴀꜱʜ ɢᴀʟɪ ᴍᴇ ᴘᴀᴅɪ ʜᴏɢɪ 👾",
    "👾 ʀᴀɴᴅɪ ᴋᴇ ʙᴀᴄʜʜᴇ ᴛᴇʀɪ ᴍᴀᴀ ᴋᴏ ᴍᴇɴᴇ ʀᴀɴᴅɪ ʙᴀɴᴀ ᴅɪʏᴀ 👾",
    "👾 ᴛᴇʀɪ ʙᴇʜᴇɴ ᴋɪ ᴄʜᴜᴛ ᴍᴇ ʟᴜɴᴅ ᴅᴀᴀʟ ᴅᴜɴɢᴀ 👾",
    "👾 ᴛᴇʀᴀ ᴋʜᴀɴᴅᴀɴ ᴋʜᴀᴛᴍ ᴛᴇʀɪ ᴍᴀᴀ ꜱᴇ ꜱʜᴜʀᴜ ʜᴏᴛᴀ ʜᴀɪ 👾",
]

reply_list = [
    "ᴄʜᴜᴘ ᴋᴀʀ ʀᴀɴᴅɪ ᴋᴇ 👾", "ᴛᴇʀɪ ᴍᴀᴀ ᴋɪ ᴄʜᴜᴛ ᴍᴇ ᴀᴀɢ 👾",
    "ᴋʏᴀ ʀᴇ ᴄʜᴏᴅᴜ ʀᴇᴘʟʏ ᴅᴇ 👾", "ᴛᴇʀɪ ʙᴇʜᴇɴ ʀᴀɴᴅɪ ʜᴀɪ 👾",
    "ᴛᴇʀᴀ ʙᴀᴀᴘ ʜᴜ ᴍᴀɪ 👾", "ɢᴀᴀɴᴅ ᴍᴀʀᴀ ᴀᴘɴɪ ᴍᴀᴅᴀʀᴄʜᴏᴅ 👾",
    "ꜱʜᴀᴋᴀʟ ᴅᴇᴋʜ ᴀᴘɴɪ 👾", "ᴛᴇʀɪ ᴍᴀᴀ ᴋᴏ ʙʜᴇᴊ ᴍᴇʀᴇ ᴘᴀᴀꜱ 👾",
    "ᴄʜᴜᴅ ᴊᴀ ᴄʜᴜᴘᴄʜᴀᴘ 👾", "ᴛᴇʀɪ ɢᴀᴀɴᴅ ᴍᴇ ʟᴜɴᴅ 👾",
    "ʀᴀɴᴅɪ ᴋᴇ ʙᴀᴄʜʜᴇ 👾", "ᴛᴇʀɪ ᴍᴀᴀ ᴄʜᴜᴅ ʀᴀʜɪ ʜᴀɪ 👾",
    "ᴋʏᴀ ʀᴇ ɢᴀɴᴅᴜ 👾", "ᴛᴇʀᴀ ᴋʜᴀɴᴅᴀɴ ʀᴀɴᴅɪ ᴋʜᴀɴᴀ 👾",
    "ᴀᴀ ᴊᴀ ᴛᴇʀɪ ɢᴀᴀɴᴅ ᴍᴀᴀʀᴜ 👾",
    "oye rndi ke ldke भगा to teri maa चमार जाति ki राँड 🤣🤣🤣🤣🙏🏼🙏🏼🤣🤣🤣🙏🏼🤣🗿🗿🙏🏼🙏🏼🤣🗿🙏🏼🤣🗿🙏🏼🗿🗿",
    "Tri maa ke bosde pr jcb se khudai krwa duga rndyke😂😂🤟💥💥🤟",
    "Try gnd me esa bhala maruga sidha mount everest pe jaakr rukega 💯👋🏼🚀💔😹",
    "चुप कोठे वाली के लड़के-/😂🙌🏼",
    "TERI 𝙈𝘼 𝘾𝙃𝘼𝙈𝙈𝘼𝙆 𝘾𝙃𝘼𝙇𝙇𝙊🤢🔥🤢🤢",
    "भाँगी ke larke tery हिम्मत kese hui rply करने की 💪🏼😂😁😁👍🏼🤸🏼🔥⛔🛺",
    "Tera baap khaye fried rice tri ma chudke bole wow nice😹⚡🔫🔥👑",
    "𝙏𝙀𝙍𝙄 𝙋𝘼𝙂𝘼𝙇 𝙈𝘼𝘼 𝙆𝙄 𝘾𝙃𝙐𝙏𝙏 𝙈𝙀𝙄 𝙂𝘼𝙉𝙉𝙀 𝙆𝘼 𝙅𝙐𝙄𝘾𝙀𝙀𝙀",
    "𝐓ᴇʀɪ 𝐌ᴀᴀ 𝐂ʜᴜᴅᴋᴇ 𝐁ʜᴀᴀɢ 𝐑ᴀʜɪ -> 🏃🏻‍♀️🔥🤸🏻‍♀️🔥🏃🏻‍♀️🔥🤸🏻‍♀️🔥",
    "𝘛𝘦𝘳𝘪 𝘵𝘢𝘬𝘭i maa k𝘦 takle pe 𝘵𝘢𝘱𝘢𝘭𝘪 𝘣𝘢𝘫𝘢𝘶 𝘳𝘯𝘥𝘪𝘬𝘦 😂😂😂👆👆🤣🤣",
]
reply_texts = [
    "ᴛᴇʀɪ ᴍᴀᴀ ᴋɪ ᴄʜᴜᴛ ᴍᴇ ʟᴜɴᴅ ᴅᴀᴀʟ ᴅᴜɴɢᴀ 👾",
    "ᴛᴇʀɪ ʙᴇʜᴇɴ ᴋᴏ ʀᴏᴢ ᴄʜᴏᴅᴛᴀ ʜᴜ ᴍᴀɪ 👾",
    "ᴀᴘɴɪ ᴍᴀᴀ ᴋᴏ ʙᴏʟ ᴋᴇ ᴀᴀ 👾",
    "ᴛᴇʀɪ ᴍᴀᴀ ᴋᴏ ᴍᴇʀᴇ ᴘᴀᴀꜱ ʙʜᴇᴊ 👾",
    "ᴄʜᴜᴘ ᴋᴀʀ ᴡʀɴᴀ ɢᴀᴀɴᴅ ᴍᴀʀ ᴅᴜɴɢᴀ 👾",
    "ᴛᴇʀɪ ᴍᴀᴀ ᴋɪ ɢᴀᴀɴᴅ ᴄʜᴀᴛ ᴅᴜɴɢᴀ 👾",
    "ʟᴜɴᴅ ᴘᴇ ʙᴀɪᴛʜ ᴊᴀ 👾",
    "ᴛᴇʀɪ ᴍᴀᴀ ᴋɪ ᴄʜᴜᴅᴀɪ ᴅᴇᴋʜ ʟᴇ ᴀᴘɴɪ 👾",
    "ɢᴀɴᴅᴜ ᴋᴀʜɪ ᴋᴀ 👾",
    "ꜱʜᴀᴋᴀʟ ꜱᴇ ʜɪ ʀᴀɴᴅɪ ʟᴀɢᴛᴀ ʜᴀɪ 👾",
    "ᴛᴇʀɪ ᴍᴀᴀ ᴋᴏ ꜱᴀᴍʙʜᴀʟ ᴋᴇ ʀᴀᴋʜ 👾",
    "ᴍᴀᴀ ᴄʜᴜᴅᴀ ᴀᴘɴɪ ʏᴀʜᴀ ꜱᴇ 👾",
]
fun_texts = [
    "ᴛᴇʀɪ ᴍᴀᴀ ᴋᴇ ʙʜᴏꜱᴅᴇ ᴍᴇ ᴍᴇʀᴀ ʟᴜɴᴅ ꜰᴀꜱ ɢᴀʏᴀ 👾",
    "ᴋʏᴀ ʀᴇ ᴄʜᴏᴅᴜ ʀᴇᴘʟʏ ɴᴀʜɪ ᴋᴀʀ ʀᴀʜᴀ 👾",
    "ᴛᴇʀɪ ʙᴇʜᴇɴ ᴋᴏ ᴄʜᴏᴅ ᴄʜᴜᴋᴀ ʜᴜ ᴍᴀɪ 👾",
    "ᴀᴘɴɪ ᴍᴀᴀ ᴋɪ ꜱʜᴀᴋᴀʟ ᴅᴇᴋʜ ʟᴇ 👾",
    "ɢᴀᴀɴᴅ ᴍᴀʀᴀ ʟᴇ ᴀᴘɴɪ 👾",
    "ᴋʏᴀ ʀᴇ ʀᴀɴᴅɪ ᴋᴇ ʙᴀᴄʜʜᴇ 👾",
    "ᴄʜᴜᴅ ᴊᴀ ʙʜᴀɪ ᴄʜᴜᴘᴄʜᴀᴘ 👾",
    "ᴛᴇʀɪ ᴍᴀᴀ ᴋɪ ᴄʜᴜᴛ ᴍᴇ ᴀᴀɢ ʟᴀɢᴀ ᴅᴜɴɢᴀ 👾",
]
flag_texts = [
    "ᴛᴇʀɪ ᴍᴀᴀ ᴋɪ ᴄʜᴜᴛ ᴍᴇ ʜᴀᴍʟᴀ ᴋᴀʀ ᴅᴜɴɢᴀ 👾",
    "ᴀᴘɴɪ ᴍᴀᴀ ᴋᴏ ꜱᴀᴍʙʜᴀʟ ᴋᴇ ʀᴀᴋʜ 👾",
    "ʙᴏʟ ᴋʏᴀ ᴘʀᴏʙʟᴇᴍ ʜᴀɪ 👾",
    "ᴋʏᴀ ʀᴇ ɢᴀɴᴅᴜ 👾",
    "ᴍᴀᴀ ᴄʜᴜᴅᴀ ᴀᴘɴɪ 👾",
    "ᴄʜᴜᴅ ᴊᴀ ᴄʜᴜᴘᴄʜᴀᴘ 👾",
    "ᴀᴀ ᴊᴀ ᴛᴇʀɪ ɢᴀᴀɴᴅ ᴍᴀᴀʀᴜ 👾",
    "ᴛᴇʀɪ ʙᴇʜᴇɴ ᴋᴀɪꜱɪ ʜᴀɪ 👾",
]

# ------------------------------------------------------------
#  utilities
# ------------------------------------------------------------
def now() -> float: return time.time()

def is_admin(uid: Optional[int]) -> bool:
    if not uid: return False
    return uid == OWNER_ID or uid in admins

def is_user_muted(chat_id: int, user_id: int) -> bool:
    if user_id in global_muted: return True
    return chat_id in muted_users and user_id in muted_users[chat_id]

def human_uptime(seconds: int) -> str:
    d, r = divmod(seconds, 86400)
    h, r = divmod(r, 3600)
    m, s = divmod(r, 60)
    if d: return f"{d}d {h}h {m}m"
    if h: return f"{h}h {m}m {s}s"
    if m: return f"{m}m {s}s"
    return f"{s}s"

async def safe_edit(event, text: str, **kw):
    if not text: return None
    try:
        return await event.edit(text, **kw)
    except FloodWaitError as fw:
        await asyncio.sleep(fw.seconds + 1)
        try: return await event.edit(text, **kw)
        except Exception: pass
    except Exception:
        pass
    try:
        return await event.reply(text, **kw)
    except Exception:
        return None

async def safe_delete(event):
    try: await event.delete()
    except Exception: pass

async def get_targets(event, arg: str = "") -> Set[int]:
    targets: Set[int] = set()
    if event.is_reply:
        try:
            r = await event.get_reply_message()
            if r and r.sender_id: targets.add(int(r.sender_id))
        except Exception: pass
    if arg:
        for part in arg.strip().split():
            if not part: continue
            if part.lstrip("-").isdigit():
                try: targets.add(int(part)); continue
                except Exception: pass
            try:
                ent = await bot.get_entity(part)
                if ent and getattr(ent, "id", None): targets.add(int(ent.id))
            except Exception: pass
    try:
        me = await bot.get_me(); targets.discard(me.id)
    except Exception: pass
    return targets

async def resolve_bot(username: str):
    for fn in (
        lambda: bot.get_entity(username),
        lambda: bot(functions.contacts.ResolveUsernameRequest(username=username)),
    ):
        try:
            r = await fn()
            if r and getattr(r, "id", None): return r
            if r and getattr(r, "users", None): return r.users[0]
        except Exception: pass
    try:
        async for d in bot.iter_dialogs(limit=300):
            u = d.entity
            un = getattr(u, "username", None)
            if un and un.lower() == username.lower(): return u
    except Exception: pass
    return None

# ------------------------------------------------------------
#  command registry
# ------------------------------------------------------------
commands: Dict[str, dict] = {}

def register_cmd(name, needs_reply=False, group_only=False, cooldown=None):
    def deco(func):
        key = (name or "").lower().strip()
        if not key: raise ValueError("empty command name")
        if key in commands: raise ValueError(f"duplicate command: {key}")
        commands[key] = {
            "func": func, "needs_reply": needs_reply,
            "group_only": group_only, "cooldown": cooldown,
        }
        return func
    return deco

def check_cooldown(uid: int, cmd: str, secs: float) -> bool:
    if secs <= 0: return True
    key = (uid, cmd); t = now()
    if t - _cooldowns.get(key, 0) < secs: return False
    _cooldowns[key] = t
    return True

async def run_with_retry(coro_factory, event, cmd_name: str):
    try:
        return await coro_factory()
    except FloodWaitError as fw:
        LOG.warning(f"[{cmd_name}] flood {fw.seconds}s — retrying")
        await asyncio.sleep(fw.seconds + 1)
        return await coro_factory()
    except asyncio.CancelledError:
        raise
    except RPCError as e:
        await safe_edit(event, f"👾 RPC: {str(e)[:120]}")
    except Exception as e:
        LOG.error(f"[{cmd_name}] {type(e).__name__}: {e}\n{traceback.format_exc()}")
        if ST.data["config"].get("debug"):
            await safe_edit(event, f"👾 {type(e).__name__}: {str(e)[:180]}")
        else:
            await safe_edit(event, f"👾 {type(e).__name__}: {str(e)[:80]}")

# ------------------------------------------------------------
#  menu
# ------------------------------------------------------------
MENU_TEXT = f"""
╔══════════════════════════════╗
      👾   {BRAND}   👾
╚══════════════════════════════╝

╭━━━━━ 👾 𝐀𝐃𝐌𝐈𝐍 ━━━━━╮
┃ 👾 .admins       » admin list
┃ 👾 .addadmin     » add admin
┃ 👾 .deladmin     » remove admin
╰━━━━━━━━━━━━━━━━━━━━╯

╭━━━━━ 👾 𝐂𝐇𝐀𝐓 ━━━━━━╮
┃ 👾 .id           » chat id info
┃ 👾 .chatinfo     » detailed chat
┃ 👾 .gc <name>    » create gc + link
┃ 👾 .pin / .unpin » pin/unpin
┃ 👾 .leave        » leave chat
╰━━━━━━━━━━━━━━━━━━━━╯

╭━━━━━ 👾 𝐌𝐔𝐓𝐄 ━━━━━━╮
┃ 👾 .mute / .unmute    » local
┃ 👾 .gmute / .gunmute  » global
┃ 👾 .mutelist          » status
┃ 👾 .lock / .unlock    » lock gc
╰━━━━━━━━━━━━━━━━━━━━╯

╭━━━━━ 👾 𝐆𝐑𝐎𝐔𝐏 ━━━━━╮
┃ 👾 .purge        » delete msgs
┃ 👾 .throw        » kick user
┃ 👾 .add / .addall / .addbots
╰━━━━━━━━━━━━━━━━━━━━╯

╭━━━━━ 👾 𝐑𝐀𝐈𝐃 ━━━━━━╮
┃ 👾 .reply   / .sreply
┃ 👾 .rr      / .srr
┃ 👾 .flag    / .sflag
┃ 👾 .replyshadow / .sshadow
┃ 👾 .raid    / .sraid
┃ 👾 .swipe   / .sswipe
╰━━━━━━━━━━━━━━━━━━━━╯

╭━━━━━ 👾 𝐒𝐏𝐀𝐌 ━━━━━━╮
┃ 👾 .spray / .dspray
┃ 👾 .fastgc set/stop
╰━━━━━━━━━━━━━━━━━━━━╯

╭━━━━━ 👾 𝐀𝐔𝐓𝐎 ━━━━━━╮
┃ 👾 .ar <emoji> / .sar
╰━━━━━━━━━━━━━━━━━━━━╯

╭━━━━━ 👾 𝐒𝐍𝐈𝐏𝐄 ━━━━━╮
┃ 👾 .snipe / .snipe <n> / .snipe clear
┃ 👾 .edit  / .seen <@user>
╰━━━━━━━━━━━━━━━━━━━━╯

╭━━━━━ 👾 𝐓𝐎𝐎𝐋𝐒 ━━━━━╮
┃ 👾 .dl <url>     » yt/ig/tt dl
┃ 👾 .music <q>    » dl audio
┃ 👾 .voice <txt>  » tts
┃ 👾 .weather <c>  » weather
╰━━━━━━━━━━━━━━━━━━━━╯

╭━━━━━ 👾 𝐏𝐑𝐎𝐅𝐈𝐋𝐄 ━━━╮
┃ 👾 .copy / .normal
╰━━━━━━━━━━━━━━━━━━━━╯

╭━━━━━ 👾 𝐒𝐘𝐒 ━━━━━━━╮
┃ 👾 .ping / .status / .stats / .health
┃ 👾 .backup / .restore / .reload
┃ 👾 .debug on/off
┃ 👾 .stopall
╰━━━━━━━━━━━━━━━━━━━━╯

╭━━━━━ 👾 𝐅𝐔𝐍 ━━━━━━━╮
┃ 👾 .flip / .dice / .info
╰━━━━━━━━━━━━━━━━━━━━╯

      👾 OWNER » SHADOWW 👾
""".strip()

# ------------------------------------------------------------
#  commands — menu / admin
# ------------------------------------------------------------
@register_cmd("menu")
async def cmd_menu(event, _):
    if event.out:
        try: await event.edit(MENU_TEXT)
        except Exception:
            try: await event.reply(MENU_TEXT)
            except Exception: pass
    else:
        await safe_delete(event)
        try: await bot.send_message(event.chat_id, MENU_TEXT)
        except Exception: pass
    if menu_banner_msg:
        c, m = menu_banner_msg
        try:
            msg = await bot.get_messages(c, ids=m)
            if msg and msg.media:
                await bot.send_file(event.chat_id, file=msg.media,
                                    caption=f"👾 {BRAND} 👾")
        except Exception: pass

@register_cmd("admins")
async def cmd_admins(event, _):
    body = "\n".join(f"▸ `{a}`" for a in sorted(admins)) if admins else "▸ none"
    txt = (f"👾━━〔 👾 ᴀᴅᴍɪɴꜱ 〕━━👾\nowner ➤ `{OWNER_ID}`\n\n{body}\n\n"
           f"total ➤ {len(admins)}\n👾━━━━━━━━━━━━━━━━👾")
    await safe_edit(event, txt)

@register_cmd("addadmin", needs_reply=True)
async def cmd_addadmin(event, arg):
    targets = await get_targets(event, arg)
    if not targets: return await safe_edit(event, "Reply or @user / ID")
    added, already = [], []
    for uid in targets:
        if uid == OWNER_ID: continue
        if uid in admins: already.append(str(uid))
        else: admins.add(uid); added.append(str(uid))
    persist()
    parts = []
    if added:   parts.append(f"added: {', '.join(added)}")
    if already: parts.append(f"already: {', '.join(already)}")
    await safe_edit(event, "\n".join(parts) or "No changes")

@register_cmd("deladmin", needs_reply=True)
async def cmd_deladmin(event, arg):
    targets = await get_targets(event, arg)
    if not targets: return await safe_edit(event, "Reply or @user / ID")
    removed, not_admin = [], []
    for uid in targets:
        if uid == OWNER_ID: continue
        if uid in admins: admins.discard(uid); removed.append(str(uid))
        else: not_admin.append(str(uid))
    persist()
    parts = []
    if removed:   parts.append(f"removed: {', '.join(removed)}")
    if not_admin: parts.append(f"not admin: {', '.join(not_admin)}")
    await safe_edit(event, "\n".join(parts) or "No changes")

# ------------------------------------------------------------
#  commands — chat
# ------------------------------------------------------------
@register_cmd("id")
async def cmd_id(event, arg):
    lines = [f"your id ➤ `{event.sender_id}`", f"chat id ➤ `{event.chat_id}`"]
    if event.is_reply:
        try:
            r = await event.get_reply_message()
            if r:
                lines.append(f"reply id ➤ `{r.sender_id}`")
                lines.append(f"msg id ➤ `{r.id}`")
        except Exception: pass
    try:
        chat = await event.get_chat()
        title = getattr(chat, "title", None) or getattr(chat, "first_name", None)
        if title: lines.append(f"title ➤ {title}")
        uname = getattr(chat, "username", None)
        if uname: lines.append(f"username ➤ @{uname}")
    except Exception: pass
    txt = "╭━━━〔 👾 𝙄𝘿 𝙄𝙉𝙁𝙊 👾 〕━━━╮\n"
    txt += "\n".join("┃ " + l for l in lines)
    txt += "\n╰━━━━━━━━━━━━━━━━━━━╯"
    if event.out: await safe_edit(event, txt)
    else: await event.reply(txt)

@register_cmd("chatinfo")
async def cmd_chatinfo(event, _):
    try:
        chat = await event.get_chat()
        if isinstance(chat, types.Channel):
            full = await bot(functions.channels.GetFullChannelRequest(chat.id))
        else:
            full = await bot(functions.messages.GetFullChatRequest(chat_id=chat.id))
        about = getattr(full.full_chat, "about", "") or ""
        members = getattr(full.full_chat, "participants_count", None)
        txt = (f"👾━━〔 ᴄʜᴀᴛ ɪɴꜰᴏ 〕━━👾\n"
               f"▸ id    : `{chat.id}`\n"
               f"▸ title : {getattr(chat, 'title', 'n/a')}\n"
               f"▸ user  : @{getattr(chat, 'username', None) or 'none'}\n"
               f"▸ type  : {type(chat).__name__}\n"
               f"▸ count : {members if members is not None else 'n/a'}\n"
               f"▸ about : {str(about)[:200]}\n"
               f"👾━━━━━━━━━━━━━━━━👾")
        await safe_edit(event, txt)
    except Exception as e:
        await safe_edit(event, f"👾 {str(e)[:100]}")

@register_cmd("pin", needs_reply=True)
async def cmd_pin(event, arg):
    try:
        r = await event.get_reply_message()
        await bot.pin_message(event.chat_id, r.id, notify=False)
        await safe_edit(event, "👾 Pinned")
    except Exception as e:
        await safe_edit(event, f"👾 {str(e)[:80]}")

@register_cmd("unpin")
async def cmd_unpin(event, _):
    try:
        await bot.unpin_message(event.chat_id)
        await safe_edit(event, "👾 Unpinned")
    except Exception as e:
        await safe_edit(event, f"👾 {str(e)[:80]}")

@register_cmd("gc")
async def cmd_gc(event, arg):
    if not arg: return await safe_edit(event, "Use: .gc <name>")
    title = arg.strip()[:128]
    await safe_edit(event, "👾 Creating...")
    try:
        result = await bot(CreateChannelRequest(title=title, about="", megagroup=True))
        new_chat = result.chats[0]
        link = None
        try:
            inv = await bot(ExportChatInviteRequest(peer=new_chat.id))
            link = getattr(inv, "link", None)
        except Exception: pass
        await safe_delete(event)
        conf = (f"👾━━━━━━━━━━━━━━👾\n   👾 ɢᴄ ᴄʀᴇᴀᴛᴇᴅ 👾\n👾━━━━━━━━━━━━━━👾\n\n"
                f"  ▸ ɴᴀᴍᴇ : {title}\n  ▸ ɪᴅ   : `{new_chat.id}`")
        if link: conf += f"\n  ▸ ʟɪɴᴋ : {link}"
        conf += f"\n\n  👾 ᴘᴏᴡᴇʀᴇᴅ ʙʏ {BRAND}"
        try: await bot.send_message(event.chat_id, conf)
        except Exception: pass
    except FloodWaitError as fw:
        await safe_edit(event, f"👾 Flood {fw.seconds}s")
    except Exception as e:
        await safe_edit(event, f"👾 {str(e)[:100]}")

@register_cmd("leave")
async def cmd_leave(event, _):
    try:
        await safe_delete(event)
        await bot(functions.channels.LeaveChannelRequest(channel=event.chat_id))
    except Exception:
        try: await bot.delete_dialog(event.chat_id)
        except Exception: pass

# ------------------------------------------------------------
#  commands — mute
# ------------------------------------------------------------
@register_cmd("mute", needs_reply=True)
async def cmd_mute(event, arg):
    targets = await get_targets(event, arg)
    if not targets: return await safe_edit(event, "Reply or @user / ID")
    chat_id = event.chat_id
    muted_users.setdefault(chat_id, set())
    added, already = [], []
    for uid in targets:
        if uid in muted_users[chat_id]: already.append(str(uid))
        else: muted_users[chat_id].add(uid); added.append(str(uid))
    persist()
    parts = []
    if added:   parts.append(f"👾 muted: {', '.join(added)}")
    if already: parts.append(f"👾 already: {', '.join(already)}")
    await safe_edit(event, "\n".join(parts) or "No changes")

@register_cmd("unmute", needs_reply=True)
async def cmd_unmute(event, arg):
    targets = await get_targets(event, arg)
    if not targets: return await safe_edit(event, "Reply or @user / ID")
    chat_id = event.chat_id
    removed, not_muted = [], []
    for uid in targets:
        if chat_id in muted_users and uid in muted_users[chat_id]:
            muted_users[chat_id].discard(uid); removed.append(str(uid))
        else: not_muted.append(str(uid))
    if chat_id in muted_users and not muted_users[chat_id]:
        muted_users.pop(chat_id, None)
    persist()
    parts = []
    if removed:   parts.append(f"👾 unmuted: {', '.join(removed)}")
    if not_muted: parts.append(f"👾 wasn't muted: {', '.join(not_muted)}")
    await safe_edit(event, "\n".join(parts) or "No changes")

@register_cmd("gmute", needs_reply=True)
async def cmd_gmute(event, arg):
    targets = await get_targets(event, arg)
    if not targets: return await safe_edit(event, "Reply or @user / ID")
    added, already = [], []
    for uid in targets:
        if uid in global_muted: already.append(str(uid))
        else: global_muted.add(uid); added.append(str(uid))
    persist()
    parts = []
    if added:   parts.append(f"👾 global muted: {', '.join(added)}")
    if already: parts.append(f"👾 already: {', '.join(already)}")
    await safe_edit(event, "\n".join(parts) or "No changes")

@register_cmd("gunmute", needs_reply=True)
async def cmd_gunmute(event, arg):
    targets = await get_targets(event, arg)
    if not targets: return await safe_edit(event, "Reply or @user / ID")
    removed, not_muted = [], []
    for uid in targets:
        if uid in global_muted: global_muted.discard(uid); removed.append(str(uid))
        else: not_muted.append(str(uid))
    persist()
    parts = []
    if removed:   parts.append(f"👾 globally unmuted: {', '.join(removed)}")
    if not_muted: parts.append(f"👾 wasn't muted: {', '.join(not_muted)}")
    await safe_edit(event, "\n".join(parts) or "No changes")

@register_cmd("mutelist")
async def cmd_mutelist(event, _):
    txt = "👾━━━ mute panel ━━━👾\n\n👾 this chat:\n"
    local = muted_users.get(event.chat_id, set())
    if local:
        for uid in list(local):
            try:
                u = await bot.get_entity(uid)
                un = f"@{u.username}" if getattr(u, "username", None) else "no username"
                txt += f"▸ `{uid}` ➤ {un}\n"
            except Exception: txt += f"▸ `{uid}`\n"
    else: txt += "▸ none\n"
    txt += "\n👾 global:\n"
    if global_muted:
        for uid in list(global_muted):
            try:
                u = await bot.get_entity(uid)
                un = f"@{u.username}" if getattr(u, "username", None) else "no username"
                txt += f"▸ `{uid}` ➤ {un}\n"
            except Exception: txt += f"▸ `{uid}`\n"
    else: txt += "▸ none\n"
    txt += "\n👾 locked gc:\n"
    if group_locks:
        for gid in list(group_locks):
            try:
                c = await bot.get_entity(gid)
                t = getattr(c, "title", None) or "private"
                txt += f"▸ `{gid}` ➤ {t}\n"
            except Exception: txt += f"▸ `{gid}`\n"
    else: txt += "▸ none\n"
    await safe_edit(event, txt)

@register_cmd("lock", group_only=True)
async def cmd_lock(event, _):
    try:
        perms = await bot.get_permissions(event.chat_id, "me")
        if not perms.is_admin: return await safe_edit(event, "Need admin rights")
    except Exception: return await safe_edit(event, "Permission check failed")
    if event.chat_id in group_locks: return await safe_edit(event, "Already locked")
    group_locks.add(event.chat_id); persist()
    await safe_edit(event, "👾 Group locked")

@register_cmd("unlock", group_only=True)
async def cmd_unlock(event, _):
    try:
        perms = await bot.get_permissions(event.chat_id, "me")
        if not perms.is_admin: return await safe_edit(event, "Need admin rights")
    except Exception: return await safe_edit(event, "Permission check failed")
    if event.chat_id not in group_locks: return await safe_edit(event, "Not locked")
    group_locks.discard(event.chat_id); persist()
    await safe_edit(event, "👾 Group unlocked")

# ------------------------------------------------------------
#  commands — group
# ------------------------------------------------------------
@register_cmd("purge")
async def cmd_purge(event, arg):
    try: count = int(arg) if arg else 50
    except Exception: count = 50
    count = max(1, min(count, 300))
    await safe_edit(event, "Purging...")
    ids = []
    try:
        async for m in bot.iter_messages(event.chat_id, limit=count + 1):
            ids.append(m.id)
    except Exception: pass
    if not ids: return await safe_edit(event, "No messages")
    try:
        await bot.delete_messages(event.chat_id, ids)
    except FloodWaitError as fw:
        await asyncio.sleep(fw.seconds + 1)
        try: await bot.delete_messages(event.chat_id, ids)
        except Exception: pass
    except Exception: pass
    await safe_edit(event, f"Purged: {max(len(ids) - 1, 0)}")

@register_cmd("throw", needs_reply=True, group_only=True)
async def cmd_throw(event, arg):
    targets = await get_targets(event, arg)
    if not targets: return await safe_edit(event, "Reply or @user / id")
    try:
        perms = await bot.get_permissions(event.chat_id, "me")
        if not perms.is_admin: return await safe_edit(event, "Need admin rights")
    except Exception: return await safe_edit(event, "Permission check failed")
    kicked, failed, skipped = [], [], []
    me = await bot.get_me()
    for uid in targets:
        if uid == me.id: skipped.append(str(uid)); continue
        try:
            await bot.kick_participant(event.chat_id, uid); kicked.append(str(uid))
        except Exception: failed.append(str(uid))
    parts = []
    if kicked:  parts.append(f"kicked: {', '.join(kicked)}")
    if failed:  parts.append(f"failed: {', '.join(failed)}")
    if skipped: parts.append(f"skipped: {', '.join(skipped)}")
    await safe_edit(event, "\n".join(parts) or "No changes")

async def _invite_and_promote(chat_id: int, username: str) -> str:
    try:
        ent = await resolve_bot(username)
        if not ent: return "failed"
        try: chat = await bot.get_entity(chat_id)
        except Exception: return "failed"
        is_channel = isinstance(chat, types.Channel)
        is_basic   = isinstance(chat, types.Chat)
        result = "failed"
        if is_channel:
            try:
                await bot(functions.channels.InviteToChannelRequest(
                    channel=chat_id, users=[ent]))
                result = "added"
            except Exception as ie:
                s = str(ie)
                if "USER_ALREADY_PARTICIPANT" in s or "already" in s.lower():
                    result = "already"
                else: return "failed"
        elif is_basic:
            try:
                await bot(functions.messages.AddChatUserRequest(
                    chat_id=chat.id, user_id=ent, fwd_limit=0))
                result = "added"
            except Exception as ie:
                s = str(ie)
                if "USER_ALREADY_PARTICIPANT" in s or "already" in s.lower():
                    result = "already"
                else: return "failed"
        else: return "failed"
        if is_channel:
            try:
                await bot(functions.channels.EditAdminRequest(
                    channel=chat_id, user_id=ent,
                    admin_rights=ChatAdminRights(
                        change_info=True, delete_messages=True, ban_users=True,
                        invite_users=True, pin_messages=True, add_admins=False,
                        anonymous=False, manage_call=True, other=True,
                    ), rank="Bot Admin",
                ))
            except Exception: pass
        elif is_basic:
            try:
                await bot(functions.messages.EditChatAdminRequest(
                    chat_id=chat.id, user_id=ent, is_admin=True))
            except Exception: pass
        return "promoted" if result == "already" else result
    except Exception as e:
        LOG.warning(f"invite {username} failed: {e}")
        return "failed"

async def _add_engine(event, count: int, label: str):
    try:
        perms = await bot.get_permissions(event.chat_id, "me")
        if not perms.is_admin:
            return await safe_edit(event, "Need admin rights")
    except Exception:
        return await safe_edit(event, "Permission check failed")
    await safe_edit(event, f"{label}: {count} bots")
    added = promoted = 0
    failed = []
    for name in ADD_BOTS_LIST[:count]:
        res = await _invite_and_promote(event.chat_id, name)
        if res in ("added", "already"): added += 1
        elif res == "promoted":        added += 1; promoted += 1
        else:                          failed.append(name)
        await asyncio.sleep(0)
    txt = f"{label} done\nadded: {added}\npromoted: {promoted}"
    if failed: txt += f"\nfailed: {', '.join(failed)}"
    await safe_edit(event, txt)

@register_cmd("add",     group_only=True)
async def cmd_add(event, arg):     await _add_engine(event, len(ADD_BOTS_LIST), "add")

@register_cmd("addall",  group_only=True)
async def cmd_addall(event, arg):  await _add_engine(event, len(ADD_BOTS_LIST), "add all")

@register_cmd("addbots", group_only=True)
async def cmd_addbots(event, arg):
    if not arg: return await safe_edit(event, "Use: .addbots <count>")
    try: n = int(arg.strip())
    except Exception: return await safe_edit(event, "Count must be number")
    n = max(1, min(n, len(ADD_BOTS_LIST)))
    await _add_engine(event, n, "addbots")

# ------------------------------------------------------------
#  commands — raid toggles
# ------------------------------------------------------------
async def _toggle_target(event, arg, target_set: Set[int], label: str):
    targets = await get_targets(event, arg)
    if not targets: return await safe_edit(event, "Reply or @user / ID")
    added, already = [], []
    for uid in targets:
        if uid in target_set: already.append(str(uid))
        else: target_set.add(uid); added.append(str(uid))
    persist()
    parts = []
    if added:   parts.append(f"{label} on: {', '.join(added)}")
    if already: parts.append(f"already: {', '.join(already)}")
    await safe_edit(event, "\n".join(parts) or "No changes")

async def _stop_target(event, arg, target_set: Set[int], label: str):
    targets = await get_targets(event, arg)
    if targets:
        stopped, na = [], []
        for uid in targets:
            if uid in target_set: target_set.discard(uid); stopped.append(str(uid))
            else: na.append(str(uid))
        parts = []
        if stopped: parts.append(f"stopped: {', '.join(stopped)}")
        if na:      parts.append(f"not active: {', '.join(na)}")
        txt = "\n".join(parts) or "No changes"
    else:
        target_set.clear(); txt = f"{label} off (all)"
    persist()
    await safe_edit(event, txt)

@register_cmd("reply",       needs_reply=True)
async def cmd_reply(event, arg):       await _toggle_target(event, arg, reply_users,       "reply raid")
@register_cmd("rr",          needs_reply=True)
async def cmd_rr(event, arg):          await _toggle_target(event, arg, rr_users,          "rr")
@register_cmd("flag",        needs_reply=True)
async def cmd_flag(event, arg):        await _toggle_target(event, arg, flag_users,        "flag")
@register_cmd("replyshadow", needs_reply=True)
async def cmd_replyshadow(event, arg): await _toggle_target(event, arg, replyshadow_users, "shadow")
@register_cmd("sreply")
async def cmd_sreply(event, arg):      await _stop_target(event, arg, reply_users,       "reply raid")
@register_cmd("srr")
async def cmd_srr(event, arg):         await _stop_target(event, arg, rr_users,          "rr")
@register_cmd("sflag")
async def cmd_sflag(event, arg):       await _stop_target(event, arg, flag_users,        "flag")
@register_cmd("sshadow")
async def cmd_sshadow(event, arg):     await _stop_target(event, arg, replyshadow_users, "shadow")

# ------------------------------------------------------------
#  commands — raid loops
# ------------------------------------------------------------
async def _raid_worker(chat, reply_to_id: int, chat_id: int):
    try:
        while True:
            for msg in RAID_MESSAGES:
                if chat_id not in raid_tasks: return
                try:
                    await bot.send_message(chat, msg, reply_to=reply_to_id)
                except FloodWaitError as fw:
                    await asyncio.sleep(fw.seconds + 1)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    await asyncio.sleep(0.3)
                await asyncio.sleep(ST.data["config"]["raid_delay"])
    except asyncio.CancelledError:
        return
    finally:
        raid_tasks.pop(chat_id, None)

@register_cmd("raid", needs_reply=True, group_only=True)
async def cmd_raid(event, arg):
    chat_id = event.chat_id
    if chat_id in raid_tasks and not raid_tasks[chat_id].done():
        return await safe_edit(event, "Raid already active")
    reply_msg = await event.get_reply_message()
    try: chat = await event.get_input_chat()
    except Exception: chat = chat_id
    await safe_delete(event)
    raid_tasks[chat_id] = asyncio.create_task(_raid_worker(chat, reply_msg.id, chat_id))

@register_cmd("sraid")
async def cmd_sraid(event, _):
    task = raid_tasks.get(event.chat_id)
    if not task or task.done(): return await safe_edit(event, "No raid running")
    task.cancel(); raid_tasks.pop(event.chat_id, None)
    await safe_edit(event, "👾 Raid stopped")

async def _swipe_worker(chat_id: int, reply_to_id: int):
    try:
        for msg in SWIPE_MESSAGES:
            if chat_id not in swipe_tasks: return
            try:
                await bot.send_message(chat_id, msg, reply_to=reply_to_id)
            except FloodWaitError as fw:
                await asyncio.sleep(fw.seconds + 1)
            except asyncio.CancelledError:
                raise
            except Exception:
                await asyncio.sleep(0.3)
            await asyncio.sleep(0.25)
    except asyncio.CancelledError:
        return
    finally:
        swipe_tasks.pop(chat_id, None)

@register_cmd("swipe", needs_reply=True, group_only=True)
async def cmd_swipe(event, arg):
    chat_id = event.chat_id
    if chat_id in swipe_tasks and not swipe_tasks[chat_id].done():
        return await safe_edit(event, "Swipe already running")
    reply_msg = await event.get_reply_message()
    await safe_delete(event)
    swipe_tasks[chat_id] = asyncio.create_task(_swipe_worker(chat_id, reply_msg.id))

@register_cmd("sswipe")
async def cmd_sswipe(event, _):
    task = swipe_tasks.get(event.chat_id)
    if not task or task.done(): return await safe_edit(event, "No swipe running")
    task.cancel(); swipe_tasks.pop(event.chat_id, None)
    await safe_edit(event, "👾 Swipe stopped")

# ------------------------------------------------------------
#  commands — spam
# ------------------------------------------------------------
@register_cmd("spray")
async def cmd_spray(event, arg):
    if not arg: return await safe_edit(event, "Use: .spray <text>")
    chat = event.chat_id; arg = arg[:4000]
    if chat in spray_tasks and not spray_tasks[chat].done():
        return await safe_edit(event, "Spray already active")
    async def loop():
        try:
            while True:
                if chat not in spray_tasks: break
                try: await bot.send_message(chat, arg)
                except FloodWaitError as fw:
                    await asyncio.sleep(fw.seconds + 1)
                except asyncio.CancelledError: raise
                except RPCError: break
                except Exception: await asyncio.sleep(0.3)
                await asyncio.sleep(ST.data["config"]["spray_delay"])
        except asyncio.CancelledError:
            pass
        finally:
            spray_tasks.pop(chat, None)
    spray_tasks[chat] = asyncio.create_task(loop())
    await safe_edit(event, f"Spray started\n{arg[:40]}")

@register_cmd("dspray")
async def cmd_dspray(event, _):
    task = spray_tasks.get(event.chat_id)
    if not task: return await safe_edit(event, "No spray active")
    task.cancel(); spray_tasks.pop(event.chat_id, None)
    await safe_edit(event, "Spray stopped")

# ------------------------------------------------------------
#  commands — fastgc
# ------------------------------------------------------------
async def _fast_title(chat_id, title: str) -> bool:
    t = (title or "").strip()[:255]
    if not t: return False
    try:
        await bot(functions.channels.EditTitleRequest(channel=chat_id, title=t)); return True
    except Exception:
        try:
            await bot(functions.messages.EditChatTitleRequest(chat_id=chat_id, title=t)); return True
        except Exception: return False

async def _fastgc_loop(chat_id: int):
    try:
        while FASTGC_STATE.get("active"):
            tpl = FASTGC_STATE.get("template")
            if not tpl: break
            new = tpl.replace("{emoji}", random.choice(FASTGC_EMOJIS))
            ok = await _fast_title(chat_id, new)
            await asyncio.sleep(GC_FAST_INTERVAL if ok else 1.0)
    except asyncio.CancelledError:
        return
    except Exception as e:
        LOG.warning(f"fastgc loop: {e}")

@register_cmd("fastgc")
async def cmd_fastgc(event, arg):
    if not arg: return await safe_edit(event, "Use: .fastgc set <template {emoji}> | .fastgc stop")
    arg = arg.strip()
    if arg.startswith("set "):
        tpl = arg[4:].strip()
        if "{emoji}" not in tpl: return await safe_edit(event, "Template must contain {emoji}")
        FASTGC_STATE["active"]   = True
        FASTGC_STATE["template"] = tpl
        FASTGC_STATE["chat_id"]  = event.chat_id
        old = FASTGC_STATE.get("task")
        if old and not old.done(): old.cancel()
        FASTGC_STATE["task"] = asyncio.create_task(_fastgc_loop(event.chat_id))
        return await safe_edit(event, "FastGC started")
    if arg == "stop":
        FASTGC_STATE["active"]   = False
        FASTGC_STATE["template"] = None
        old = FASTGC_STATE.get("task")
        if old: old.cancel()
        FASTGC_STATE["task"] = None
        return await safe_edit(event, "FastGC stopped")
    return await safe_edit(event, "Use: .fastgc set <template {emoji}> | .fastgc stop")

# ------------------------------------------------------------
#  commands — auto react
# ------------------------------------------------------------
@register_cmd("ar")
async def cmd_ar(event, arg):
    global auto_react_emoji
    if not arg: return await safe_edit(event, "Use: .ar <emoji>")
    emoji = arg.strip()
    if len(emoji) > 8: return await safe_edit(event, "Emoji too long")
    auto_react_emoji = emoji; persist()
    await safe_edit(event, f"Auto-react on ➤ {emoji}")

@register_cmd("sar")
async def cmd_sar(event, _):
    global auto_react_emoji
    if auto_react_emoji is None: return await safe_edit(event, "Not active")
    auto_react_emoji = None; persist()
    await safe_edit(event, "Auto-react off")

# ------------------------------------------------------------
#  commands — snipe / edit / seen
# ------------------------------------------------------------
@register_cmd("snipe")
async def cmd_snipe(event, arg):
    chat_id = event.chat_id
    arg = (arg or "").strip().lower()
    if arg == "clear":
        snipe_cache.pop(chat_id, None)
        return await safe_edit(event, "👾 Snipe cache cleared")
    limit = 1
    if arg.isdigit(): limit = max(1, min(int(arg), 10))
    cache = snipe_cache.get(chat_id, [])
    if not cache: return await safe_edit(event, "👾 No deleted messages yet")
    lines = []
    for e in cache[-limit:]:
        name = e.get("name", "?"); text = e.get("text", "")[:250]
        lines.append(f"👾 {name}\n{text}")
    txt = "👾 ꜱɴɪᴘᴇᴅ 👾\n\n" + "\n\n━━━━━━━━━━\n\n".join(lines)
    if event.out: await safe_edit(event, txt)
    else: await event.reply(txt)

@register_cmd("edit")
async def cmd_edit(event, arg):
    chat_id = event.chat_id
    limit = 1
    if arg and arg.strip().isdigit():
        limit = max(1, min(int(arg.strip()), 10))
    cache = edit_cache.get(chat_id, [])
    if not cache: return await safe_edit(event, "👾 No edited messages yet")
    lines = []
    for e in cache[-limit:]:
        name = e.get("name", "?")
        old  = e.get("old", "")[:200]
        new  = e.get("new", "")[:200]
        lines.append(f"👾 {name}\n· was: {old}\n· now: {new}")
    txt = "👾 ᴇᴅɪᴛᴇᴅ 👾\n\n" + "\n\n━━━━━━━━━━\n\n".join(lines)
    if event.out: await safe_edit(event, txt)
    else: await event.reply(txt)

@register_cmd("seen")
async def cmd_seen(event, arg):
    targets = await get_targets(event, arg)
    if not targets: return await safe_edit(event, "Reply / @user / ID")
    uid = next(iter(targets))
    cache = snipe_msgs.get(event.chat_id, {})
    hits = [v for v in cache.values() if v.get("sender") == uid]
    if not hits: return await safe_edit(event, "No recent messages from that user")
    last = max(hits, key=lambda x: x["time"])
    dt = int(now() - last["time"])
    txt = (f"👾 ʟᴀꜱᴛ ꜱᴇᴇɴ\n"
           f"▸ user : {last.get('name', uid)}\n"
           f"▸ ago  : {human_uptime(dt)}\n"
           f"▸ text : {last.get('text', '')[:300]}")
    await safe_edit(event, txt)

# ------------------------------------------------------------
#  commands — download
# ------------------------------------------------------------
@register_cmd("dl")
async def cmd_dl(event, arg):
    if not arg: return await safe_edit(event, "Use: .dl <url>")
    url = arg.strip()
    if not url.startswith(("http://", "https://")): url = "https://" + url
    await safe_edit(event, "👾 Downloading...")
    async def dl_task():
        try:
            loop = asyncio.get_event_loop()
            base = os.path.join(DL_DIR, f"dl_{event.id}_{int(time.time())}")
            opts = {
                "format": "best[filesize<80M]/best",
                "outtmpl": f"{base}.%(ext)s",
                "quiet": True, "no_warnings": True,
                "nocheckcertificate": True, "retries": 5,
                "noplaylist": False, "ignoreerrors": True,
                "source_address": "0.0.0.0",
                "user_agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                               "AppleWebKit/537.36 (KHTML, like Gecko) "
                               "Chrome/120.0.0.0 Safari/537.36"),
            }
            def run():
                with yt_dlp.YoutubeDL(opts) as ydl:
                    return ydl.extract_info(url, download=True)
            info = await loop.run_in_executor(None, run)
            files = glob.glob(f"{base}.*")
            files = [f for f in files if not f.endswith((".part", ".ytdl"))]
            if not files: return await safe_edit(event, "👾 Download failed")
            caption = f"👾 {BRAND} 👾"
            if isinstance(info, dict):
                title = info.get("title") or info.get("description") or ""
                if title: caption += f"\n\n{title[:150]}"
            sent = 0
            for f in files:
                try:
                    await bot.send_file(event.chat_id, f,
                                        caption=caption if sent == 0 else "")
                    sent += 1
                except Exception: pass
            for f in files:
                try: os.remove(f)
                except Exception: pass
            await safe_delete(event)
        except Exception as e:
            LOG.warning(f"dl: {e}")
            await safe_edit(event, f"👾 {str(e)[:120]}")
    asyncio.create_task(dl_task())

@register_cmd("music")
async def cmd_music(event, arg):
    if not arg: return await safe_edit(event, "Use: .music <song>")
    query = arg.strip()
    await safe_edit(event, f"Searching: {query}")
    async def dl_task():
        try:
            loop = asyncio.get_event_loop()
            opts = {
                "format": "bestaudio[abr<=128]/bestaudio",
                "outtmpl": os.path.join(TMP_DIR, "vn_%(id)s.%(ext)s"),
                "quiet": True, "default_search": "ytsearch1",
                "noplaylist": True, "retries": 2,
            }
            def run():
                with yt_dlp.YoutubeDL(opts) as ydl:
                    return ydl.extract_info(query, download=True)
            info = await loop.run_in_executor(None, run)
            if "entries" in info: info = info["entries"][0]
            vid = info.get("id"); title = info.get("title") or query
            dur = info.get("duration") or 0
            dtext = f"{dur // 60}:{dur % 60:02d}"
            files = glob.glob(os.path.join(TMP_DIR, f"vn_{vid}.*"))
            if not files: return await safe_edit(event, "Download failed")
            src = files[0]
            clean = re.sub(r"[^\w\s-]", "", title).strip()[:40] or "audio"
            new = os.path.join(TMP_DIR, f"{clean}.ogg")
            try: os.rename(src, new)
            except Exception: new = src
            await safe_edit(event, f"Sending: {clean}")
            await bot.send_file(event.chat_id, new, voice_note=True,
                                caption=f"Music\n{clean}\n{dtext}")
            try: os.remove(new)
            except Exception: pass
            await safe_delete(event)
        except Exception as e:
            LOG.warning(f"music: {e}")
            await safe_edit(event, f"Music error: {str(e)[:80]}")
    asyncio.create_task(dl_task())

@register_cmd("voice")
async def cmd_voice(event, arg):
    if not arg: return await safe_edit(event, "Use: .voice <text>")
    await safe_edit(event, "Generating...")
    fname = os.path.join(TMP_DIR, f"voice_{int(time.time())}.mp3")
    try:
        gTTS(text=arg[:5000], lang="hi", slow=False).save(fname)
    except Exception as e:
        return await safe_edit(event, f"Voice failed: {str(e)[:60]}")
    try:
        if event.out:
            await safe_delete(event)
            await bot.send_file(event.chat_id, fname, caption=f"👾 {BRAND} 👾")
        else:
            await event.reply(file=fname, message=f"👾 {BRAND} 👾")
    finally:
        try: os.remove(fname)
        except Exception: pass

# ------------------------------------------------------------
#  commands — weather
# ------------------------------------------------------------
@register_cmd("weather")
async def cmd_weather(event, arg):
    if not arg: return await safe_edit(event, "Use: .weather <city>")
    await safe_edit(event, "Fetching...")
    try:
        geo = requests.get(
            f"https://geocoding-api.open-meteo.com/v1/search?name={arg}&count=1",
            timeout=8).json()
    except Exception:
        return await safe_edit(event, "Geocode failed")
    if not geo.get("results"): return await safe_edit(event, "City not found")
    r = geo["results"][0]
    city = r.get("name"); country = r.get("country", ""); admin = r.get("admin1", "")
    try:
        w = requests.get(
            f"https://api.open-meteo.com/v1/forecast?latitude={r['latitude']}"
            f"&longitude={r['longitude']}&current_weather=true",
            timeout=8).json()
    except Exception:
        return await safe_edit(event, "Weather fetch failed")
    cw = w.get("current_weather")
    if not cw: return await safe_edit(event, "No data")
    temp = cw.get("temperature"); wind = cw.get("windspeed")
    code = cw.get("weathercode", 0)
    cond_map = {
        0: "Clear Sky",
        **{c: "Partly Cloudy" for c in (1, 2, 3)},
        **{c: "Foggy" for c in (45, 48)},
        **{c: "Drizzle" for c in (51, 53, 55, 56, 57)},
        **{c: "Rainy" for c in (61, 63, 65, 66, 67)},
        **{c: "Snowy" for c in (71, 73, 75, 77)},
        **{c: "Rain Showers" for c in (80, 81, 82)},
        **{c: "Snow Showers" for c in (85, 86)},
        **{c: "Thunderstorm" for c in (95, 96, 99)},
    }
    cond = cond_map.get(code, "Unknown")
    loc = city
    if admin: loc += f", {admin}"
    if country: loc += f", {country}"
    txt = (f"👾━━〔 👾 weather 👾 〕━━👾\n\n"
           f"▸ location  : {loc}\n"
           f"▸ condition : {cond}\n"
           f"▸ temp      : {temp}°C\n"
           f"▸ wind      : {wind} km/h\n\n"
           f"👾━━ {BRAND} ━━👾")
    if event.out: await safe_edit(event, txt)
    else: await event.reply(txt)

# ------------------------------------------------------------
#  commands — profile clone
# ------------------------------------------------------------
@register_cmd("copy")
async def cmd_copy(event, args):
    global CLONE_DATA, CLONE_ACTIVE, LAST_CLONE_ID
    reply = await event.get_reply_message()
    target = None
    if reply:
        try:
            if reply.sender_id: target = await bot.get_entity(reply.sender_id)
        except Exception: pass
        if not target and getattr(reply, "fwd_from", None):
            try:
                fid = reply.fwd_from.from_id
                if fid: target = await bot.get_entity(fid)
            except Exception: pass
    if not target and args:
        try: target = await bot.get_entity(args.strip())
        except Exception: pass
    if not target: return await safe_edit(event, "Reply / @user / ID")
    me = await bot.get_me()
    if target.id == me.id: return await safe_edit(event, "Cannot clone self")
    if CLONE_ACTIVE and LAST_CLONE_ID == target.id:
        return await safe_edit(event, "Already cloned")
    await safe_edit(event, "Cloning...")
    if not CLONE_ACTIVE:
        try:
            full = await bot(functions.users.GetFullUserRequest(me.id))
            CLONE_DATA["name"] = me.first_name
            CLONE_DATA["last"] = me.last_name
            CLONE_DATA["bio"]  = full.full_user.about
            try:
                dp = await bot.download_profile_photo("me", file=bytes, download_big=True)
                if dp:
                    b = BytesIO(dp); b.name = "orig.jpg"
                    CLONE_DATA["photo_bytes"] = b
                else:
                    CLONE_DATA["photo_bytes"] = None
            except Exception:
                CLONE_DATA["photo_bytes"] = None
            CLONE_ACTIVE = True
        except Exception: pass
    try:
        await bot(functions.account.UpdateProfileRequest(
            first_name=target.first_name or "",
            last_name=target.last_name or ""))
    except FloodWaitError as fw:
        await asyncio.sleep(fw.seconds + 1)
    except Exception: pass
    try:
        tfull = await bot(functions.users.GetFullUserRequest(target.id))
        b = (tfull.full_user.about or "").encode("utf-16", "surrogatepass")\
                                          .decode("utf-16", "ignore").strip()[:70]
        await bot(functions.account.UpdateProfileRequest(about=""))
        await asyncio.sleep(0.4)
        await bot(functions.account.UpdateProfileRequest(about=b))
    except Exception: pass
    try:
        f = await bot.download_profile_photo(target, file=bytes, download_big=True)
        if f:
            b = BytesIO(f); b.name = "clone.jpg"
            up = await bot.upload_file(b)
            try:
                cur = await bot.get_profile_photos("me", limit=1)
                if cur:
                    await bot(functions.photos.DeletePhotosRequest(id=[cur[0]]))
            except Exception: pass
            await bot(functions.photos.UploadProfilePhotoRequest(file=up))
    except FloodWaitError as fw:
        await asyncio.sleep(fw.seconds + 1)
    except Exception: pass
    LAST_CLONE_ID = target.id
    await safe_edit(event, "Clone complete")

@register_cmd("normal")
async def cmd_normal(event, _):
    global CLONE_DATA, CLONE_ACTIVE, LAST_CLONE_ID
    if not CLONE_ACTIVE: return await safe_edit(event, "No clone active")
    try:
        await bot(functions.account.UpdateProfileRequest(
            first_name=CLONE_DATA.get("name") or "",
            last_name=CLONE_DATA.get("last") or ""))
    except Exception: pass
    try:
        await bot(functions.account.UpdateProfileRequest(about=""))
        await asyncio.sleep(0.4)
        await bot(functions.account.UpdateProfileRequest(about=CLONE_DATA.get("bio") or ""))
    except Exception: pass
    try:
        cur = await bot.get_profile_photos("me", limit=1)
        if cur:
            await bot(functions.photos.DeletePhotosRequest(id=[cur[0]]))
        if CLONE_DATA.get("photo_bytes"):
            b = CLONE_DATA["photo_bytes"]; b.name = "restore.jpg"
            up = await bot.upload_file(b)
            await bot(functions.photos.UploadProfilePhotoRequest(file=up))
    except Exception: pass
    CLONE_ACTIVE = False; LAST_CLONE_ID = None
    CLONE_DATA = {"name": None, "last": None, "bio": None, "photo_bytes": None}
    await safe_edit(event, "Original restored")

# ------------------------------------------------------------
#  commands — system
# ------------------------------------------------------------
@register_cmd("ping")
async def cmd_ping(event, _):
    t0 = time.perf_counter()
    await safe_edit(event, "👾 ping...")
    t1 = time.perf_counter()
    await safe_edit(event, f"👾 pong ➤ `{round((t1 - t0) * 1000)} ms`")

@register_cmd("status")
async def cmd_status(event, _):
    uptime = max(0, int(now() - START_TIME))
    local_muted = sum(len(s) for s in muted_users.values())
    txt = (f"👾━━━ status ━━━👾\n"
           f"▸ uptime : {human_uptime(uptime)}\n"
           f"▸ admins : {len(admins)}\n"
           f"▸ muted  : {local_muted} local / {len(global_muted)} global\n"
           f"▸ raids  : {len(raid_tasks)}\n"
           f"▸ sprays : {len(spray_tasks)}\n"
           f"▸ swipes : {len(swipe_tasks)}\n"
           f"▸ mode   : operational\n"
           f"👾━━━━━━━━━━━━━━👾")
    await safe_edit(event, txt)

@register_cmd("stats")
async def cmd_stats(event, _):
    me = await bot.get_me()
    uptime = max(0, int(now() - START_TIME))
    txt = (f"👾━━━ stats ━━━👾\n"
           f"▸ account : {me.first_name} (@{me.username or 'none'})\n"
           f"▸ user id : `{me.id}`\n"
           f"▸ uptime  : {human_uptime(uptime)}\n"
           f"▸ cmds    : {len(commands)}\n"
           f"▸ chats   : {len(snipe_msgs)} cached\n"
           f"▸ snipes  : {sum(len(v) for v in snipe_cache.values())}\n"
           f"▸ edits   : {sum(len(v) for v in edit_cache.values())}\n"
           f"👾━━━━━━━━━━━━━━👾")
    await safe_edit(event, txt)

@register_cmd("health")
async def cmd_health(event, _):
    results = []
    t0 = time.perf_counter()
    try:
        await bot.get_me(); tg = round((time.perf_counter() - t0) * 1000)
        results.append(f"▸ telegram : `{tg} ms`")
    except Exception as e:
        results.append(f"▸ telegram : FAIL ({str(e)[:40]})")
    t0 = time.perf_counter()
    try:
        requests.get("https://api.open-meteo.com/v1/forecast?latitude=0&longitude=0"
                     "&current_weather=true", timeout=5)
        w = round((time.perf_counter() - t0) * 1000)
        results.append(f"▸ weather  : `{w} ms`")
    except Exception as e:
        results.append(f"▸ weather  : FAIL ({str(e)[:40]})")
    try:
        import yt_dlp as _y
        results.append(f"▸ yt-dlp   : {_y.version.__version__}")
    except Exception:
        results.append("▸ yt-dlp   : FAIL")
    txt = "👾━━━ health ━━━👾\n" + "\n".join(results) + "\n👾━━━━━━━━━━━━━👾"
    await safe_edit(event, txt)

@register_cmd("backup")
async def cmd_backup(event, _):
    try:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("shadow_state.json",
                       json.dumps(ST.data, ensure_ascii=False, indent=2))
        buf.seek(0)
        buf.name = f"shadow_backup_{int(now())}.zip"
        await bot.send_file(event.chat_id, buf, caption=f"👾 {BRAND} backup 👾")
    except Exception as e:
        await safe_edit(event, f"Backup failed: {str(e)[:80]}")

@register_cmd("restore", needs_reply=True)
async def cmd_restore(event, _):
    reply = await event.get_reply_message()
    if not reply or not reply.media:
        return await safe_edit(event, "Reply to a backup zip")
    try:
        raw = await reply.download_media(file=bytes)
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            data = json.loads(z.read("shadow_state.json").decode("utf-8"))
        ST.data = {**_DEFAULT_STATE, **data}
        ST.save()
        _reload_globals()
        await safe_edit(event, "👾 Restored")
    except Exception as e:
        await safe_edit(event, f"Restore failed: {str(e)[:80]}")

@register_cmd("reload")
async def cmd_reload(event, _):
    ST.load()
    _reload_globals()
    await safe_edit(event, "👾 Reloaded from disk")

def _reload_globals():
    global admins, global_muted, group_locks, muted_users
    global reply_users, rr_users, flag_users, replyshadow_users
    global menu_banner_msg, auto_react_emoji
    admins = _as_int_set(ST.data.get("admins"))
    global_muted = _as_int_set(ST.data.get("gmutes"))
    group_locks  = _as_int_set(ST.data.get("locks"))
    muted_users  = {int(k): _as_int_set(v)
                    for k, v in (ST.data.get("mutes") or {}).items()
                    if str(k).lstrip("-").isdigit()}
    reply_users       = _as_int_set(ST.data.get("reply_targets"))
    rr_users          = _as_int_set(ST.data.get("rr_targets"))
    flag_users        = _as_int_set(ST.data.get("flag_targets"))
    replyshadow_users = _as_int_set(ST.data.get("shadow_targets"))
    menu_banner_msg = tuple(ST.data["banner"]) if ST.data.get("banner") else None
    auto_react_emoji = ST.data.get("auto_react")

@register_cmd("debug")
async def cmd_debug(event, arg):
    arg = (arg or "").strip().lower()
    if arg not in ("on", "off"):
        state = "on" if ST.data["config"].get("debug") else "off"
        return await safe_edit(event, f"👾 debug is {state}")
    ST.data["config"]["debug"] = (arg == "on"); ST.save()
    await safe_edit(event, f"👾 debug {arg}")

@register_cmd("banner", needs_reply=True)
async def cmd_banner(event, _):
    global menu_banner_msg
    reply = await event.get_reply_message()
    if not reply or not reply.media:
        return await safe_edit(event, "Reply to a photo/video")
    await safe_edit(event, "Saving...")
    try:
        try:
            saved = await reply.forward_to("me")
        except Exception:
            raw = await reply.download_media(file=bytes)
            if not raw: return await safe_edit(event, "Download failed")
            bio = BytesIO(raw); bio.name = "banner"
            saved = await bot.send_file("me", bio)
        menu_banner_msg = (saved.chat_id, saved.id); persist()
        await safe_edit(event, f"Banner set id: {saved.id}")
    except Exception as e:
        await safe_edit(event, f"👾 {str(e)[:80]}")

@register_cmd("rembanner")
async def cmd_rembanner(event, _):
    global menu_banner_msg
    if not menu_banner_msg: return await safe_edit(event, "No banner set")
    c, m = menu_banner_msg
    try:
        try: await bot.delete_messages(c, [m])
        except Exception: pass
        menu_banner_msg = None; persist()
        await safe_edit(event, "Banner removed")
    except Exception as e:
        await safe_edit(event, f"👾 {str(e)[:80]}")

@register_cmd("stopall")
async def cmd_stopall(event, _):
    global auto_react_emoji
    stopped = []
    for name, tasks in (("raid", raid_tasks), ("spray", spray_tasks), ("swipe", swipe_tasks)):
        had = bool(tasks)
        for c in list(tasks.keys()):
            try: tasks[c].cancel()
            except Exception: pass
            tasks.pop(c, None)
        if had: stopped.append(name)
    if reply_users:       reply_users.clear();       stopped.append("reply")
    if rr_users:          rr_users.clear();          stopped.append("rr")
    if flag_users:        flag_users.clear();        stopped.append("flag")
    if replyshadow_users: replyshadow_users.clear(); stopped.append("shadow")
    if auto_react_emoji:  auto_react_emoji = None;   stopped.append("ar")
    if group_locks:       group_locks.clear();       stopped.append("locks")
    if muted_users:       muted_users.clear();       stopped.append("mutes")
    if global_muted:      global_muted.clear();      stopped.append("gmutes")
    if FASTGC_STATE.get("active"):
        FASTGC_STATE["active"] = False
        FASTGC_STATE["template"] = None
        t = FASTGC_STATE.get("task")
        if t: t.cancel()
        FASTGC_STATE["task"] = None
        stopped.append("fastgc")
    persist()
    txt = ("👾 Everything stopped\n" + ", ".join(stopped)) if stopped else "👾 Nothing was active"
    await safe_edit(event, txt)

# ------------------------------------------------------------
#  commands — fun
# ------------------------------------------------------------
@register_cmd("flip")
async def cmd_flip(event, _):
    await safe_edit(event, f"👾 flip ➤ {random.choice(['heads', 'tails'])}")

@register_cmd("dice")
async def cmd_dice(event, _):
    await safe_edit(event, f"👾 dice ➤ {random.randint(1, 6)}")

@register_cmd("info")
async def cmd_info(event, arg):
    target = None
    if event.is_reply:
        try:
            r = await event.get_reply_message()
            if r and r.sender_id: target = r.sender_id
        except Exception: pass
    elif arg:
        try:
            ent = await bot.get_entity(arg); target = ent.id
        except Exception:
            return await safe_edit(event, "Could not find user")
    if not target: return await safe_edit(event, "Reply or give @username / id")
    try:
        user = await bot.get_entity(target)
        if getattr(user, "deleted", False):
            return await safe_edit(event, "Deleted account")
        full = await bot(functions.users.GetFullUserRequest(user.id))
        bio = full.full_user.about or "no bio"
        un = f"@{user.username}" if getattr(user, "username", None) else "no username"
        txt = (f"👾 user info\n\n"
               f"▸ id       ➤ `{user.id}`\n"
               f"▸ name     ➤ {user.first_name or ''} {user.last_name or ''}\n"
               f"▸ username ➤ {un}\n"
               f"▸ bio      ➤ {bio}")
        await safe_edit(event, txt)
    except Exception as e:
        await safe_edit(event, f"Error: {str(e)[:60]}")

# ------------------------------------------------------------
#  event handlers
# ------------------------------------------------------------
@bot.on(events.NewMessage)
async def on_new_incoming(event):
    if event.out: return
    if not event.raw_text: return
    chat_id = event.chat_id
    sender = event.sender_id
    if not sender: return
    name = str(sender)
    try:
        s = await event.get_sender()
        if s:
            name = (getattr(s, "first_name", None)
                    or getattr(s, "username", None)
                    or str(sender))
    except Exception: pass
    snipe_msgs.setdefault(chat_id, {})[event.id] = {
        "sender": sender, "name": name,
        "text": event.raw_text, "time": now(),
    }
    if len(snipe_msgs[chat_id]) > MSG_CACHE_LIMIT:
        for old in sorted(snipe_msgs[chat_id].keys())[:60]:
            snipe_msgs[chat_id].pop(old, None)

@bot.on(events.MessageDeleted)
async def on_message_deleted(event):
    chat_id = event.chat_id
    if not chat_id: return
    snipe_cache.setdefault(chat_id, [])
    for mid in event.deleted_ids:
        data = snipe_msgs.get(chat_id, {}).pop(mid, None)
        if data: snipe_cache[chat_id].append(data)
    if len(snipe_cache[chat_id]) > SNIPE_LIMIT:
        snipe_cache[chat_id] = snipe_cache[chat_id][-SNIPE_LIMIT:]

@bot.on(events.MessageEdited)
async def on_message_edited(event):
    if event.out: return
    if not event.raw_text: return
    chat_id = event.chat_id
    sender = event.sender_id
    if not sender: return
    prev = snipe_msgs.get(chat_id, {}).get(event.id)
    if not prev: return
    old_text = prev.get("text", "")
    if old_text == event.raw_text: return
    name = prev.get("name", str(sender))
    edit_cache.setdefault(chat_id, []).append({
        "sender": sender, "name": name,
        "old": old_text, "new": event.raw_text, "time": now(),
    })
    if len(edit_cache[chat_id]) > EDIT_LIMIT:
        edit_cache[chat_id] = edit_cache[chat_id][-EDIT_LIMIT:]
    snipe_msgs[chat_id][event.id]["text"] = event.raw_text

@bot.on(events.NewMessage)
async def on_auto_handler(event):
    if event.out: return
    sender = event.sender_id
    chat = event.chat_id
    if not sender: return
    if sender == OWNER_ID: return
    if is_user_muted(chat, sender):
        await safe_delete(event)
        return
    if chat in group_locks and not is_admin(sender):
        await safe_delete(event)
        return
    try:
        if sender in reply_users:
            try: await event.reply(random.choice(reply_list))
            except Exception: pass
        if sender in replyshadow_users:
            try:
                for _ in range(3):
                    await event.reply(random.choice(reply_texts))
                    await asyncio.sleep(0.15)
            except Exception: pass
        if sender in flag_users:
            try: await event.reply(random.choice(flag_texts))
            except Exception: pass
        if sender in rr_users:
            try:
                bm = await event.reply(random.choice(fun_texts))
                try:
                    await bot(functions.messages.SendReactionRequest(
                        peer=chat, msg_id=bm.id,
                        reaction=[types.ReactionEmoji(emoticon="👾")]))
                except Exception: pass
            except Exception: pass
    except Exception: pass

@bot.on(events.NewMessage(outgoing=True))
async def on_auto_react(event):
    e = auto_react_emoji
    if not e: return
    if not event.id or not event.chat_id: return
    try:
        await bot(functions.messages.SendReactionRequest(
            peer=event.chat_id, msg_id=event.id,
            reaction=[types.ReactionEmoji(emoticon=e)]))
    except Exception: pass

@bot.on(events.NewMessage(outgoing=True))
async def on_command(event):
    text = event.raw_text
    if not text or not text.startswith("."): return
    body = text[1:].strip()
    if not body: return
    parts = body.split(maxsplit=1)
    cmd = parts[0].lower().strip()
    arg = parts[1].strip() if len(parts) > 1 else ""
    meta = commands.get(cmd)
    if not meta: return
    if meta["group_only"] and not event.is_group:
        return await safe_edit(event, "Group only")
    if meta["needs_reply"] and not event.is_reply and not arg:
        return await safe_edit(event, f"Reply or argument for .{cmd}")
    cd = meta["cooldown"] if meta["cooldown"] is not None else ST.data["config"]["cooldown"]
    if not check_cooldown(event.sender_id or 0, cmd, cd):
        return
    await run_with_retry(lambda: meta["func"](event, arg), event, cmd)

# ------------------------------------------------------------
#  manual auth — only used when run standalone without a session
# ------------------------------------------------------------
async def manual_auth():
    await bot.connect()
    if await bot.is_user_authorized():
        return
    sent = await bot.send_code_request(PHONE)
    print(f"code sent to {PHONE}")
    while True:
        raw = input("Enter code: ")
        code = re.sub(r"\D", "", raw)
        if not code:
            print("digits only")
            continue
        try:
            await bot.sign_in(phone=PHONE, code=code,
                              phone_code_hash=sent.phone_code_hash)
            return
        except SessionPasswordNeededError:
            while True:
                pwd = getpass("2FA password: ").strip()
                if not pwd: continue
                try:
                    await bot.sign_in(password=pwd); return
                except Exception as e:
                    print(f"2FA failed: {e}")
        except PhoneCodeInvalidError:
            print("invalid code. requesting fresh one...")
            sent = await bot.send_code_request(PHONE)
            print(f"new code sent to {PHONE} — use THIS one")
        except PhoneCodeExpiredError:
            print("code expired. requesting fresh one...")
            sent = await bot.send_code_request(PHONE)
            print(f"new code sent to {PHONE}")
        except Exception as e:
            print(f"auth error: {type(e).__name__}: {e}")
            raise

# ------------------------------------------------------------
#  shutdown
# ------------------------------------------------------------
_shutdown_done = False

async def _graceful_shutdown():
    global _shutdown_done
    if _shutdown_done: return
    _shutdown_done = True
    LOG.info("shutting down ...")
    for tmap in (raid_tasks, spray_tasks, swipe_tasks):
        for c in list(tmap.keys()):
            try: tmap[c].cancel()
            except Exception: pass
            tmap.pop(c, None)
    t = FASTGC_STATE.get("task")
    if t: t.cancel()
    persist()
    try:
        if bot.is_connected(): await bot.disconnect()
    except Exception: pass

def _sync_shutdown(*_):
    try:
        loop = asyncio.get_event_loop()
        if loop.is_running():
            loop.create_task(_graceful_shutdown())
    except Exception: pass

# ------------------------------------------------------------
#  main
# ------------------------------------------------------------
async def main():
    try:
        await manual_auth()
        me = await bot.get_me()
        un = f"@{me.username}" if me.username else "NoUsername"
        print("=" * 44)
        print(f"  👾  {BRAND}  👾")
        print(f"  logged in : {me.first_name} ({un})")
        print(f"  user id   : {me.id}")
        print(f"  session   : {SESSION}.session")
        print(f"  state     : {STATE_FILE}")
        print("=" * 44)
        LOG.info(f"online · {len(commands)} commands registered")

        try:
            await bot.run_until_disconnected()
        except (ConnectionError, OSError) as e:
            LOG.warning(f"connection dropped: {e}")
    except KeyboardInterrupt:
        LOG.info("interrupted")
    except Exception as e:
        LOG.error(f"startup error: {type(e).__name__}: {e}")
        LOG.error(traceback.format_exc())
    finally:
        await _graceful_shutdown()

if __name__ == "__main__":
    try: signal.signal(signal.SIGINT,  _sync_shutdown)
    except Exception: pass
    try: signal.signal(signal.SIGTERM, _sync_shutdown)
    except Exception: pass
    atexit.register(lambda: persist())
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
