#!/usr/bin/env python3
"""
Telegram Bot for BS Cabang Control per PIC.
Supports:
  - /myid                     : Show Telegram User ID
  - /status                   : List available reports for PIC's branches
  - /laporan <CABANG> <BULAN> : Send KPI summary + Excel Dashboard (.xlsx)
  - /sync <CABANG> <BULAN>    : Pull live data from ESB Core API & send Excel Dashboard (.xlsx)
  - /addpic <ID> <CABANG> <NAMA> : (Admin only) Register a PIC directly from chat
  - Upload .zip / .xlsx file  : Process ESB export & reply with Excel Dashboard (.xlsx)
"""

import datetime
import glob
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
REPORTS_DIR = os.path.join(DATA_DIR, "reports")
TMP_DIR = os.path.join(DATA_DIR, "tmp")
PIC_CONFIG_PATH = os.path.join(BASE_DIR, "pic_config.json")

sys.path.insert(0, BASE_DIR)
from export_excel_dashboard import build_excel_dashboard


def load_pic_config():
    with open(PIC_CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def save_pic_config(cfg):
    with open(PIC_CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


class TgBot:
    def __init__(self, token):
        self.token = token.strip()
        self.api = f"https://api.telegram.org/bot{self.token}"
        self.file_api = f"https://api.telegram.org/file/bot{self.token}"

    def call(self, method, payload=None):
        url = f"{self.api}/{method}"
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"Content-Type": "application/json"} if payload is not None else {}
        req = urllib.request.Request(url, data=data, headers=headers, method="POST" if data else "GET")
        with urllib.request.urlopen(req, timeout=65) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def send_text(self, chat_id, text, parse_mode="HTML"):
        return self.call("sendMessage", {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": parse_mode
        })

    def send_document(self, chat_id, file_path, caption=""):
        boundary = uuid.uuid4().hex
        filename = os.path.basename(file_path)
        with open(file_path, "rb") as f:
            file_bytes = f.read()

        parts = []
        for k, v in [("chat_id", str(chat_id)), ("caption", caption)]:
            parts.append(
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{k}"\r\n\r\n'
                f"{v}\r\n".encode("utf-8")
            )
        parts.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="document"; filename="{filename}"\r\n'
            f"Content-Type: application/vnd.openxmlformats-officedocument.spreadsheetml.sheet\r\n\r\n".encode("utf-8")
            + file_bytes + b"\r\n"
        )
        parts.append(f"--{boundary}--\r\n".encode("utf-8"))
        body = b"".join(parts)

        req = urllib.request.Request(
            f"{self.api}/sendDocument",
            data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST"
        )
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def download_file(self, file_id, dest_path):
        info = self.call("getFile", {"file_id": file_id})
        fpath = info["result"]["file_path"]
        url = f"{self.file_api}/{fpath}"
        os.makedirs(os.path.dirname(dest_path), exist_ok=True)
        urllib.request.urlretrieve(url, dest_path)
        return dest_path


def get_pic_access(cfg, user_id):
    return cfg.get("pics", {}).get(str(user_id))


def can_access_branch(pic, branch_code):
    if not pic:
        return False
    if pic.get("role") == "admin" or "ALL" in pic.get("branches", []):
        return True
    return branch_code.upper() in [b.upper() for b in pic.get("branches", [])]


def format_summary_text(rep):
    m = rep["meta"]
    s = rep["summary"]
    bal = s.get("qtyBalance", (s.get("qtyIn", 0) - s.get("qtySold", 0) - s.get("qtyBS", 0)))
    lines = [
        f"<b>Laporan BS — {m['branchCode']} ({m['branchName']})</b>",
        f"Periode: <code>{m.get('startDate')} s/d {m.get('endDate')}</code>",
        f"• Produksi (Masuk): <b>{s['qtyIn']:,.0f}</b>",
        f"• Terjual (Sales): <b>{s['qtySold']:,.0f}</b>",
        f"• Total BS: <b>{s['qtyBS']:,.0f}</b> ({s.get('bsRatioInPct', 0):.2f}% vs Masuk)",
        f"• Balance Stock Akhir: <b>{bal:,.0f}</b>",
    ]
    top_cats = rep.get("byCategory", [])[:5]
    if top_cats:
        lines.append("\n<b>Top Kategori BS:</b>")
        for c in top_cats:
            pct = f"{c['bsRatioInPct']:.2f}%" if c.get("bsRatioInPct") is not None else "-"
            flag = " 🔴" if (c.get("bsRatioInPct") or 0) > 2.0 else ""
            lines.append(f"  - {c['category']}: BS {c['qtyBS']:,.0f} ({pct}){flag}")
    return "\n".join(lines)


def handle_message(bot, msg):
    chat_id = msg["chat"]["id"]
    user = msg.get("from", {})
    uid = str(user.get("id", ""))
    uname = user.get("first_name", "") or user.get("username", "User")
    text = (msg.get("text") or msg.get("caption") or "").strip()

    cfg = load_pic_config()
    pic = get_pic_access(cfg, uid)

    if text.startswith("/myid"):
        bot.send_text(chat_id, f"Halo <b>{uname}</b>\nTelegram User ID Anda: <code>{uid}</code>")
        return

    if not pic:
        bot.send_text(
            chat_id,
            f"Maaf <b>{uname}</b>, akun Anda (ID: <code>{uid}</code>) belum terdaftar sebagai PIC.\n"
            f"Kirimkan ID tersebut ke Admin HO untuk didaftarkan."
        )
        return

    if text.startswith("/start") or text.startswith("/help"):
        allowed = ", ".join(pic.get("branches", []))
        bot.send_text(
            chat_id,
            f"Halo <b>{pic['name']}</b> ({pic['role'].upper()} | Cabang: <code>{allowed}</code>)\n\n"
            "<b>Perintah yang tersedia:</b>\n"
            "• <code>/status</code> — Cek laporan tersedia\n"
            "• <code>/laporan SAIA 2026-12</code> — Kirim ringkasan + Excel Dashboard (.xlsx)\n"
            "• <code>/sync SAIA 2026-12</code> — Tarik data live ESB + kirim Excel Dashboard\n"
            "• <b>Kirim file .zip / .xlsx</b> (caption: <code>2026-11</code>) — Import report ESB & balas Excel Dashboard\n"
            + ("• <code>/addpic ID CABANG NAMA</code> — Daftarkan PIC baru\n" if pic.get("role") == "admin" else "")
        )
        return

    if text.startswith("/addpic") and pic.get("role") == "admin":
        parts = text.split(maxsplit=3)
        if len(parts) < 4:
            bot.send_text(chat_id, "Format: <code>/addpic 987654321 SAIC Budi</code>")
            return
        new_id, new_branch, new_name = parts[1], parts[2].upper(), parts[3]
        cfg.setdefault("pics", {})[new_id] = {
            "name": new_name,
            "role": "admin" if new_branch == "ALL" else "pic",
            "branches": [new_branch]
        }
        save_pic_config(cfg)
        bot.send_text(chat_id, f"PIC <b>{new_name}</b> (<code>{new_id}</code>) untuk cabang <code>{new_branch}</code> berhasil ditambahkan.")
        return

    if text.startswith("/status"):
        files = sorted(glob.glob(os.path.join(REPORTS_DIR, "*.json")))
        avail = []
        for fp in files:
            base = os.path.basename(fp, ".json")
            bcode = base.split("_", 1)[0]
            if can_access_branch(pic, bcode):
                avail.append(base)
        if not avail:
            bot.send_text(chat_id, "Belum ada laporan tersimpan untuk cabang Anda.")
        else:
            bot.send_text(chat_id, "<b>Laporan Tersedia:</b>\n" + "\n".join(f"• <code>{x}</code>" for x in avail[-25:]))
        return

    if text.startswith("/laporan"):
        parts = text.split()
        default_b = pic["branches"][0] if pic.get("branches") else "SAIA"
        bcode = (parts[1] if len(parts) > 1 else default_b).upper()
        month = parts[2] if len(parts) > 2 else datetime.date.today().strftime("%Y-%m")
        if not can_access_branch(pic, bcode):
            bot.send_text(chat_id, f"Akses ditolak: Anda tidak memegang cabang <code>{bcode}</code>.")
            return
        jpath = os.path.join(REPORTS_DIR, f"{bcode}_{month}.json")
        if not os.path.exists(jpath):
            bot.send_text(chat_id, f"Data <code>{bcode}_{month}</code> belum ada. Jalankan <code>/sync {bcode} {month}</code> atau kirim file export ESB.")
            return
        with open(jpath, "r", encoding="utf-8") as f:
            rep = json.load(f)
        xlsx_path = build_excel_dashboard(jpath)
        bot.send_text(chat_id, format_summary_text(rep))
        bot.send_document(chat_id, xlsx_path, caption=f"Dashboard & Laporan BS {bcode} ({month})")
        return

    if text.startswith("/sync"):
        parts = text.split()
        default_b = pic["branches"][0] if pic.get("branches") else "SAIA"
        bcode = (parts[1] if len(parts) > 1 else default_b).upper()
        month = parts[2] if len(parts) > 2 else datetime.date.today().strftime("%Y-%m")
        if not can_access_branch(pic, bcode):
            bot.send_text(chat_id, f"Akses ditolak: Anda tidak memegang cabang <code>{bcode}</code>.")
            return
        bot.send_text(chat_id, f"Menarik data ESB untuk <code>{bcode}</code> periode <code>{month}</code>... Mohon tunggu.")
        sync_script = os.path.join(BASE_DIR, "sync_esb.py")
        res = subprocess.run(
            [sys.executable, sync_script, "--branch", bcode, "--month", month],
            capture_output=True, text=True
        )
        if res.returncode != 0:
            bot.send_text(chat_id, f"Sync gagal:\n<pre>{res.stderr[-800:]}</pre>")
            return
        jpath = os.path.join(REPORTS_DIR, f"{bcode}_{month}.json")
        with open(jpath, "r", encoding="utf-8") as f:
            rep = json.load(f)
        xlsx_path = build_excel_dashboard(jpath)
        bot.send_text(chat_id, format_summary_text(rep))
        bot.send_document(chat_id, xlsx_path, caption=f"Dashboard & Laporan BS {bcode} ({month})")
        return

    # Handle uploaded .zip / .xlsx document
    if "document" in msg:
        doc = msg["document"]
        fname = doc.get("file_name", "upload.xlsx")
        if not (fname.lower().endswith(".zip") or fname.lower().endswith(".xlsx")):
            bot.send_text(chat_id, "Mohon kirim file format <code>.zip</code> atau <code>.xlsx</code> hasil export ESB.")
            return
        month = text if len(text) == 7 and text[4] == "-" else datetime.date.today().strftime("%Y-%m")
        default_b = pic["branches"][0] if pic.get("branches") else "SAIA"
        if default_b == "ALL":
            default_b = "SAIA"
        bot.send_text(chat_id, f"Memproses file <code>{fname}</code> untuk periode <code>{month}</code>...")
        local_fp = os.path.join(TMP_DIR, f"tg_{int(time.time())}_{fname}")
        bot.download_file(doc["file_id"], local_fp)
        imp_script = os.path.join(BASE_DIR, "import_esb_files.py")
        res = subprocess.run(
            [sys.executable, imp_script, "--month", month, "--branch", default_b, local_fp],
            capture_output=True, text=True
        )
        try:
            os.remove(local_fp)
        except OSError:
            pass
        if res.returncode != 0:
            bot.send_text(chat_id, f"Gagal memproses file:\n<pre>{res.stderr[-800:]}</pre>")
            return
        target_b = "ALL" if os.path.exists(os.path.join(REPORTS_DIR, f"ALL_{month}.json")) and can_access_branch(pic, "ALL") else default_b
        jpath = os.path.join(REPORTS_DIR, f"{target_b}_{month}.json")
        if os.path.exists(jpath):
            with open(jpath, "r", encoding="utf-8") as f:
                rep = json.load(f)
            xlsx_path = build_excel_dashboard(jpath)
            bot.send_text(chat_id, format_summary_text(rep))
            bot.send_document(chat_id, xlsx_path, caption=f"Hasil Import BS {target_b} ({month})")
        else:
            bot.send_text(chat_id, f"Selesai import:\n<pre>{res.stdout}</pre>")


def main():
    cfg = load_pic_config()
    token = (cfg.get("telegram_bot_token") or "").strip()
    if not token:
        print("ERROR: telegram_bot_token di pic_config.json masih kosong!")
        print("Buat bot di @BotFather Telegram, lalu isi tokennya di pic_config.json.")
        sys.exit(1)

    bot = TgBot(token)
    me = bot.call("getMe")
    print(f"Telegram Bot aktif: @{me['result']['username']} (Ctrl+C untuk berhenti)")

    offset = 0
    while True:
        try:
            updates = bot.call("getUpdates", {"offset": offset, "timeout": 30})
            for upd in updates.get("result", []):
                offset = upd["update_id"] + 1
                msg = upd.get("message")
                if msg:
                    try:
                        handle_message(bot, msg)
                    except Exception as ex:
                        print("Handler error:", ex)
                        try:
                            bot.send_text(msg["chat"]["id"], f"Terjadi error: {ex}")
                        except Exception:
                            pass
        except KeyboardInterrupt:
            print("Bot dihentikan.")
            break
        except Exception as e:
            print("Polling error:", e)
            time.sleep(3)


if __name__ == "__main__":
    main()
