#!/usr/bin/env python3
"""
ESB Core API Parallel Sync & BS Report Aggregator
Pulls:
  1. Daily Sales Menu COGS (Sales + Non Sales)
  2. Sales Payment Summary (to isolate BS payment methods)
  3. Stock Movement Report (Product In: qtyIn > 0 excluding Beginning)
Joins with Master Product (data/master_product.json) and outputs monthly report JSON.
"""

import argparse
import calendar
import concurrent.futures
import datetime
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
CACHE_DIR = os.path.join(DATA_DIR, "cache")
REPORTS_DIR = os.path.join(DATA_DIR, "reports")
LOCKS_DIR = os.path.join(DATA_DIR, "locks")
CONFIG_PATH = os.path.join(BASE_DIR, "config.json")
MAX_CONCURRENT_SYNCS = 2


def atomic_write_json(target_path, payload, indent=None):
    """Write JSON atomically via unique temp file + os.replace (retry-safe on Windows)."""
    os.makedirs(os.path.dirname(target_path), exist_ok=True)
    tmp_path = f"{target_path}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=indent)
    for attempt in range(8):
        try:
            os.replace(tmp_path, target_path)
            return
        except PermissionError:
            if attempt == 7:
                raise
            time.sleep(0.08 * (attempt + 1))


def write_job(job_file, status, message, extra=None):
    if not job_file:
        return
    obj = {
        "status": status,
        "message": message,
        "updatedAt": datetime.datetime.now().isoformat(timespec="seconds"),
    }
    if extra:
        obj.update(extra)
    try:
        atomic_write_json(job_file, obj)
    except Exception:
        pass


class OSFileLock:
    """Cross-platform kernel-level exclusive file lock (auto-released by OS even on crash)."""
    def __init__(self, name, blocking=True):
        os.makedirs(LOCKS_DIR, exist_ok=True)
        self.path = os.path.join(LOCKS_DIR, name)
        self.blocking = blocking
        self.fp = None

    def acquire(self):
        self.fp = open(self.path, "a+b")
        self.fp.seek(0, os.SEEK_END)
        if self.fp.tell() == 0:
            self.fp.write(b"0")
            self.fp.flush()
        self.fp.seek(0)
        if os.name == "nt":
            import msvcrt
            if not self.blocking:
                try:
                    msvcrt.locking(self.fp.fileno(), msvcrt.LK_NBLCK, 1)
                    return True
                except OSError:
                    self.fp.close()
                    self.fp = None
                    return False
            while True:
                try:
                    self.fp.seek(0)
                    msvcrt.locking(self.fp.fileno(), msvcrt.LK_NBLCK, 1)
                    return True
                except OSError:
                    time.sleep(0.25)
        else:
            import fcntl
            flags = fcntl.LOCK_EX | (0 if self.blocking else fcntl.LOCK_NB)
            try:
                fcntl.flock(self.fp.fileno(), flags)
                return True
            except OSError:
                self.fp.close()
                self.fp = None
                return False

    def release(self):
        if not self.fp:
            return
        try:
            if os.name == "nt":
                import msvcrt
                self.fp.seek(0)
                msvcrt.locking(self.fp.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.fp.fileno(), fcntl.LOCK_UN)
        except Exception:
            pass
        try:
            self.fp.close()
        except Exception:
            pass
        self.fp = None

    def __enter__(self):
        if not self.acquire():
            raise BlockingIOError(f"Lock busy: {self.path}")
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.release()


def acquire_sync_slot(job_file=None, branch_code=""):
    """Acquire 1 of MAX_CONCURRENT_SYNCS active API pull slots; wait cleanly in queue if full."""
    notified_queue = False
    while True:
        for idx in range(1, MAX_CONCURRENT_SYNCS + 1):
            lk = OSFileLock(f"sync_slot_{idx}.lock", blocking=False)
            if lk.acquire():
                return lk
        if not notified_queue:
            write_job(
                job_file,
                "running",
                f"Dalam antrean server — menunggu giliran tarik API untuk {branch_code} (maks. {MAX_CONCURRENT_SYNCS} cabang serentak)..."
            )
            notified_queue = True
        time.sleep(1.5)


def load_config():
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


class ESBClient:
    def __init__(self, base_url, username, password):
        self.base_url = base_url.rstrip("/")
        self.username = username
        self.password = password
        self.token = None

    def login(self):
        res = self._request("/auth/login", method="POST", body={
            "username": self.username,
            "password": self.password
        }, auth=False)
        self.token = res["result"]["accessToken"]
        return self.token

    def _request(self, path, method="GET", body=None, auth=True, retries=6):
        url = self.base_url + path
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if auth and self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        data = json.dumps(body).encode("utf-8") if body is not None else None
        for attempt in range(retries):
            req = urllib.request.Request(url, data=data, headers=headers, method=method)
            try:
                with urllib.request.urlopen(req, timeout=45) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                err_body = e.read().decode("utf-8", errors="replace")
                if e.code == 401 and auth and attempt < retries - 1:
                    self.login()
                    headers["Authorization"] = f"Bearer {self.token}"
                    continue
                if e.code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                raise RuntimeError(f"HTTP {e.code} on {path}: {err_body[:300]}")
            except Exception as e:
                if attempt < retries - 1:
                    time.sleep(1.0 * (attempt + 1))
                    continue
                raise

    def get_branches(self):
        all_b = []
        page = 1
        while True:
            res = self._request(f"/branch/list/user?page={page}&pageSize=50")
            data = res.get("result", {}).get("data", [])
            all_b.extend(data)
            if len(data) < 50:
                break
            page += 1
        return all_b


def load_master_products():
    path = os.path.join(DATA_DIR, "master_product.json")
    if not os.path.exists(path):
        return {}
    with open(path, "r", encoding="utf-8") as f:
        items = json.load(f)
    by_code = {}
    by_name = {}
    for it in items:
        code = str(it.get("productCode") or "").strip()
        name = str(it.get("productName") or "").strip()
        if code:
            by_code[code] = it
        if name:
            by_name[name.lower()] = it
    return {"by_code": by_code, "by_name": by_name}


def fetch_sales_menu_cogs_day(client, branch_id, date_str, sales_type):
    """Fetch all pages of /report/sales-menu-cogs for one date & salesType."""
    q1 = urllib.parse.urlencode({
        "salesDate": date_str,
        "branchID": branch_id,
        "salesType": sales_type,
        "page": 1
    })
    first = client._request(f"/report/sales-menu-cogs?{q1}")
    res = first.get("result", {})
    count = res.get("count", 0) or 0
    rows = list(res.get("data", []))
    limit = res.get("limit", 20) or 20
    total_pages = (count + limit - 1) // limit

    if total_pages > 1:
        def fetch_page(p):
            qp = urllib.parse.urlencode({
                "salesDate": date_str,
                "branchID": branch_id,
                "salesType": sales_type,
                "page": p
            })
            r = client._request(f"/report/sales-menu-cogs?{qp}")
            return r.get("result", {}).get("data", [])

        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as ex:
            for page_rows in ex.map(fetch_page, range(2, total_pages + 1)):
                rows.extend(page_rows)
    return rows


def match_non_sales_to_bs(non_sales_rows, payments):
    """
    Match Non Sales bills (grouped by salesNum) against BS payment methods
    from /report/sales-payment-summary.
    """
    bs_payments = [
        p for p in payments
        if "bs" in (p.get("paymentMethodName") or "").lower().split()
        or (p.get("paymentMethodName") or "").lower().startswith("bs ")
        or (p.get("paymentMethodCode") or "").lower().startswith("bs ")
    ]
    other_payments = [
        p for p in payments
        if p.get("paymentMethodTypeName") == "OTHER COST" and p not in bs_payments
    ]

    # Group Non Sales rows by salesNum
    bills = {}
    for r in non_sales_rows:
        sn = r.get("salesNum") or ""
        if sn not in bills:
            bills[sn] = {"salesNum": sn, "total": 0.0, "rows": [], "categories": set()}
        bills[sn]["total"] += float(r.get("total") or 0)
        bills[sn]["rows"].append(r)
        if r.get("menuCategory"):
            bills[sn]["categories"].add(r["menuCategory"])

    bill_list = list(bills.values())
    matched_bills = {}  # salesNum -> paymentMethodName
    unmatched_bills = set(bills.keys())

    # Step 1: Exact single-bill match to a BS payment with paymentCount == 1
    bs_remaining = {bp["paymentMethodName"]: float(bp.get("paymentAmount") or 0) for bp in bs_payments}

    for bp in bs_payments:
        if bp.get("paymentCount") == 1:
            target = float(bp.get("paymentAmount") or 0)
            for sn in list(unmatched_bills):
                if abs(bills[sn]["total"] - target) <= 5.0:
                    matched_bills[sn] = bp["paymentMethodName"]
                    bs_remaining[bp["paymentMethodName"]] -= bills[sn]["total"]
                    unmatched_bills.remove(sn)
                    break

    # Step 2: Multi-bill subset sum match for BS payments with paymentCount > 1
    for bp in bs_payments:
        cnt = int(bp.get("paymentCount") or 0)
        if cnt <= 1:
            continue
        target = float(bp.get("paymentAmount") or 0)
        candidates = [bills[sn] for sn in unmatched_bills]
        found = _find_subset_sum(candidates, target, cnt)
        if found:
            for b in found:
                matched_bills[b["salesNum"]] = bp["paymentMethodName"]
                bs_remaining[bp["paymentMethodName"]] -= b["total"]
                unmatched_bills.discard(b["salesNum"])

    # Step 3: Remove exact matches for non-BS OTHER COST (e.g. Test Food, OC HO)
    for op in other_payments:
        cnt = int(op.get("paymentCount") or 0)
        target = float(op.get("paymentAmount") or 0)
        if cnt == 1:
            for sn in list(unmatched_bills):
                if abs(bills[sn]["total"] - target) <= 5.0:
                    unmatched_bills.remove(sn)
                    break
        elif cnt > 1:
            candidates = [bills[sn] for sn in unmatched_bills]
            found = _find_subset_sum(candidates, target, cnt)
            if found:
                for b in found:
                    unmatched_bills.discard(b["salesNum"])

    # Step 4: Fallback by category ONLY for BS methods that still have remaining unmatched amount
    bs_cat_map = {}
    for bp in bs_payments:
        name = bp["paymentMethodName"]
        if bs_remaining.get(name, 0) > 10.0:
            suffix = name.lower().replace("bs ", "").strip()
            bs_cat_map[suffix] = name

    bs_rows = []
    for sn, b in bills.items():
        if sn in matched_bills:
            method = matched_bills[sn]
            for r in b["rows"]:
                rc = dict(r)
                rc["bsMethod"] = method
                bs_rows.append(rc)
        elif sn in unmatched_bills and bs_cat_map:
            cats_lower = {c.lower() for c in b["categories"]}
            hit = None
            for suffix, mname in bs_cat_map.items():
                if suffix in cats_lower and bs_remaining.get(mname, 0) >= b["total"] - 10.0:
                    hit = mname
                    break
            if hit:
                bs_remaining[hit] -= b["total"]
                for r in b["rows"]:
                    rc = dict(r)
                    rc["bsMethod"] = hit + " (est)"
                    bs_rows.append(rc)

    return bs_rows, bs_payments


def _find_subset_sum(candidates, target, count, tol=10.0):
    """Find `count` bills whose totals sum to `target` within `tol`."""
    n = len(candidates)
    if n < count or count <= 0:
        return None
    if count > 6 or n > 25:
        return None

    from itertools import combinations
    for comb in combinations(candidates, count):
        s = sum(b["total"] for b in comb)
        if abs(s - target) <= tol:
            return comb
    return None


def sync_day(client, branch_id, branch_code, date_str, force=False, fast=False):
    branch_cache = os.path.join(CACHE_DIR, branch_code)
    os.makedirs(branch_cache, exist_ok=True)
    cache_file = os.path.join(branch_cache, f"{date_str}.json")

    if os.path.exists(cache_file) and not force:
        with open(cache_file, "r", encoding="utf-8") as f:
            cached = json.load(f)
            if fast or cached.get("hasSales", True):
                return cached

    # 1. Payment summary
    ps_res = client._request(f"/report/sales-payment-summary?salesDate={date_str}&branchCode={urllib.parse.quote(branch_code)}")
    ps_list = ps_res.get("result") or []
    payments = ps_list[0].get("payments", []) if ps_list else []

    # 2. Non Sales -> BS
    non_sales_rows = fetch_sales_menu_cogs_day(client, branch_id, date_str, "Non Sales")
    bs_rows, bs_payments = match_non_sales_to_bs(non_sales_rows, payments)

    # 3. Sales (skipped in fast mode; qtySold will be derived from stock-movement POS Sales)
    sales_agg = {}
    if not fast:
        sales_rows = fetch_sales_menu_cogs_day(client, branch_id, date_str, "Sales")
        for r in sales_rows:
            code = str(r.get("menuCode") or "").strip()
            name = str(r.get("menuName") or "").strip()
            key = code or name
            if key not in sales_agg:
                sales_agg[key] = {
                    "code": code,
                    "name": name,
                    "category": r.get("menuCategory") or "",
                    "subCategory": r.get("menuCategoryDetail") or "",
                    "qty": 0.0,
                    "total": 0.0,
                    "cogs": 0.0
                }
            sales_agg[key]["qty"] += float(r.get("qty") or 0)
            sales_agg[key]["total"] += float(r.get("total") or 0)
            sales_agg[key]["cogs"] += float(r.get("cogsTotal") or 0)

    bs_agg = {}
    for r in bs_rows:
        code = str(r.get("menuCode") or "").strip()
        name = str(r.get("menuName") or "").strip()
        key = code or name
        if key not in bs_agg:
            bs_agg[key] = {
                "code": code,
                "name": name,
                "category": r.get("menuCategory") or "",
                "subCategory": r.get("menuCategoryDetail") or "",
                "qty": 0.0,
                "total": 0.0,
                "cogs": 0.0,
                "methods": set()
            }
        bs_agg[key]["qty"] += float(r.get("qty") or 0)
        bs_agg[key]["total"] += float(r.get("total") or 0)
        bs_agg[key]["cogs"] += float(r.get("cogsTotal") or 0)
        bs_agg[key]["methods"].add(r.get("bsMethod") or "BS")

    for v in bs_agg.values():
        v["methods"] = sorted(v["methods"])

    day_data = {
        "date": date_str,
        "branchCode": branch_code,
        "branchID": branch_id,
        "hasSales": not fast,
        "bsPayments": bs_payments,
        "sales": list(sales_agg.values()),
        "bs": list(bs_agg.values()),
        "syncedAt": datetime.datetime.now().isoformat(timespec="seconds")
    }

    atomic_write_json(cache_file, day_data)
    return day_data


def get_outlet_location(client, branch_id):
    """Find the Outlet locationName for a branch via /branch-product/{branchID}/location."""
    try:
        res = client._request(f"/branch-product/{branch_id}/location")
        locs = res.get("result") or []
        for loc in locs:
            name = (loc.get("locationName") or "").strip()
            if "outlet" in name.lower():
                return name
    except Exception:
        pass
    return None


def parse_batch_pcs_multiplier(uom_str):
    """Return (multiplier, normalized_uom) for UOMs like 'Batch@ 12 Pcs' -> (12.0, 'Pcs')."""
    u = str(uom_str or "").strip()
    m = re.search(r"@\s*(\d+(?:\.\d+)?)\s*pcs\b", u, re.IGNORECASE)
    if m:
        mult = float(m.group(1))
        if mult > 0:
            return mult, "Pcs"
    return 1.0, (u or "Pcs")


def clean_qty(val, uom="Pcs"):
    v = float(val or 0.0)
    if str(uom or "").strip().lower() == "pcs" and abs(v - round(v)) < 0.05:
        return float(round(v))
    return round(v, 2)


def fetch_stock_movement_product_in(client, branch_code, start_date, end_date, location_name=None, force=False, job_file=None):
    """Fetch Stock Movement for period (filtered to Outlet location if found) and aggregate Product In (excluding Beginning)."""
    os.makedirs(os.path.join(CACHE_DIR, branch_code), exist_ok=True)
    loc_tag = (location_name or "ALL").replace(" ", "_")
    sm_cache = os.path.join(CACHE_DIR, branch_code, f"sm_v2_{loc_tag}_{start_date}_{end_date}.json")
    if os.path.exists(sm_cache) and not force:
        with open(sm_cache, "r", encoding="utf-8") as f:
            return json.load(f)

    params = {
        "startPeriod": start_date,
        "endPeriod": end_date,
        "branchCode": branch_code,
        "page": 1,
        "limit": 100
    }
    if location_name:
        params["location"] = location_name

    loc_lbl = location_name or "Outlet"
    write_job(job_file, "running", f"Menarik Stock Movement {loc_lbl} {branch_code} (membuka halaman 1)...")
    q1 = urllib.parse.urlencode(params)
    first = client._request(f"/report/stock-movement?{q1}")
    res = first.get("result", {})
    count = res.get("count", 0) or 0
    rows = list(res.get("data", []))
    total_pages = (count + 99) // 100

    if total_pages > 1:
        write_job(job_file, "running", f"Menarik Stock Movement {loc_lbl} {branch_code} (halaman 1/{total_pages})...")
        def fetch_page(p):
            p_params = dict(params)
            p_params["page"] = p
            qp = urllib.parse.urlencode(p_params)
            r = client._request(f"/report/stock-movement?{qp}")
            return r.get("result", {}).get("data", [])

        done_p = 1
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
            futs = [ex.submit(fetch_page, p) for p in range(2, total_pages + 1)]
            for fut in concurrent.futures.as_completed(futs):
                rows.extend(fut.result())
                done_p += 1
                write_job(job_file, "running", f"Menarik Stock Movement {loc_lbl} {branch_code} (halaman {done_p}/{total_pages})...")

    prod_in = {}
    tx_summary = {}
    daily_sm = []
    for r in rows:
        t = r.get("transactionType") or ""
        code = str(r.get("productCode") or "").strip()
        name = str(r.get("productName") or "").strip()
        key = code or name
        raw_uom = r.get("UOM") or ""
        mult, norm_uom = parse_batch_pcs_multiplier(raw_uom)
        qbal = clean_qty(float(r.get("qtyBalance") or 0) * mult, norm_uom)
        if key not in prod_in:
            prod_in[key] = {
                "code": code,
                "name": name,
                "uom": norm_uom,
                "qtyOpening": 0.0,
                "qtyIn": 0.0,
                "amountIn": 0.0,
                "qtyOutSales": 0.0,
                "amountOutSales": 0.0,
                "qtyBalance": qbal,
                "txTypes": {}
            }
        prod_in[key]["qtyBalance"] = qbal
        qin = clean_qty(float(r.get("qtyIn") or 0) * mult, norm_uom)
        ain = float(r.get("amountIn") or 0)
        qout_raw = clean_qty(float(r.get("qtyOut") or 0) * mult, norm_uom)
        aout_raw = float(r.get("amountOut") or 0)

        # Pisahkan Saldo Awal (Beginning) dari Qty Masuk / Produksi bulan berjalan
        if t == "Beginning":
            prod_in[key]["qtyOpening"] = clean_qty(prod_in[key].get("qtyOpening", 0.0) + qin, norm_uom)
            continue

        is_stf_out = (t == "Simple Transfer" and qout_raw > 0)
        qout = qout_raw if t in ("POS Sales", "Simple Sales") else 0.0
        aout = aout_raw if t in ("POS Sales", "Simple Sales") else 0.0

        if qin <= 0 and qout <= 0 and not is_stf_out:
            continue
        if qin > 0:
            tx_summary[t] = round(tx_summary.get(t, 0) + qin, 2)
        if is_stf_out:
            tx_summary["Simple Transfer Out (-)"] = round(tx_summary.get("Simple Transfer Out (-)", 0) + qout_raw, 2)

        dstr = str(r.get("documentDate") or start_date)[:10]
        net_in = qin - (qout_raw if is_stf_out else 0.0)
        if net_in != 0 or qout > 0:
            daily_sm.append({"date": dstr, "code": code, "name": name, "in": net_in, "outSales": qout})

        prod_in[key]["qtyIn"] = clean_qty(prod_in[key]["qtyIn"] + qin, norm_uom)
        prod_in[key]["amountIn"] += ain
        if is_stf_out:
            prod_in[key]["qtyIn"] = clean_qty(prod_in[key]["qtyIn"] - qout_raw, norm_uom)
            prod_in[key]["amountIn"] -= aout_raw
        prod_in[key]["qtyOutSales"] = clean_qty(prod_in[key]["qtyOutSales"] + qout, norm_uom)
        prod_in[key]["amountOutSales"] += aout
        if qin > 0:
            prod_in[key]["txTypes"][t] = round(prod_in[key]["txTypes"].get(t, 0) + qin, 2)

    result = {
        "startDate": start_date,
        "endDate": end_date,
        "totalRowsScanned": len(rows),
        "txSummary": tx_summary,
        "items": list(prod_in.values()),
        "dailySm": daily_sm,
        "syncedAt": datetime.datetime.now().isoformat(timespec="seconds")
    }
    atomic_write_json(sm_cache, result)
    return result


def build_monthly_report(branch_obj, month_str, start_date, end_date, force=False, fast=True, client=None, synced_by=None, job_file=None):
    if client is None:
        cfg = load_config()
        client = ESBClient(cfg["base_url"], cfg["username"], cfg["password"])
        client.login()
        if not synced_by:
            synced_by = cfg.get("username")

    branch_id = branch_obj["branchID"]
    branch_code = branch_obj["branchCode"]
    branch_name = branch_obj["branchName"]

    master = load_master_products()
    by_code = master.get("by_code", {})
    by_name = master.get("by_name", {})

    # Build list of dates from start_date to end_date
    d0 = datetime.date.fromisoformat(start_date)
    d1 = datetime.date.fromisoformat(end_date)
    dates = []
    cur = d0
    while cur <= d1:
        dates.append(cur.isoformat())
        cur += datetime.timedelta(days=1)

    today_str = datetime.date.today().isoformat()

    # Sync each day (force refresh for today if needed, or when force=True)
    write_job(job_file, "running", f"Menarik data BS & Penjualan {branch_code} (0/{len(dates)} hari)...")
    days_data = []
    done_cnt = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
        futures = {
            ex.submit(sync_day, client, branch_id, branch_code, d, force or (d == today_str), fast): d
            for d in dates
        }
        for fut in concurrent.futures.as_completed(futures):
            days_data.append(fut.result())
            done_cnt += 1
            write_job(job_file, "running", f"Menarik data BS & Penjualan {branch_code} ({done_cnt}/{len(dates)} hari)...")

    # Fetch Stock Movement Product In (Outlet only)
    write_job(job_file, "running", f"Mengecek lokasi Gudang Outlet {branch_code}...")
    outlet_loc = get_outlet_location(client, branch_id)
    sm_data = fetch_stock_movement_product_in(client, branch_code, start_date, end_date, location_name=outlet_loc, force=force, job_file=job_file)

    # Combine per item using Master Product
    items_map = {}

    def get_or_create_item(code, name, fallback_cat="", fallback_sub="", uom=""):
        m = by_code.get(code) or by_name.get((name or "").lower())
        canonical_code = (m.get("productCode") if m else code) or name
        canonical_name = (m.get("productName") if m else name) or code
        cat = (m.get("categoryName") if m else fallback_cat) or fallback_cat or "Lainnya"
        sub = (m.get("subCategoryName") if m else fallback_sub) or fallback_sub or "-"
        key = canonical_code
        if key not in items_map:
            items_map[key] = {
                "productCode": canonical_code,
                "productName": canonical_name,
                "category": cat,
                "subCategory": sub,
                "uom": uom or "Pcs",
                "qtyIn": 0.0,
                "amountIn": 0.0,
                "qtySold": 0.0,
                "salesAmount": 0.0,
                "salesCogs": 0.0,
                "qtyBS": 0.0,
                "bsAmount": 0.0,
                "bsCogs": 0.0,
                "qtyBalance": 0.0,
                "bsMethods": set(),
                "inTxTypes": {}
            }
        else:
            if uom and items_map[key]["uom"] == "Pcs":
                items_map[key]["uom"] = uom
            if items_map[key]["category"] == "Lainnya" and cat != "Lainnya":
                items_map[key]["category"] = cat
            if items_map[key]["subCategory"] == "-" and sub != "-":
                items_map[key]["subCategory"] = sub
        return items_map[key]

    # 1. Stock Movement Product In (and POS Sales Out in fast mode)
    for it in sm_data.get("items", []):
        row = get_or_create_item(it["code"], it["name"], uom=it.get("uom", ""))
        row["qtyIn"] += float(it.get("qtyIn") or 0)
        row["amountIn"] += float(it.get("amountIn") or 0)
        row["qtyBalance"] = float(it.get("qtyBalance") or 0)
        if fast:
            row["qtySold"] += float(it.get("qtyOutSales") or 0)
            row["salesCogs"] += float(it.get("amountOutSales") or 0)
        for t, q in (it.get("txTypes") or {}).items():
            row["inTxTypes"][t] = row["inTxTypes"].get(t, 0) + q

    # 2. Daily Sales & BS
    bs_payment_totals = {}
    for d in days_data:
        for bp in d.get("bsPayments", []):
            mname = bp["paymentMethodName"]
            if mname not in bs_payment_totals:
                bs_payment_totals[mname] = {"paymentMethodName": mname, "count": 0, "amount": 0.0}
            bs_payment_totals[mname]["count"] += int(bp.get("paymentCount") or 0)
            bs_payment_totals[mname]["amount"] += float(bp.get("paymentAmount") or 0)

        if not fast:
            for s in d.get("sales", []):
                row = get_or_create_item(s["code"], s["name"], s.get("category", ""), s.get("subCategory", ""))
                row["qtySold"] += float(s.get("qty") or 0)
                row["salesAmount"] += float(s.get("total") or 0)
                row["salesCogs"] += float(s.get("cogs") or 0)

        for b in d.get("bs", []):
            row = get_or_create_item(b["code"], b["name"], b.get("category", ""), b.get("subCategory", ""))
            row["qtyBS"] += float(b.get("qty") or 0)
            row["bsAmount"] += float(b.get("total") or 0)
            row["bsCogs"] += float(b.get("cogs") or 0)
            for m in b.get("methods", []):
                row["bsMethods"].add(m)

    if fast:
        for row in items_map.values():
            if row["qtyBS"] > 0 and row["qtySold"] >= row["qtyBS"]:
                row["qtySold"] -= row["qtyBS"]

    # Finalize items list (only items with movement/sales/bs)
    by_item = []
    cat_map = {}
    sub_map = {}
    totals = {
        "qtyIn": 0.0, "amountIn": 0.0,
        "qtySold": 0.0, "salesAmount": 0.0, "salesCogs": 0.0,
        "qtyBS": 0.0, "bsAmount": 0.0, "bsCogs": 0.0, "qtyBalance": 0.0,
    }

    NON_FINISHED_CATS = {
        "Raw Material", "Semi Finished Goods", "Verpacking",
        "Machine & Equipment", "Building", "Computer Hardware",
        "Computer Software", "Furniture & Fixture", "Operating Supplies",
        "Inventory Fuel", "Vehicle", "Pre Opening", "Renovation Project",
        "Electrical Installation", "Design Graphic", "Sales Marketing"
    }
    EXCLUDED_CATS_LOWER = {"food", "beverages", "beverage", "consignment", "consigment", "voucher"}

    daily_by_cat = {}
    def add_daily_cat(dstr, code, name, fallback_cat="", qin=0.0, qsold=0.0, qbs=0.0):
        m = by_code.get(code) or by_name.get((name or "").lower())
        cat = (m.get("categoryName") if m else fallback_cat) or fallback_cat or "Lainnya"
        if str(cat).strip().lower() in EXCLUDED_CATS_LOWER:
            return
        if cat in NON_FINISHED_CATS and qbs <= 0:
            return
        dc = daily_by_cat.setdefault(dstr, {}).setdefault(cat, {"in": 0.0, "sold": 0.0, "bs": 0.0})
        dc["in"] += qin
        dc["sold"] += qsold
        dc["bs"] += qbs

    for dsm in sm_data.get("dailySm", []):
        add_daily_cat(dsm["date"], dsm["code"], dsm["name"], "", qin=float(dsm.get("in") or 0), qsold=(float(dsm.get("outSales") or 0) if fast else 0.0))
    for d in days_data:
        ddate = d.get("date") or start_date
        if not fast:
            for s in d.get("sales", []):
                add_daily_cat(ddate, s["code"], s["name"], s.get("category", ""), qsold=float(s.get("qty") or 0))
        for b in d.get("bs", []):
            qbs = float(b.get("qty") or 0)
            add_daily_cat(ddate, b["code"], b["name"], b.get("category", ""), qsold=(-qbs if fast else 0.0), qbs=qbs)

    bs_item_cnt = 0
    over2_cnt = 0
    for row in items_map.values():
        if str(row["category"] or "").strip().lower() in EXCLUDED_CATS_LOWER:
            continue
        if row["category"] in NON_FINISHED_CATS and row["qtyBS"] == 0:
            continue
        _, norm_u = parse_batch_pcs_multiplier(row.get("uom", "Pcs"))
        row["uom"] = norm_u
        row["qtyIn"] = clean_qty(row["qtyIn"], norm_u)
        row["qtySold"] = clean_qty(row["qtySold"], norm_u)
        row["qtyBS"] = clean_qty(row["qtyBS"], norm_u)
        row["qtyBalance"] = clean_qty(row["qtyBalance"], norm_u)
        if row["qtyIn"] == 0 and row["qtySold"] == 0 and row["qtyBS"] == 0:
            continue
        row["bsMethods"] = sorted(row["bsMethods"])
        row["bsRatioInPct"] = round((row["qtyBS"] / row["qtyIn"] * 100.0), 2) if row["qtyIn"] > 0 else None
        denom_sales_bs = row["qtySold"] + row["qtyBS"]
        row["bsRatioOutPct"] = round((row["qtyBS"] / denom_sales_bs * 100.0), 2) if denom_sales_bs > 0 else None
        if row["qtyBS"] > 0:
            bs_item_cnt += 1
            if (row["bsRatioInPct"] or 0) > 2.0:
                over2_cnt += 1

        by_item.append(row)

        cat = row["category"]
        if cat not in cat_map:
            cat_map[cat] = {
                "category": cat,
                "itemCount": 0,
                "bsItemCount": 0,
                "qtyIn": 0.0, "amountIn": 0.0,
                "qtySold": 0.0, "salesAmount": 0.0, "salesCogs": 0.0,
                "qtyBS": 0.0, "bsAmount": 0.0, "bsCogs": 0.0, "qtyBalance": 0.0,
            }
        cm = cat_map[cat]
        cm["itemCount"] += 1
        if row["qtyBS"] > 0:
            cm["bsItemCount"] += 1
        for k in ["qtyIn", "amountIn", "qtySold", "salesAmount", "salesCogs", "qtyBS", "bsAmount", "bsCogs", "qtyBalance"]:
            cm[k] += row[k]
            totals[k] += row[k]

        sub = row.get("subCategory") or "-"
        if sub not in sub_map:
            sub_map[sub] = {
                "subCategory": sub,
                "category": cat,
                "itemCount": 0,
                "qtyIn": 0.0, "qtySold": 0.0, "qtyBS": 0.0, "bsAmount": 0.0, "bsCogs": 0.0
            }
        sm_sub = sub_map[sub]
        sm_sub["itemCount"] += 1
        for k in ["qtyIn", "qtySold", "qtyBS", "bsAmount", "bsCogs"]:
            sm_sub[k] += row[k]

    by_category = []
    for cm in cat_map.values():
        cm["bsRatioInPct"] = round((cm["qtyBS"] / cm["qtyIn"] * 100.0), 2) if cm["qtyIn"] > 0 else None
        denom = cm["qtySold"] + cm["qtyBS"]
        cm["bsRatioOutPct"] = round((cm["qtyBS"] / denom * 100.0), 2) if denom > 0 else None
        by_category.append(cm)

    by_sub_category = []
    for sm_sub in sub_map.values():
        sm_sub["bsRatioInPct"] = round((sm_sub["qtyBS"] / sm_sub["qtyIn"] * 100.0), 2) if sm_sub["qtyIn"] > 0 else None
        by_sub_category.append(sm_sub)

    by_category.sort(key=lambda x: (-x["qtyBS"], -x["bsAmount"], x["category"]))
    by_sub_category.sort(key=lambda x: (-x["qtyBS"], -x["qtyIn"], x["subCategory"]))
    by_item.sort(key=lambda x: (-x["qtyBS"], -x["bsAmount"], x["productName"]))

    for k in ["qtyIn", "qtySold", "qtyBS", "qtyBalance"]:
        totals[k] = round(totals[k], 2)
    totals["itemCount"] = len(by_item)
    totals["bsItemCount"] = bs_item_cnt
    totals["over2Count"] = over2_cnt
    totals["bsRatioInPct"] = round((totals["qtyBS"] / totals["qtyIn"] * 100.0), 2) if totals["qtyIn"] > 0 else 0.0
    denom_all = totals["qtySold"] + totals["qtyBS"]
    totals["bsRatioOutPct"] = round((totals["qtyBS"] / denom_all * 100.0), 2) if denom_all > 0 else 0.0

    report = {
        "meta": {
            "branchID": branch_id,
            "branchCode": branch_code,
            "branchName": branch_name,
            "outletLocation": outlet_loc or "Semua Lokasi",
            "month": month_str,
            "startDate": start_date,
            "endDate": end_date,
            "daysCount": len(dates),
            "generatedAt": datetime.datetime.now().isoformat(timespec="seconds"),
            "syncedBy": synced_by or "",
            "stockMovementTxSummary": sm_data.get("txSummary", {}),
            "bsPaymentAudit": sorted(bs_payment_totals.values(), key=lambda x: x["paymentMethodName"]),
        },
        "summary": totals,
        "byCategory": by_category,
        "bySubCategory": by_sub_category,
        "dailyByCategory": {k: daily_by_cat[k] for k in sorted(daily_by_cat.keys())},
        "byItem": by_item
    }

    os.makedirs(REPORTS_DIR, exist_ok=True)
    out_file = os.path.join(REPORTS_DIR, f"{branch_code}_{month_str}.json")
    atomic_write_json(out_file, report, indent=2)

    return out_file, report


def build_consolidated_report(branches, month_str, start_date, end_date, force=False, fast=True):
    """Sync all outlet branches and build consolidated ALL_{month}.json."""
    cfg = load_config()
    client = ESBClient(cfg["base_url"], cfg["username"], cfg["password"])
    client.login()

    outlet_branches = []
    for b in branches:
        if b["branchCode"] in ("HOF", "SMTR", "SAIL"):
            continue
        loc = get_outlet_location(client, b["branchID"])
        if loc:
            outlet_branches.append((b, loc))

    by_branch = []
    item_map = {}
    cat_map = {}
    audit_map = {}
    totals = {
        "qtyIn": 0.0, "amountIn": 0.0,
        "qtySold": 0.0, "salesAmount": 0.0, "salesCogs": 0.0,
        "qtyBS": 0.0, "bsAmount": 0.0, "bsCogs": 0.0, "qtyBalance": 0.0,
    }

    for b, loc in outlet_branches:
        _, rep = build_monthly_report(b, month_str, start_date, end_date, force=force, fast=fast)
        s = rep["summary"]
        by_branch.append({
            "branchID": b["branchID"],
            "branchCode": b["branchCode"],
            "branchName": b["branchName"],
            "outletLocation": loc,
            "itemCount": len(rep["byItem"]),
            "qtyIn": s["qtyIn"],
            "amountIn": s["amountIn"],
            "qtySold": s["qtySold"],
            "salesAmount": s["salesAmount"],
            "qtyBS": s["qtyBS"],
            "bsAmount": s["bsAmount"],
            "bsCogs": s["bsCogs"],
            "bsRatioInPct": s["bsRatioInPct"],
            "bsRatioOutPct": s["bsRatioOutPct"],
        })

        for k in totals:
            totals[k] += s[k]

        for bp in rep["meta"].get("bsPaymentAudit", []):
            mn = bp["paymentMethodName"]
            if mn not in audit_map:
                audit_map[mn] = {"paymentMethodName": mn, "count": 0, "amount": 0.0}
            audit_map[mn]["count"] += bp["count"]
            audit_map[mn]["amount"] += bp["amount"]

        for it in rep["byItem"]:
            key = it["productCode"]
            if key not in item_map:
                item_map[key] = {
                    "productCode": it["productCode"],
                    "productName": it["productName"],
                    "category": it["category"],
                    "subCategory": it["subCategory"],
                    "uom": it["uom"],
                    "qtyIn": 0.0, "amountIn": 0.0,
                    "qtySold": 0.0, "salesAmount": 0.0, "salesCogs": 0.0,
                    "qtyBS": 0.0, "bsAmount": 0.0, "bsCogs": 0.0,
                    "bsMethods": set(),
                }
            dst = item_map[key]
            for k in ["qtyIn", "amountIn", "qtySold", "salesAmount", "salesCogs", "qtyBS", "bsAmount", "bsCogs"]:
                dst[k] += it[k]
            for m in it.get("bsMethods", []):
                dst["bsMethods"].add(m)

    by_item = []
    for row in item_map.values():
        row["bsMethods"] = sorted(row["bsMethods"])
        row["bsRatioInPct"] = round((row["qtyBS"] / row["qtyIn"] * 100.0), 2) if row["qtyIn"] > 0 else None
        denom = row["qtySold"] + row["qtyBS"]
        row["bsRatioOutPct"] = round((row["qtyBS"] / denom * 100.0), 2) if denom > 0 else None
        by_item.append(row)

        cat = row["category"]
        if cat not in cat_map:
            cat_map[cat] = {
                "category": cat, "itemCount": 0, "bsItemCount": 0,
                "qtyIn": 0.0, "amountIn": 0.0,
                "qtySold": 0.0, "salesAmount": 0.0, "salesCogs": 0.0,
                "qtyBS": 0.0, "bsAmount": 0.0, "bsCogs": 0.0,
            }
        cm = cat_map[cat]
        cm["itemCount"] += 1
        if row["qtyBS"] > 0:
            cm["bsItemCount"] += 1
        for k in ["qtyIn", "amountIn", "qtySold", "salesAmount", "salesCogs", "qtyBS", "bsAmount", "bsCogs"]:
            cm[k] += row[k]

    by_category = []
    for cm in cat_map.values():
        cm["bsRatioInPct"] = round((cm["qtyBS"] / cm["qtyIn"] * 100.0), 2) if cm["qtyIn"] > 0 else None
        denom = cm["qtySold"] + cm["qtyBS"]
        cm["bsRatioOutPct"] = round((cm["qtyBS"] / denom * 100.0), 2) if denom > 0 else None
        by_category.append(cm)

    by_branch.sort(key=lambda x: (-x["qtyBS"], -x["bsAmount"]))
    by_category.sort(key=lambda x: (-x["qtyBS"], -x["bsAmount"], x["category"]))
    by_item.sort(key=lambda x: (-x["qtyBS"], -x["bsAmount"], x["productName"]))

    for k in ["qtyIn", "qtySold", "qtyBS", "qtyBalance"]:
        totals[k] = round(totals[k], 2)
    totals["itemCount"] = len(by_item)
    totals["bsItemCount"] = sum(1 for x in by_item if x["qtyBS"] > 0)
    totals["over2Count"] = sum(1 for x in by_item if x["qtyBS"] > 0 and (x.get("bsRatioInPct") or 0) > 2.0)
    totals["bsRatioInPct"] = round((totals["qtyBS"] / totals["qtyIn"] * 100.0), 2) if totals["qtyIn"] > 0 else 0.0
    denom_all = totals["qtySold"] + totals["qtyBS"]
    totals["bsRatioOutPct"] = round((totals["qtyBS"] / denom_all * 100.0), 2) if denom_all > 0 else 0.0

    report = {
        "meta": {
            "branchID": 0,
            "branchCode": "ALL",
            "branchName": f"Semua Cabang ({len(by_branch)} Outlet)",
            "outletLocation": "Semua Outlet Cabang",
            "month": month_str,
            "startDate": start_date,
            "endDate": end_date,
            "daysCount": (datetime.date.fromisoformat(end_date) - datetime.date.fromisoformat(start_date)).days + 1,
            "generatedAt": datetime.datetime.now().isoformat(timespec="seconds"),
            "stockMovementTxSummary": {},
            "bsPaymentAudit": sorted(audit_map.values(), key=lambda x: x["paymentMethodName"]),
        },
        "summary": totals,
        "byBranch": by_branch,
        "byCategory": by_category,
        "byItem": by_item,
    }

    os.makedirs(REPORTS_DIR, exist_ok=True)
    out_file = os.path.join(REPORTS_DIR, f"ALL_{month_str}.json")
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    return out_file, report


def rebuild_all_from_saved_branches(month_str):
    """Rebuild ALL_{month_str}.json by consolidating all saved {BRANCH}_{month_str}.json files."""
    if not os.path.isdir(REPORTS_DIR):
        return None
    branch_files = sorted(
        f for f in os.listdir(REPORTS_DIR)
        if f.endswith(f"_{month_str}.json") and not f.startswith("ALL_")
    )
    if not branch_files:
        return None

    all_by_branch = []
    all_items = {}
    all_audit = {}
    all_daily = {}
    tx_sum = {}
    all_totals = {
        "qtyIn": 0.0, "amountIn": 0.0, "qtySold": 0.0, "salesAmount": 0.0,
        "salesCogs": 0.0, "qtyBS": 0.0, "bsAmount": 0.0, "bsCogs": 0.0, "qtyBalance": 0.0
    }
    min_start, max_end = None, None

    for fname in branch_files:
        fpath = os.path.join(REPORTS_DIR, fname)
        try:
            with open(fpath, "r", encoding="utf-8") as f:
                rep = json.load(f)
        except Exception:
            continue
        meta = rep.get("meta") or {}
        summ = rep.get("summary") or {}
        bcode = meta.get("branchCode") or fname.split("_")[0]
        s_dt = meta.get("startDate")
        e_dt = meta.get("endDate")
        if s_dt and (min_start is None or s_dt < min_start):
            min_start = s_dt
        if e_dt and (max_end is None or e_dt > max_end):
            max_end = e_dt

        b_items = [
            it for it in (rep.get("byItem") or [])
            if str(it.get("category") or "").strip().lower() not in {"food", "beverages", "beverage", "consignment", "consigment", "voucher"}
        ]
        b_bs_cnt = sum(1 for it in b_items if float(it.get("qtyBS", 0) or 0) > 0)
        b_over2_cnt = sum(1 for it in b_items if float(it.get("qtyBS", 0) or 0) > 0 and float(it.get("bsRatioInPct") or 0) > 2.0)
        b_bal = summ.get("qtyBalance", (summ.get("qtyIn", 0.0) - summ.get("qtySold", 0.0) - summ.get("qtyBS", 0.0)))
        all_by_branch.append({
            "branchID": meta.get("branchID", 0),
            "branchCode": bcode,
            "branchName": meta.get("branchName", bcode),
            "outletLocation": meta.get("outletLocation", "Outlet"),
            "startDate": s_dt or "",
            "endDate": e_dt or "",
            "daysCount": meta.get("daysCount", 0),
            "itemCount": len(b_items),
            "bsItemCount": b_bs_cnt,
            "over2Count": b_over2_cnt,
            "qtyIn": round(float(summ.get("qtyIn", 0.0) or 0.0), 2),
            "amountIn": summ.get("amountIn", 0.0),
            "qtySold": round(float(summ.get("qtySold", 0.0) or 0.0), 2),
            "salesAmount": summ.get("salesAmount", 0.0),
            "qtyBS": round(float(summ.get("qtyBS", 0.0) or 0.0), 2),
            "bsAmount": summ.get("bsAmount", 0.0),
            "bsCogs": summ.get("bsCogs", 0.0),
            "qtyBalance": round(float(b_bal or 0.0), 2),
            "bsRatioInPct": summ.get("bsRatioInPct", 0.0),
            "bsRatioOutPct": summ.get("bsRatioOutPct", 0.0),
        })

        for k in ["qtyIn", "amountIn", "qtySold", "salesAmount", "salesCogs", "qtyBS", "bsAmount", "bsCogs"]:
            all_totals[k] += float(summ.get(k, 0.0) or 0.0)
        all_totals["qtyBalance"] += float(b_bal or 0.0)

        for tk, tv in (meta.get("stockMovementTxSummary") or {}).items():
            if tk == "Beginning":
                continue
            tx_sum[tk] = round(tx_sum.get(tk, 0.0) + float(tv or 0.0), 2)

        for a in (meta.get("bsPaymentAudit") or []):
            mn = a.get("paymentMethodName") or "BS"
            all_audit.setdefault(mn, {"paymentMethodName": mn, "count": 0, "amount": 0.0})
            all_audit[mn]["count"] += int(a.get("count", 0) or 0)
            all_audit[mn]["amount"] += float(a.get("amount", 0.0) or 0.0)

        dbc = rep.get("dailyByCategory") or {}
        if isinstance(dbc, dict):
            for dk, cats in dbc.items():
                if not isinstance(cats, dict):
                    continue
                for ck, vals in cats.items():
                    if str(ck or "").strip().lower() in {"food", "beverages", "beverage", "consignment", "consigment", "voucher"}:
                        continue
                    dst_d = all_daily.setdefault(dk, {}).setdefault(ck, {"in": 0.0, "sold": 0.0, "bs": 0.0})
                    dst_d["in"] += float(vals.get("in", 0.0) or 0.0)
                    dst_d["sold"] += float(vals.get("sold", 0.0) or 0.0)
                    dst_d["bs"] += float(vals.get("bs", 0.0) or 0.0)

        for it in b_items:
            pcode = str(it.get("productCode") or it.get("productName") or "").strip()
            if not pcode:
                continue
            if pcode not in all_items:
                all_items[pcode] = {
                    "productCode": it.get("productCode", pcode),
                    "productName": it.get("productName", pcode),
                    "category": it.get("category", "Lainnya"),
                    "subCategory": it.get("subCategory", "-"),
                    "uom": it.get("uom", ""),
                    "qtyIn": 0.0, "amountIn": 0.0, "qtySold": 0.0, "salesAmount": 0.0, "salesCogs": 0.0,
                    "qtyBS": 0.0, "bsAmount": 0.0, "bsCogs": 0.0, "qtyBalance": 0.0,
                    "bsMethods": set(),
                }
            dst = all_items[pcode]
            for k in ["qtyIn", "amountIn", "qtySold", "salesAmount", "salesCogs", "qtyBS", "bsAmount", "bsCogs"]:
                dst[k] += float(it.get(k, 0.0) or 0.0)
            it_bal = it.get("qtyBalance", (float(it.get("qtyIn", 0.0) or 0.0) - float(it.get("qtySold", 0.0) or 0.0) - float(it.get("qtyBS", 0.0) or 0.0)))
            dst["qtyBalance"] += float(it_bal or 0.0)
            for m in (it.get("bsMethods") or []):
                dst["bsMethods"].add(m)

    all_item_list = []
    all_cat_map = {}
    all_sub_map = {}
    for it in all_items.values():
        it["bsMethods"] = sorted(it["bsMethods"])
        it["bsRatioInPct"] = round((it["qtyBS"] / it["qtyIn"] * 100.0), 2) if it["qtyIn"] > 0 else None
        denom = it["qtySold"] + it["qtyBS"]
        it["bsRatioOutPct"] = round((it["qtyBS"] / denom * 100.0), 2) if denom > 0 else None
        all_item_list.append(it)

        c = it["category"]
        all_cat_map.setdefault(c, {
            "category": c, "itemCount": 0, "bsItemCount": 0,
            "qtyIn": 0.0, "amountIn": 0.0, "qtySold": 0.0, "salesAmount": 0.0, "salesCogs": 0.0,
            "qtyBS": 0.0, "bsAmount": 0.0, "bsCogs": 0.0, "qtyBalance": 0.0
        })
        all_cat_map[c]["itemCount"] += 1
        if it["qtyBS"] > 0:
            all_cat_map[c]["bsItemCount"] += 1
        for k in all_totals:
            all_cat_map[c][k] += it[k]

        s = it["subCategory"]
        all_sub_map.setdefault(s, {
            "subCategory": s, "category": c, "itemCount": 0,
            "qtyIn": 0.0, "qtySold": 0.0, "qtyBS": 0.0, "bsAmount": 0.0, "bsCogs": 0.0, "qtyBalance": 0.0
        })
        all_sub_map[s]["itemCount"] += 1
        for k in ["qtyIn", "qtySold", "qtyBS", "bsAmount", "bsCogs", "qtyBalance"]:
            all_sub_map[s][k] += it[k]

    all_cats = []
    for cm in all_cat_map.values():
        cm["bsRatioInPct"] = round((cm["qtyBS"] / cm["qtyIn"] * 100.0), 2) if cm["qtyIn"] > 0 else None
        denom = cm["qtySold"] + cm["qtyBS"]
        cm["bsRatioOutPct"] = round((cm["qtyBS"] / denom * 100.0), 2) if denom > 0 else None
        all_cats.append(cm)

    all_subs = []
    for sm in all_sub_map.values():
        sm["bsRatioInPct"] = round((sm["qtyBS"] / sm["qtyIn"] * 100.0), 2) if sm["qtyIn"] > 0 else None
        all_subs.append(sm)

    all_by_branch.sort(key=lambda x: (-x["qtyBS"], -x["bsAmount"]))
    all_cats.sort(key=lambda x: (-x["qtyBS"], -x["bsAmount"]))
    all_subs.sort(key=lambda x: (-x["qtyBS"], -x["qtyIn"]))
    all_item_list.sort(key=lambda x: (-x["qtyBS"], -x["bsAmount"]))

    for k in ["qtyIn", "qtySold", "qtyBS", "qtyBalance"]:
        all_totals[k] = round(all_totals[k], 2)
    all_totals["itemCount"] = len(all_item_list)
    all_totals["bsItemCount"] = sum(1 for x in all_item_list if x["qtyBS"] > 0)
    all_totals["over2Count"] = sum(1 for x in all_item_list if x["qtyBS"] > 0 and (x.get("bsRatioInPct") or 0) > 2.0)
    all_totals["bsRatioInPct"] = round((all_totals["qtyBS"] / all_totals["qtyIn"] * 100.0), 2) if all_totals["qtyIn"] > 0 else 0.0
    denom_a = all_totals["qtySold"] + all_totals["qtyBS"]
    all_totals["bsRatioOutPct"] = round((all_totals["qtyBS"] / denom_a * 100.0), 2) if denom_a > 0 else 0.0

    expected_branches = len(all_by_branch)
    branches_master_path = os.path.join(DATA_DIR, "branches.json")
    if os.path.exists(branches_master_path):
        try:
            b_list = json.load(open(branches_master_path, encoding="utf-8"))
            exp_cnt = sum(1 for b in b_list if b.get("branchCode") not in ("HOF", "SMTR", "SAIL"))
            if exp_cnt > expected_branches:
                expected_branches = exp_cnt
        except Exception:
            pass

    start_d = min_start or f"{month_str}-01"
    end_d = max_end or f"{month_str}-28"
    try:
        days_cnt = (datetime.date.fromisoformat(end_d) - datetime.date.fromisoformat(start_d)).days + 1
    except Exception:
        days_cnt = 30

    all_rep = {
        "meta": {
            "branchID": 0,
            "branchCode": "ALL",
            "branchName": f"Semua Cabang ({len(all_by_branch)} Cabang)",
            "syncedBranchCount": len(all_by_branch),
            "expectedBranchCount": expected_branches,
            "outletLocation": "Semua Outlet Cabang",
            "month": month_str,
            "startDate": start_d,
            "endDate": end_d,
            "daysCount": days_cnt,
            "generatedAt": datetime.datetime.now().isoformat(timespec="seconds"),
            "stockMovementTxSummary": tx_sum,
            "bsPaymentAudit": sorted(all_audit.values(), key=lambda x: x["paymentMethodName"]),
        },
        "summary": all_totals,
        "byBranch": all_by_branch,
        "byCategory": all_cats,
        "bySubCategory": all_subs,
        "dailyByCategory": {k: all_daily[k] for k in sorted(all_daily.keys())},
        "byItem": all_item_list,
    }
    out_all = os.path.join(REPORTS_DIR, f"ALL_{month_str}.json")
    atomic_write_json(out_all, all_rep, indent=2)
    return out_all, all_rep


def rebuild_all_locked(month_str):
    with OSFileLock("rebuild_all.lock", blocking=True):
        return rebuild_all_from_saved_branches(month_str)


def main():
    parser = argparse.ArgumentParser(description="Sync ESB Core data for BS Report")
    parser.add_argument("--branches-only", action="store_true", help="Only fetch and save branches.json")
    parser.add_argument("--branch", default="SAIA", help="Branch code (e.g. SAIA or ALL)")
    parser.add_argument("--month", default=datetime.date.today().strftime("%Y-%m"), help="Month YYYY-MM")
    parser.add_argument("--prev-month", action="store_true", help="Automatically target previous calendar month")
    parser.add_argument("--start", help="Optional override start date YYYY-MM-DD")
    parser.add_argument("--end", help="Optional override end date YYYY-MM-DD")
    parser.add_argument("--force", action="store_true", help="Force re-fetch cached days")
    parser.add_argument("--full", action="store_true", help="Also fetch full Sales menu COGS (slower)")
    parser.add_argument("--cred-file", help="One-time JSON file containing user ESB credentials (auto-deleted)")
    parser.add_argument("--job-file", help="Optional JSON file for async UI progress reporting")
    args = parser.parse_args()
    fast_mode = not args.full

    # Immediately read and wipe one-time credential file if provided
    custom_user = None
    custom_pass = None
    if args.cred_file:
        try:
            with open(args.cred_file, "r", encoding="utf-8") as cf:
                cobj = json.load(cf)
                custom_user = (cobj.get("username") or "").strip()
                custom_pass = cobj.get("password") or ""
        finally:
            try:
                if os.path.exists(args.cred_file):
                    os.remove(args.cred_file)
            except OSError:
                pass

    target_month = args.month
    if args.prev_month:
        first_this_month = datetime.date.today().replace(day=1)
        last_prev_month = first_this_month - datetime.timedelta(days=1)
        target_month = last_prev_month.strftime("%Y-%m")

    bcode_req = args.branch.upper().strip()
    branch_lock = None
    slot_lock = None
    branch_meta_file = os.path.join(LOCKS_DIR, f"branch_{bcode_req}.meta.json")

    try:
        cfg = load_config()
        eff_user = custom_user if custom_user else cfg["username"]
        eff_pass = custom_pass if custom_user else cfg["password"]

        # 1. Acquire exclusive Branch Lock first (if pulling a specific branch)
        if not args.branches_only and bcode_req != "ALL":
            branch_lock = OSFileLock(f"branch_{bcode_req}.lock", blocking=False)
            if not branch_lock.acquire():
                who = "pengguna lain"
                when = ""
                if os.path.exists(branch_meta_file):
                    try:
                        m_info = json.load(open(branch_meta_file, encoding="utf-8"))
                        who = m_info.get("user") or who
                        when = f" (dimulai {m_info.get('startedAt', '')[-8:-3]})"
                    except Exception:
                        pass
                msg = f"Cabang {bcode_req} sedang dalam proses penarikan oleh {who}{when}. Mohon tunggu hingga selesai."
                write_job(args.job_file, "error", msg)
                print(msg, file=sys.stderr)
                sys.exit(2)
            atomic_write_json(branch_meta_file, {
                "branch": bcode_req,
                "user": eff_user,
                "startedAt": datetime.datetime.now().isoformat(timespec="seconds"),
            })

        # 2. Verify ESB Login & User Branch Access right away (before waiting in slot queue)
        write_job(args.job_file, "running", f"Memverifikasi login ESB Core untuk akun '{eff_user}'...")
        client = ESBClient(cfg["base_url"], eff_user, eff_pass)
        try:
            client.login()
        except Exception as e_login:
            err_txt = str(e_login)
            if "400" in err_txt or "401" in err_txt or "403" in err_txt:
                msg = f"Login ESB gagal: Username '{eff_user}' atau Password ESB salah."
            else:
                msg = f"Gagal terhubung ke server login ESB: {err_txt[:160]}"
            write_job(args.job_file, "error", msg)
            print(msg, file=sys.stderr)
            sys.exit(1)

        user_branches = client.get_branches()
        os.makedirs(DATA_DIR, exist_ok=True)
        branches_master_path = os.path.join(DATA_DIR, "branches.json")
        if args.branches_only or (not custom_user) or (not os.path.exists(branches_master_path)):
            atomic_write_json(branches_master_path, user_branches, indent=2)

        if args.branches_only:
            print(f"Saved {len(user_branches)} branches.")
            return

        year, mon = map(int, target_month.split("-"))
        last_day = calendar.monthrange(year, mon)[1]
        start_date = args.start or f"{year:04d}-{mon:02d}-01"
        default_end = datetime.date(year, mon, last_day)
        today = datetime.date.today()
        if default_end > today:
            default_end = today
        end_date = args.end or default_end.isoformat()

        if bcode_req == "ALL":
            out_file, rep = build_consolidated_report(user_branches, target_month, start_date, end_date, force=args.force, fast=fast_mode)
            s = rep["summary"]
            write_job(args.job_file, "done", f"Sinkronisasi ALL selesai ({len(rep['byBranch'])} cabang)")
            print(f"[{datetime.datetime.now().isoformat(timespec='seconds')}] Synced ALL ({len(rep['byBranch'])} branches) {start_date}..{end_date}")
            print(f"  Qty Masuk: {s['qtyIn']:,.0f} | Qty Terjual: {s['qtySold']:,.0f} | Qty BS: {s['qtyBS']:,.0f} ({s['bsRatioInPct']}% vs Masuk)")
            print(f"  Saved: {out_file}")
            return

        branch_obj = next((b for b in user_branches if b["branchCode"].upper() == bcode_req), None)
        if not branch_obj:
            msg = f"Akun ESB '{eff_user}' tidak memiliki hak akses ke cabang {bcode_req} (atau kode cabang tidak ditemukan)."
            write_job(args.job_file, "error", msg)
            print(msg, file=sys.stderr)
            sys.exit(1)

        # 3. Acquire 1 of MAX_CONCURRENT_SYNCS slots so 5+ simultaneous users queue smoothly without HTTP 429
        slot_lock = acquire_sync_slot(args.job_file, bcode_req)

        out_file, rep = build_monthly_report(
            branch_obj, target_month, start_date, end_date,
            force=args.force, fast=fast_mode,
            client=client, synced_by=eff_user, job_file=args.job_file
        )
        write_job(args.job_file, "running", f"Memperbarui rekap konsolidasi ALL ({target_month})...")
        rebuild_all_locked(target_month)

        s = rep["summary"]
        done_msg = f"Sinkronisasi {branch_obj['branchCode']} ({start_date} s/d {end_date}) berhasil!"
        write_job(args.job_file, "done", done_msg, {
            "branch": branch_obj["branchCode"],
            "branchName": branch_obj["branchName"],
            "outletLocation": rep["meta"].get("outletLocation", "Outlet"),
            "month": target_month,
            "startDate": start_date,
            "endDate": end_date,
            "syncedBy": eff_user,
            "summary": {
                "qtyIn": s.get("qtyIn", 0),
                "qtySold": s.get("qtySold", 0),
                "qtyBS": s.get("qtyBS", 0),
                "bsRatioInPct": s.get("bsRatioInPct", 0),
                "itemCount": len(rep.get("byItem") or []),
            },
        })
        print(f"Synced {branch_obj['branchCode']} ({branch_obj['branchName']}) [{rep['meta']['outletLocation']}] {start_date}..{end_date} by {eff_user}")
        print(f"  Items active: {len(rep['byItem'])}, Categories: {len(rep['byCategory'])}")
        print(f"  Qty Masuk: {s['qtyIn']:,.0f} | Qty Terjual: {s['qtySold']:,.0f} | Qty BS: {s['qtyBS']:,.0f} ({s['bsRatioInPct']}% vs Masuk)")
        print(f"  Saved: {out_file}")
    except SystemExit:
        raise
    except Exception as e:
        write_job(args.job_file, "error", f"Gagal sinkronisasi ESB: {e}")
        raise
    finally:
        if slot_lock:
            slot_lock.release()
        if branch_lock:
            try:
                if os.path.exists(branch_meta_file):
                    os.remove(branch_meta_file)
            except OSError:
                pass
            branch_lock.release()


if __name__ == "__main__":
    main()
