# Panduan Upload & Deploy ke Hosting / VPS — Dashboard Laporan BS Cabang

## 1. Kebutuhan Server Hosting / VPS
- **Web Server & PHP**: Apache / LiteSpeed / Nginx + **PHP 8.0+** (fungsi `exec()` aktif).
- **Python**: **Python 3.9+** (`python3`) terpasang di server.
  - Fitur **Upload Dokumen `.zip/.xlsx`** dan **Tarik Data via API ESB** hanya memakai *standard library* bawaan Python 3 (langsung jalan tanpa perlu install library tambahan).
  - Fitur **Export Excel Eksekutif Berwarna** memerlukan paket `openpyxl` (`pip3 install -r requirements.txt`). *(Jika `openpyxl` belum terpasang di shared hosting, tombol Export Excel otomatis tetap berfungsi menggunakan mode fallback browser).*

---

## 2. Langkah Upload ke cPanel / Hosting / VPS
1. Upload file **`BS_Cabang_Hosting_Ready.zip`** ke folder tujuan di hosting (misal `public_html/bs-cabang/` atau root subdomain `bs.domainanda.com`).
2. **Extract** file `.zip` tersebut di File Manager cPanel / SSH.
3. Pastikan izin tulis (*permission*) pada folder **`data/`** beserta sub-foldernya (`data/reports`, `data/tmp`, `data/locks`, `data/cache`, `data/exports`) adalah **`755`** atau **`775`**:
   ```bash
   chmod -R 775 data
   ```
4. *(Opsional namun disarankan)* Jalankan instalasi `openpyxl` lewat Terminal SSH / Setup Python App cPanel agar fitur Export Excel menampilkan desain tabel eksekutif berwarna:
   ```bash
   pip3 install --user openpyxl
   ```
   *(Jika lokasi binary Python di hosting Anda berada di virtualenv khusus, misal `/home/user/virtualenv/bs/3.11/bin/python`, Anda cukup menambahkan `"python_bin": "/home/user/virtualenv/bs/3.11/bin/python"` di dalam `config.json`).*

---

## 3. Struktur File yang Disertakan
- `index.html`, `style.css`, `app.js` — Tampilan Frontend Dashboard & Panel Upload/Sync
- `api.php`, `.htaccess` — Backend API, Antrean Multi-User, & Proteksi Keamanan File
- `sync_esb.py` — Mesin Tarik API ESB Core (Login per-user + Antrean 2-slot + Branch Lock)
- `import_esb_files.py` — Mesin Streaming Pembaca Dokumen `.zip` / `.xlsx` Besar (50 MB+)
- `export_excel_dashboard.py` — Generator Laporan Excel Eksekutif Multi-Sheet
- `telegram_bot.py`, `pic_config.json` — Modul Bot Telegram per PIC *(opsional)*
- `config.json` — Konfigurasi URL API ESB Core (`https://services.esb.co.id/core`)
- `data/branches.json` & `data/master_product.json` — Master Cabang & Master Produk ESB
- `data/reports/*.json` — Seluruh Arsip Laporan Bulanan yang Sudah Tersimpan (`2026-09` s/d `2026-12`)
