# language: Python 3.10+
# file: hoster.py
# target: Railway / VPS / Termux
# deps: pip install telethon
# run:  python hoster.py

import asyncio
import atexit
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict

from telethon import TelegramClient, events, Button
from telethon.sessions import StringSession
from telethon.errors import (
    FloodWaitError, PhoneCodeInvalidError, PhoneCodeExpiredError,
    SessionPasswordNeededError,
)

# ============================================================
# config
# ============================================================
BOT_TOKEN    = "8811976567:AAEixzBkQIW1okWGgqf7RIsQrbRPoG0xoJQ"
BOT_API_ID   = 6
BOT_API_HASH = "eb06d4abfb49dc3eeb1aeb98ae0f581e"

APPROVERS = {7415091229, 8846085944}

BASE      = Path(__file__).resolve().parent
DATA_DIR  = BASE / "hoster_data"
SESS_DIR  = DATA_DIR / "sessions"
LOG_DIR   = DATA_DIR / "logs"
USER_DIR  = DATA_DIR / "users"
for d in (DATA_DIR, SESS_DIR, LOG_DIR, USER_DIR):
    d.mkdir(parents=True, exist_ok=True)

SHADOWW_SCRIPT = BASE / "shadoww.py"

# ============================================================
# state
# ============================================================
STATE_FILE = DATA_DIR / "state.json"

def _load():
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text())
        except Exception:
            pass
    return {"approved": [], "pending": {}, "users": {}}

def _save():
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(STATE, ensure_ascii=False, indent=2))
    tmp.replace(STATE_FILE)

STATE = _load()

# approvers are always allowed to /host themselves — seed into approved list
_seeded = False
for _aid in APPROVERS:
    if _aid not in STATE["approved"]:
        STATE["approved"].append(_aid)
        _seeded = True
if _seeded:
    _save()

def u(uid: int) -> dict:
    return STATE["users"].setdefault(str(uid), {"state": "NEW"})

def save():
    _save()

CLIENTS: Dict[int, TelegramClient] = {}
PROCS:   Dict[int, subprocess.Popen] = {}

# ============================================================
# bot client
# ============================================================
bot = TelegramClient(StringSession(), BOT_API_ID, BOT_API_HASH)

async def notify_approvers(text: str, buttons=None):
    for aid in APPROVERS:
        try:
            await bot.send_message(aid, text, buttons=buttons)
        except Exception:
            pass

# ============================================================
# /start
# ============================================================
@bot.on(events.NewMessage(pattern=r"^/start(?:@\w+)?$"))
async def on_start(e):
    uid = e.sender_id
    if uid in APPROVERS:
        return await e.reply(
            "👾 hoster online\n\n"
            f"approvers: {sorted(APPROVERS)}\n\n"
            "commands:\n"
            "  /host — start new userbot\n"
            "  /status — list all users\n"
            "  /approve <uid> — approve\n"
            "  /deny <uid> — deny\n"
            "  /killall — stop all userbots"
        )
    if uid in STATE["approved"]:
        return await e.reply(
            "👾 approved\n\n"
            "/host — begin setup\n"
            "/status — check your userbot\n"
            "/stop — stop your userbot\n"
            "/cancel — cancel setup"
        )
    if str(uid) in STATE["pending"]:
        return await e.reply("👾 still pending approval from admins.")
    STATE["pending"][str(uid)] = time.time()
    save()
    try:
        me = await e.get_sender()
        name = " ".join(x for x in [getattr(me, "first_name", None),
                                    getattr(me, "last_name", None)] if x) or "?"
        uname = getattr(me, "username", None) or "no_username"
    except Exception:
        name, uname = "?", "?"
    await notify_approvers(
        f"👾 approval request\n\n"
        f"user : {name}\n"
        f"id   : {uid}\n"
        f"tag  : @{uname}\n\n"
        f"approve to let them host a userbot.",
        buttons=[[
            Button.inline("✅ approve", data=f"ap:{uid}"),
            Button.inline("❌ deny",    data=f"dn:{uid}"),
        ]],
    )
    await e.reply("👾 approval requested. waiting on admins.")

# ============================================================
# approver buttons
# ============================================================
@bot.on(events.CallbackQuery)
async def on_cb(e):
    if e.sender_id not in APPROVERS:
        return await e.answer("approvers only", alert=True)
    try:
        action, uid_s = e.data.decode().split(":", 1)
        uid = int(uid_s)
    except Exception:
        return await e.answer("bad payload", alert=True)
    if action == "ap":
        if uid not in STATE["approved"]:
            STATE["approved"].append(uid)
        STATE["pending"].pop(str(uid), None)
        save()
        await e.edit(f"✅ approved `{uid}`")
        try: await bot.send_message(uid, "👾 approved! send /host to begin.")
        except Exception: pass
    elif action == "dn":
        STATE["pending"].pop(str(uid), None)
        save()
        await e.edit(f"❌ denied `{uid}`")
        try: await bot.send_message(uid, "👾 access denied.")
        except Exception: pass
    await e.answer()

@bot.on(events.NewMessage(pattern=r"^/approve(?:\s+(\d+))?$"))
async def on_approve(e):
    if e.sender_id not in APPROVERS: return
    m = re.match(r"^/approve(?:\s+(\d+))?$", e.raw_text.strip())
    if not m or not m.group(1):
        return await e.reply("use: /approve <uid>")
    uid = int(m.group(1))
    if uid not in STATE["approved"]:
        STATE["approved"].append(uid)
    STATE["pending"].pop(str(uid), None)
    save()
    await e.reply(f"👾 approved `{uid}`")
    try: await bot.send_message(uid, "👾 approved! send /host to begin.")
    except Exception: pass

@bot.on(events.NewMessage(pattern=r"^/deny(?:\s+(\d+))?$"))
async def on_deny(e):
    if e.sender_id not in APPROVERS: return
    m = re.match(r"^/deny(?:\s+(\d+))?$", e.raw_text.strip())
    if not m or not m.group(1):
        return await e.reply("use: /deny <uid>")
    uid = int(m.group(1))
    STATE["pending"].pop(str(uid), None)
    save()
    await e.reply(f"❌ denied `{uid}`")
    try: await bot.send_message(uid, "👾 access denied.")
    except Exception: pass

# ============================================================
# /host + /cancel
# ============================================================
@bot.on(events.NewMessage(pattern=r"^/host$"))
async def on_host(e):
    uid = e.sender_id
    if uid not in STATE["approved"]:
        return await e.reply("👾 not approved. send /start.")
    user = u(uid)
    if user.get("state") == "RUNNING" and user.get("pid"):
        return await e.reply("👾 already running. /stop first.")
    user.clear()
    user["state"] = "AWAIT_API_ID"
    save()
    await e.reply("👾 step 1/4 — send api_id (from my.telegram.org, digits only)")

@bot.on(events.NewMessage(pattern=r"^/cancel$"))
async def on_cancel(e):
    user = u(e.sender_id)
    if user.get("state") in ("AWAIT_API_ID", "AWAIT_API_HASH", "AWAIT_PHONE",
                             "AWAIT_CODE", "AWAIT_2FA"):
        user["state"] = "APPROVED"
        user.pop("code_buffer", None)
        save()
        await e.reply("👾 cancelled.")
    else:
        await e.reply("👾 nothing to cancel.")

# ============================================================
# state machine
# ============================================================
@bot.on(events.NewMessage)
async def on_state(e):
    uid = e.sender_id
    if uid not in STATE["approved"]: return
    text = (e.raw_text or "").strip()
    if not text or text.startswith("/"): return
    user = u(uid)
    st = user.get("state")

    if st == "AWAIT_API_ID":
        if not text.isdigit():
            return await e.reply("👾 api_id must be digits only")
        user["api_id"] = int(text)
        user["state"] = "AWAIT_API_HASH"
        save()
        return await e.reply("👾 step 2/4 — send api_hash (32 hex chars)")

    if st == "AWAIT_API_HASH":
        if not re.fullmatch(r"[0-9a-fA-F]{20,40}", text):
            return await e.reply("👾 api_hash doesn't look right")
        user["api_hash"] = text
        user["state"] = "AWAIT_PHONE"
        save()
        return await e.reply("👾 step 3/4 — phone with country code (e.g. +9163...)")

    if st == "AWAIT_PHONE":
        phone = text.replace(" ", "").replace("-", "")
        if not phone.startswith("+"):
            phone = "+" + phone
        if not re.fullmatch(r"\+\d{7,15}", phone):
            return await e.reply("👾 invalid phone. format: +919XXXXXXXXX")
        user["phone"] = phone
        user["state"] = "SENDING_CODE"
        save()
        await e.reply("👾 sending code...")
        await start_auth(e, uid)
        return

    if st == "AWAIT_CODE":
        return await handle_code(e, uid, text)

    if st == "AWAIT_2FA":
        return await handle_2fa(e, uid, text)

# ============================================================
# auth
# ============================================================
async def start_auth(e, uid: int):
    user = u(uid)
    sess = SESS_DIR / str(uid)
    client = TelegramClient(str(sess), user["api_id"], user["api_hash"])
    try:
        await client.connect()
        sent = await client.send_code_request(user["phone"])
    except FloodWaitError as fw:
        try: await client.disconnect()
        except Exception: pass
        user["state"] = "APPROVED"; save()
        return await e.reply(f"👾 flood wait {fw.seconds}s — /host later")
    except Exception as ex:
        try: await client.disconnect()
        except Exception: pass
        user["state"] = "APPROVED"; save()
        return await e.reply(f"👾 send_code failed: {str(ex)[:140]}")
    user["phone_code_hash"] = sent.phone_code_hash
    user["session_path"]    = str(sess) + ".session"
    user["state"]           = "AWAIT_CODE"
    user["code_buffer"]     = ""
    save()
    try: await client.disconnect()
    except Exception: pass
    await e.reply(
        "👾 step 4/4 — code sent to your phone.\n\n"
        "send it either way:\n"
        "  • one message: `1 2 3 4 5`\n"
        "  • one digit at a time: 1 → 2 → 3 → 4 → 5\n\n"
        "spaces/dashes ignored — bot assembles digits automatically."
    )

async def handle_code(e, uid: int, text: str):
    user = u(uid)
    digits = re.sub(r"\D", "", text)
    if not digits:
        return await e.reply("👾 digits only")

    buf = user.get("code_buffer") or ""
    if len(digits) >= 5:
        buf = digits
    else:
        buf = buf + digits
    user["code_buffer"] = buf
    save()

    if len(buf) < 5:
        return await e.reply(f"👾 {len(buf)}/5 digits — keep going")

    sess = SESS_DIR / str(uid)
    client = TelegramClient(str(sess), user["api_id"], user["api_hash"])
    try:
        await client.connect()
        await client.sign_in(
            phone=user["phone"], code=buf,
            phone_code_hash=user["phone_code_hash"],
        )
    except SessionPasswordNeededError:
        CLIENTS[uid] = client
        user["state"] = "AWAIT_2FA"
        save()
        return await e.reply("👾 2FA enabled — send your password")
    except PhoneCodeInvalidError:
        user["code_buffer"] = ""
        save()
        try: await client.disconnect()
        except Exception: pass
        return await e.reply("👾 wrong code. send again")
    except PhoneCodeExpiredError:
        user["state"] = "APPROVED"
        save()
        try: await client.disconnect()
        except Exception: pass
        return await e.reply("👾 code expired. /host to restart")
    except Exception as ex:
        user["code_buffer"] = ""
        save()
        try: await client.disconnect()
        except Exception: pass
        return await e.reply(f"👾 sign-in error: {str(ex)[:140]}")

    CLIENTS[uid] = client
    await finish_login(e, uid, client)

async def handle_2fa(e, uid: int, password: str):
    user = u(uid)
    client = CLIENTS.get(uid)
    if not client:
        user["state"] = "APPROVED"; save()
        return await e.reply("👾 session lost. /host to restart")
    try:
        await client.sign_in(password=password)
    except Exception as ex:
        return await e.reply(f"👾 2FA failed: {str(ex)[:140]}")
    await finish_login(e, uid, client)

async def finish_login(e, uid: int, client: TelegramClient):
    user = u(uid)
    try:
        me = await client.get_me()
        user["username"] = me.username or me.first_name or str(me.id)
    except Exception:
        user["username"] = "unknown"
    user["state"] = "RUNNING"
    user.pop("code_buffer", None)
    save()
    try: await client.disconnect()
    except Exception: pass
    CLIENTS.pop(uid, None)

    spawn_userbot(uid)

    await e.reply(
        f"👾 logged in as {user['username']}\n"
        f"👾 spawning userbot...\n\n"
        f"/status — check\n"
        f"/stop — kill"
    )

# ============================================================
# spawn / watch
# ============================================================
def spawn_userbot(uid: int):
    user = u(uid)
    udir = USER_DIR / str(uid)
    udir.mkdir(parents=True, exist_ok=True)

    env = os.environ.copy()
    env["SHADOW_API_ID"]   = str(user["api_id"])
    env["SHADOW_API_HASH"] = user["api_hash"]
    env["SHADOW_PHONE"]    = user["phone"]
    env["SHADOW_SESSION"]  = str(SESS_DIR / str(uid))
    env["SHADOW_OWNER_ID"] = str(uid)
    env["SHADOW_STATE"]    = str(udir / "shadow_state.json")
    env["SHADOW_DL"]       = str(udir / "downloads")
    env["SHADOW_TMP"]      = str(udir / "temp")

    log_path = LOG_DIR / f"{uid}.log"
    log = open(log_path, "a", buffering=1)

    proc = subprocess.Popen(
        [sys.executable, "-u", str(SHADOWW_SCRIPT)],
        env=env, stdout=log, stderr=subprocess.STDOUT, cwd=str(BASE),
        start_new_session=True,
    )
    user["pid"] = proc.pid
    save()
    PROCS[uid] = proc
    asyncio.create_task(_watch_proc(uid, proc, log))

async def _watch_proc(uid: int, proc: subprocess.Popen, log):
    loop = asyncio.get_event_loop()
    rc = await loop.run_in_executor(None, proc.wait)
    try: log.close()
    except Exception: pass
    PROCS.pop(uid, None)
    user = u(uid)
    if user.get("pid") == proc.pid:
        user["pid"] = None
        if user.get("state") == "RUNNING":
            user["state"] = "APPROVED"
        save()
        try:
            await bot.send_message(uid, f"👾 userbot exited (rc={rc}). /host to restart.")
        except Exception:
            pass

# ============================================================
# /status / /stop / /killall
# ============================================================
@bot.on(events.NewMessage(pattern=r"^/status$"))
async def on_status(e):
    uid = e.sender_id
    if uid in APPROVERS:
        if not STATE["users"]:
            return await e.reply("👾 no users yet")
        lines = ["👾 all users:"]
        for k, v in STATE["users"].items():
            pid = v.get("pid")
            alive = "-"
            if pid:
                try:
                    os.kill(pid, 0); alive = "alive"
                except Exception:
                    alive = "dead"
            lines.append(f"  `{k}` — {v.get('state','?')} — pid={pid or '-'} ({alive})")
        return await e.reply("\n".join(lines))
    user = u(uid)
    pid = user.get("pid")
    alive = False
    if pid:
        try:
            os.kill(pid, 0); alive = True
        except Exception:
            pass
    await e.reply(
        f"👾 your userbot:\n"
        f"  state : {user.get('state','?')}\n"
        f"  pid   : {pid or '-'} ({'alive' if alive else 'dead'})"
    )

@bot.on(events.NewMessage(pattern=r"^/stop$"))
async def on_stop(e):
    uid = e.sender_id
    user = u(uid)
    pid = user.get("pid")
    if not pid:
        return await e.reply("👾 no userbot running")
    try:
        os.killpg(os.getpgid(pid), 15)
    except Exception:
        try: os.kill(pid, 15)
        except Exception as ex:
            return await e.reply(f"👾 kill failed: {ex}")
    user["pid"] = None
    user["state"] = "APPROVED"
    save()
    await e.reply("👾 stopped")

@bot.on(events.NewMessage(pattern=r"^/killall$"))
async def on_killall(e):
    if e.sender_id not in APPROVERS: return
    n = 0
    for uid in list(PROCS.keys()):
        try:
            os.killpg(os.getpgid(PROCS[uid].pid), 15)
            n += 1
        except Exception:
            pass
        user = u(uid)
        user["pid"] = None
        user["state"] = "APPROVED"
    save()
    await e.reply(f"👾 killed {n} userbot(s)")

# ============================================================
# main
# ============================================================
def _shutdown():
    for p in list(PROCS.values()):
        try:
            os.killpg(os.getpgid(p.pid), 15)
        except Exception:
            try: p.terminate()
            except Exception: pass

atexit.register(_shutdown)

async def main():
    await bot.start(bot_token=BOT_TOKEN)
    me = await bot.get_me()
    print(f"[hoster] online: @{me.username}")
    print(f"[hoster] approvers: {sorted(APPROVERS)}")
    print(f"[hoster] data dir: {DATA_DIR}")
    await bot.run_until_disconnected()

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
