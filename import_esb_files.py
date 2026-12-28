#!/usr/bin/env python3
"""
Streaming ESB Export Importer (.zip / .xlsx / .csv) with Auto-Split All Branch.
Handles large 50MB+ ESB ZIP exports (Sales Recapitulation Detail + Stock Movement)
using xml.etree.ElementTree.iterparse so memory stays low and processing is fast.
"""

import argparse
import csv
import datetime
import io
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
import zipfile

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
REPORTS_DIR = os.path.join(DATA_DIR, "reports")

NS_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
TAG_ROW = f"{{{NS_MAIN}}}row"
TAG_C = f"{{{NS_MAIN}}}c"
TAG_V = f"{{{NS_MAIN}}}v"
TAG_IS = f"{{{NS_MAIN}}}is"
TAG_T = f"{{{NS_MAIN}}}t"

NON_FINISHED_CATS = {
    "Raw Material", "Semi Finished Goods", "Verpacking",
    "Machine & Equipment", "Building", "Computer Hardware",
    "Computer Software", "Furniture & Fixture", "Operating Supplies",
    "Inventory Fuel", "Vehicle", "Pre Opening", "Renovation Project",
    "Electrical Installation", "Design Graphic", "Sales Marketing"
}

EXCLUDED_CATS_LOWER = {"food", "beverages", "beverage", "consignment", "consigment", "voucher"}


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


def ref_to_col_idx(ref):
    idx = 0
    for ch in ref:
        o = ord(ch)
        if 65 <= o <= 90:
            idx = idx * 26 + (o - 64)
        elif 97 <= o <= 122:
            idx = idx * 26 + (o - 96)
        else:
            break
    return idx - 1


def load_branches():
    path = os.path.join(DATA_DIR, "branches.json")
    if not os.path.exists(path):
        return {}, {}
    with open(path, "r", encoding="utf-8") as f:
        branches = json.load(f)
    by_name = {}
    by_code = {}
    for b in branches:
        by_code[b["branchCode"].upper()] = b
        by_name[b["branchName"].strip().lower()] = b
    return by_name, by_code


def load_master_products():
    path = os.path.join(DATA_DIR, "master_product.json")
    if not os.path.exists(path):
        return {}, {}
    with open(path, "r", encoding="utf-8") as f:
        items = json.load(f)
    by_code = {}
    by_name = {}
    for it in items:
        c = str(it.get("productCode") or "").strip()
        n = str(it.get("productName") or "").strip()
        if c:
            by_code[c] = it
        if n:
            by_name[n.lower()] = it
    return by_code, by_name


def iter_xlsx_rows(xlsx_stream_or_path):
    """Stream (sheet_name, row_list) tuples from an .xlsx file with low memory."""
    with zipfile.ZipFile(xlsx_stream_or_path, "r") as z:
        sst = []
        if "xl/sharedStrings.xml" in z.namelist():
            with z.open("xl/sharedStrings.xml") as f:
                for event, elem in ET.iterparse(f, events=("end",)):
                    if elem.tag == f"{{{NS_MAIN}}}si":
                        texts = [t.text or "" for t in elem.iter(TAG_T)]
                        sst.append("".join(texts))
                        elem.clear()

        wb = ET.fromstring(z.read("xl/workbook.xml"))
        rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
        rel_map = {r.attrib["Id"]: r.attrib["Target"] for r in rels}

        for sheet in wb.findall(f".//{{{NS_MAIN}}}sheet"):
            sname = sheet.attrib["name"]
            rid = sheet.attrib["{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"]
            target = rel_map[rid].lstrip("/")
            if not target.startswith("xl/"):
                target = "xl/" + target

            with z.open(target) as sf:
                sst_len = len(sst)
                for _, elem in ET.iterparse(sf, events=("end",)):
                    if elem.tag == TAG_ROW:
                        row_dict = {}
                        max_c = -1
                        for c in elem:
                            ref = c.attrib.get("r")
                            cidx = ref_to_col_idx(ref) if ref else (max_c + 1)
                            if cidx > max_c:
                                max_c = cidx
                            t = c.attrib.get("t")
                            val = ""
                            if t == "inlineStr":
                                is_el = c.find(TAG_IS)
                                if is_el is not None:
                                    val = "".join(x.text or "" for x in is_el.iter(TAG_T))
                            else:
                                v_el = c.find(TAG_V)
                                if v_el is not None and v_el.text is not None:
                                    val = v_el.text
                                    if t == "s":
                                        si = int(val)
                                        if si < sst_len:
                                            val = sst[si]
                            if val != "":
                                row_dict[cidx] = val
                        if row_dict:
                            arr = [row_dict.get(i, "") for i in range(max_c + 1)]
                            yield sname, arr
                        elem.clear()


def to_num(v):
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v or "").strip().replace(",", "")
    if not s:
        return 0.0
    try:
        return float(s)
    except ValueError:
        return 0.0


def normalize_date(v, fallback_month):
    """Convert Excel serial date (e.g. 46327) or string date to YYYY-MM-DD."""
    s = str(v or "").strip()
    if not s:
        return f"{fallback_month}-01"
    # Check numeric Excel serial date
    try:
        num = float(s)
        if 30000 <= num <= 70000:
            d = datetime.date(1899, 12, 30) + datetime.timedelta(days=int(num))
            return d.isoformat()
    except ValueError:
        pass
    s10 = s[:10]
    if len(s10) == 10 and s10[4] == "-" and s10[7] == "-":
        return s10
    m = re.match(r"^(\d{1,2})[-/](\d{1,2})[-/](\d{4})", s)
    if m:
        dd, mm, yyyy = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if mm > 12 and dd <= 12:
            dd, mm = mm, dd
        return f"{yyyy:04d}-{mm:02d}-{dd:02d}"
    return f"{fallback_month}-01"


def match_branch(branch_str, branches_by_name, branches_by_code):
    s = str(branch_str or "").strip()
    if not s:
        return None
    low = s.lower()
    if low in branches_by_name:
        return branches_by_name[low]
    if s.upper() in branches_by_code:
        return branches_by_code[s.upper()]
    # Fuzzy contains match
    for bname, bobj in branches_by_name.items():
        if bname in low or low in bname:
            return bobj
    return None


def write_job(job_file, status, message, extra=None):
    if not job_file:
        return
    payload = {
        "status": status,
        "message": message,
        "updatedAt": datetime.datetime.now().isoformat(timespec="seconds")
    }
    if extra:
        payload.update(extra)
    tmp = job_file + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False)
    os.replace(tmp, job_file)


def process_files(file_paths, default_branch, month_str, job_file=None):
    branches_by_name, branches_by_code = load_branches()
    master_by_code, master_by_name = load_master_products()

    # branch_code -> product_code -> item_dict
    data_by_branch = {}
    audit_by_branch = {}
    # branch_code -> date_str -> category -> {'in':0, 'sold':0, 'bs':0}
    daily_by_branch = {}

    def add_daily(bcode, dstr, cat, qin=0.0, qsold=0.0, qbs=0.0):
        if str(cat or "").strip().lower() in EXCLUDED_CATS_LOWER:
            return
        if cat in NON_FINISHED_CATS and qbs <= 0:
            return
        b_daily = daily_by_branch.setdefault(bcode, {})
        d_cat = b_daily.setdefault(dstr, {}).setdefault(cat, {"in": 0.0, "sold": 0.0, "bs": 0.0})
        d_cat["in"] += qin
        d_cat["sold"] += qsold
        d_cat["bs"] += qbs

    def get_item(bcode, code, name, cat="", sub="", uom="Pcs"):
        if bcode not in data_by_branch:
            data_by_branch[bcode] = {}
        bmap = data_by_branch[bcode]
        m = master_by_code.get(code) or master_by_name.get(name.lower())
        cc = (m.get("productCode") if m else code) or name
        cn = (m.get("productName") if m else name) or code
        ct = (m.get("categoryName") if m else cat) or cat or "Lainnya"
        sb = (m.get("subCategoryName") if m else sub) or sub or "-"
        if cc not in bmap:
            bmap[cc] = {
                "productCode": cc, "productName": cn, "category": ct, "subCategory": sb,
                "uom": uom or "Pcs", "qtyIn": 0.0, "amountIn": 0.0,
                "qtySold": 0.0, "salesAmount": 0.0, "salesCogs": 0.0,
                "qtyBS": 0.0, "bsAmount": 0.0, "bsCogs": 0.0, "qtyBalance": 0.0, "bsMethods": set()
            }
        if uom and bmap[cc]["uom"] == "Pcs":
            bmap[cc]["uom"] = uom
        return bmap[cc]

    def handle_sheet_stream(row_iter):
        headers = None
        col_map = {}
        mode = None  # 'recap' | 'daily_bs' | 'stock_movement'
        sm_in_cols = []  # list of (col_idx, branch_code)
        meta_branch_code = default_branch
        prev_sname = None

        for sname, arr in row_iter:
            if prev_sname is not None and sname != prev_sname:
                headers = None
                col_map = {}
                mode = None
                sm_in_cols = []
                meta_branch_code = default_branch
            prev_sname = sname
            low_cells = [str(x).strip().lower() for x in arr]
            joined = "|".join(low_cells)

            # Capture metadata Branch if present before header
            if headers is None:
                if len(arr) >= 2 and low_cells[0] == "branch":
                    mb = match_branch(arr[1], branches_by_name, branches_by_code)
                    if mb:
                        meta_branch_code = mb["branchCode"]

                # Detect header row
                has_menu = any(c in ("menu", "menu name", "product name") for c in low_cells)
                has_qty_or_in = any(c in ("qty", "qty in", "uom name") or c.endswith(" in") for c in low_cells)
                if has_menu and has_qty_or_in:
                    headers = [str(x).strip() for x in arr]
                    col_map = {h.lower(): idx for idx, h in enumerate(headers) if h}
                    if "payment method" in col_map and ("menu" in col_map or "menu name" in col_map):
                        mode = "recap"
                    elif "qty in" in col_map and "transaction type" in col_map and "product name" in col_map:
                        mode = "stock_movement_detail"
                    elif "product name" in col_map and any(h.lower().endswith(" in") for h in headers):
                        mode = "stock_movement"
                        for idx, h in enumerate(headers):
                            hl = h.lower()
                            if hl.endswith(" in") and not hl.startswith("total"):
                                bpart = h[:-3].strip()
                                mb = match_branch(bpart, branches_by_name, branches_by_code)
                                sm_in_cols.append((idx, mb["branchCode"] if mb else meta_branch_code))
                    else:
                        mode = "daily_bs"
                continue

            # Data row
            if not any(arr):
                continue

            def get_col(*names):
                for n in names:
                    if n in col_map and col_map[n] < len(arr):
                        return arr[col_map[n]]
                return ""

            if mode == "recap":
                name = str(get_col("menu", "menu name", "product name")).strip()
                code = str(get_col("menu code", "product code")).strip()
                if not name and not code:
                    continue
                if name.lower().startswith("total"):
                    continue
                bstr = get_col("branch")
                mb = match_branch(bstr, branches_by_name, branches_by_code)
                bcode = mb["branchCode"] if mb else meta_branch_code
                pm = str(get_col("payment method")).strip()
                st = str(get_col("sales type")).strip().lower()
                cat = str(get_col("menu category", "category")).strip()
                sub = str(get_col("menu category detail", "category detail")).strip()
                qty = to_num(get_col("qty", "quantity"))
                amt = to_num(get_col("nett sales", "subtotal", "total"))
                if qty <= 0 and amt <= 0:
                    continue

                pm_low = pm.lower()
                dstr = normalize_date(get_col("sales date"), month_str)
                is_bs = ("bs " in pm_low) or pm_low == "bs" or pm_low.startswith("bs-") or ("bad stock" in pm_low)
                if is_bs:
                    it = get_item(bcode, code, name, cat, sub)
                    it["qtyBS"] += qty
                    it["bsAmount"] += amt
                    if pm:
                        it["bsMethods"].add(pm)
                    add_daily(bcode, dstr, it["category"], qbs=qty)
                    audit_by_branch.setdefault(bcode, {})
                    audit_by_branch[bcode].setdefault(pm, {"paymentMethodName": pm, "count": 0, "amount": 0.0})
                    audit_by_branch[bcode][pm]["count"] += 1
                    audit_by_branch[bcode][pm]["amount"] += amt
                elif st == "sales":
                    it = get_item(bcode, code, name, cat, sub)
                    it["qtySold"] += qty
                    it["salesAmount"] += amt
                    add_daily(bcode, dstr, it["category"], qsold=qty)

            elif mode == "daily_bs":
                name = str(get_col("menu name", "menu", "product name")).strip()
                code = str(get_col("menu code", "product code")).strip()
                if not name and not code:
                    continue
                if name.lower().startswith("total"):
                    continue
                bstr = get_col("branch")
                mb = match_branch(bstr, branches_by_name, branches_by_code)
                bcode = mb["branchCode"] if mb else meta_branch_code
                cat = str(get_col("category", "menu category")).strip()
                sub = str(get_col("category detail", "menu category detail")).strip()
                qty = to_num(get_col("qty", "quantity"))
                amt = to_num(get_col("subtotal", "nett sales", "total"))
                if qty <= 0 and amt <= 0:
                    continue
                dstr = normalize_date(get_col("sales date"), month_str)
                it = get_item(bcode, code, name, cat, sub)
                it["qtyBS"] += qty
                it["bsAmount"] += amt
                it["bsMethods"].add("BS")
                add_daily(bcode, dstr, it["category"], qbs=qty)

            elif mode == "stock_movement_detail":
                loc = str(get_col("location")).strip()
                if loc and "outlet" not in loc.lower():
                    continue
                name = str(get_col("product name")).strip()
                code = str(get_col("product code")).strip()
                if not name and not code:
                    continue
                raw_uom = str(get_col("uom", "uom name")).strip() or "Pcs"
                mult, uom = parse_batch_pcs_multiplier(raw_uom)
                bstr = get_col("branch")
                mb = match_branch(bstr, branches_by_name, branches_by_code)
                bcode = mb["branchCode"] if mb else meta_branch_code

                tx_type = str(get_col("transaction type")).strip()
                qbal = clean_qty(to_num(get_col("qty balance")) * mult, uom)
                qin = clean_qty(to_num(get_col("qty in")) * mult, uom)
                qout = clean_qty(to_num(get_col("qty out")) * mult, uom)

                it = get_item(bcode, code, name, "", "", uom)
                it["uom"] = uom
                it["qtyBalance"] = qbal

                # Pisahkan Opening Balance (Beginning) agar Qty Masuk murni produksi/masuk bulan berjalan
                if tx_type.lower() == "beginning":
                    it["qtyOpening"] = clean_qty(it.get("qtyOpening", 0.0) + qin, uom)
                    continue

                is_stf_out = (tx_type.lower() == "simple transfer" and qout > 0)
                dstr = normalize_date(get_col("document date"), month_str)

                if qin > 0:
                    it["qtyIn"] = clean_qty(it["qtyIn"] + qin, uom)
                    it["amountIn"] += to_num(get_col("amount in"))
                    add_daily(bcode, dstr, it["category"], qin=qin)
                if is_stf_out:
                    it["qtyIn"] = clean_qty(it["qtyIn"] - qout, uom)
                    it["amountIn"] -= to_num(get_col("amount out"))
                    add_daily(bcode, dstr, it["category"], qin=-qout)

            elif mode == "stock_movement":
                name = str(get_col("product name")).strip()
                code = str(get_col("product code")).strip()
                raw_uom = str(get_col("uom name", "uom")).strip() or "Pcs"
                mult, uom = parse_batch_pcs_multiplier(raw_uom)
                if not name and not code:
                    continue
                if name.lower().startswith("total"):
                    continue
                for idx, bcode in sm_in_cols:
                    if idx < len(arr):
                        qin = clean_qty(to_num(arr[idx]) * mult, uom)
                        if qin > 0:
                            it = get_item(bcode, code, name, "", "", uom)
                            it["uom"] = uom
                            it["qtyIn"] = clean_qty(it["qtyIn"] + qin, uom)

        # Reset per sheet if multiple sheets exist
    for f_idx, fp in enumerate(file_paths, 1):
        fname = os.path.basename(fp)
        low = fp.lower()
        if low.endswith(".zip"):
            with zipfile.ZipFile(fp, "r") as outer_z:
                xlsx_members = [m for m in outer_z.namelist() if m.lower().endswith(".xlsx")]
                for m_idx, member in enumerate(xlsx_members, 1):
                    write_job(job_file, "running", f"Memproses file {f_idx}/{len(file_paths)}: {member} ({m_idx}/{len(xlsx_members)})...")
                    with outer_z.open(member) as mf:
                        buf = io.BytesIO(mf.read())
                        handle_sheet_stream(iter_xlsx_rows(buf))
        elif low.endswith(".xlsx"):
            write_job(job_file, "running", f"Memproses file {f_idx}/{len(file_paths)}: {fname}...")
            handle_sheet_stream(iter_xlsx_rows(fp))

    write_job(job_file, "running", "Menyusun rekap laporan per cabang & konsolidasi ALL...")

    # Build reports per branch + consolidated ALL
    os.makedirs(REPORTS_DIR, exist_ok=True)
    saved_files = []
    all_by_branch = []
    all_items = {}
    all_audit = {}
    all_daily = {}
    all_totals = {"qtyIn": 0.0, "amountIn": 0.0, "qtySold": 0.0, "salesAmount": 0.0, "salesCogs": 0.0, "qtyBS": 0.0, "bsAmount": 0.0, "bsCogs": 0.0, "qtyBalance": 0.0}

    for bcode, bmap in sorted(data_by_branch.items()):
        bobj = branches_by_code.get(bcode, {"branchID": 0, "branchCode": bcode, "branchName": bcode})
        by_item = []
        cat_map = {}
        sub_map = {}
        totals = {"qtyIn": 0.0, "amountIn": 0.0, "qtySold": 0.0, "salesAmount": 0.0, "salesCogs": 0.0, "qtyBS": 0.0, "bsAmount": 0.0, "bsCogs": 0.0, "qtyBalance": 0.0}

        bs_item_cnt = 0
        over2_cnt = 0
        for it in bmap.values():
            if str(it["category"] or "").strip().lower() in EXCLUDED_CATS_LOWER:
                continue
            if it["category"] in NON_FINISHED_CATS and it["qtyBS"] == 0:
                continue
            _, norm_u = parse_batch_pcs_multiplier(it.get("uom", "Pcs"))
            it["uom"] = norm_u
            it["qtyIn"] = clean_qty(it["qtyIn"], norm_u)
            it["qtySold"] = clean_qty(it["qtySold"], norm_u)
            it["qtyBS"] = clean_qty(it["qtyBS"], norm_u)
            it["qtyBalance"] = clean_qty(it["qtyBalance"], norm_u)
            if it["qtyIn"] == 0 and it["qtySold"] == 0 and it["qtyBS"] == 0:
                continue
            it_out = dict(it)
            it_out["bsMethods"] = sorted(it["bsMethods"])
            it_out["bsRatioInPct"] = round((it["qtyBS"] / it["qtyIn"] * 100.0), 2) if it["qtyIn"] > 0 else None
            denom = it["qtySold"] + it["qtyBS"]
            it_out["bsRatioOutPct"] = round((it["qtyBS"] / denom * 100.0), 2) if denom > 0 else None
            if it_out["qtyBS"] > 0:
                bs_item_cnt += 1
                if (it_out["bsRatioInPct"] or 0) > 2.0:
                    over2_cnt += 1
            by_item.append(it_out)

            cat = it_out["category"]
            cat_map.setdefault(cat, {"category": cat, "itemCount": 0, "bsItemCount": 0, "qtyIn": 0.0, "amountIn": 0.0, "qtySold": 0.0, "salesAmount": 0.0, "salesCogs": 0.0, "qtyBS": 0.0, "bsAmount": 0.0, "bsCogs": 0.0, "qtyBalance": 0.0})
            cm = cat_map[cat]
            cm["itemCount"] += 1
            if it_out["qtyBS"] > 0:
                cm["bsItemCount"] += 1
            for k in totals:
                cm[k] += it_out[k]
                totals[k] += it_out[k]

            sub = it_out["subCategory"]
            sub_map.setdefault(sub, {"subCategory": sub, "category": cat, "itemCount": 0, "qtyIn": 0.0, "qtySold": 0.0, "qtyBS": 0.0, "bsAmount": 0.0, "bsCogs": 0.0, "qtyBalance": 0.0})
            sub_map[sub]["itemCount"] += 1
            for k in ["qtyIn", "qtySold", "qtyBS", "bsAmount", "bsCogs", "qtyBalance"]:
                sub_map[sub][k] += it_out[k]

            # Accumulate into ALL
            pcode = it_out["productCode"]
            if pcode not in all_items:
                all_items[pcode] = {
                    "productCode": pcode, "productName": it_out["productName"], "category": cat,
                    "subCategory": sub, "uom": it_out["uom"],
                    "qtyIn": 0.0, "amountIn": 0.0, "qtySold": 0.0, "salesAmount": 0.0, "salesCogs": 0.0,
                    "qtyBS": 0.0, "bsAmount": 0.0, "bsCogs": 0.0, "qtyBalance": 0.0, "bsMethods": set()
                }
            for k in totals:
                all_items[pcode][k] += it_out[k]
            for m in it_out["bsMethods"]:
                all_items[pcode]["bsMethods"].add(m)

        by_category = []
        for cm in cat_map.values():
            cm["bsRatioInPct"] = round((cm["qtyBS"] / cm["qtyIn"] * 100.0), 2) if cm["qtyIn"] > 0 else None
            denom = cm["qtySold"] + cm["qtyBS"]
            cm["bsRatioOutPct"] = round((cm["qtyBS"] / denom * 100.0), 2) if denom > 0 else None
            by_category.append(cm)

        by_sub = []
        for sm in sub_map.values():
            sm["bsRatioInPct"] = round((sm["qtyBS"] / sm["qtyIn"] * 100.0), 2) if sm["qtyIn"] > 0 else None
            by_sub.append(sm)

        by_category.sort(key=lambda x: (-x["qtyBS"], -x["bsAmount"]))
        by_sub.sort(key=lambda x: (-x["qtyBS"], -x["qtyIn"]))
        by_item.sort(key=lambda x: (-x["qtyBS"], -x["bsAmount"]))

        for k in ["qtyIn", "qtySold", "qtyBS", "qtyBalance"]:
            totals[k] = round(totals[k], 2)
        totals["itemCount"] = len(by_item)
        totals["bsItemCount"] = bs_item_cnt
        totals["over2Count"] = over2_cnt
        totals["bsRatioInPct"] = round((totals["qtyBS"] / totals["qtyIn"] * 100.0), 2) if totals["qtyIn"] > 0 else 0.0
        denom_t = totals["qtySold"] + totals["qtyBS"]
        totals["bsRatioOutPct"] = round((totals["qtyBS"] / denom_t * 100.0), 2) if denom_t > 0 else 0.0

        aud = sorted((audit_by_branch.get(bcode) or {}).values(), key=lambda x: x["paymentMethodName"])
        for a in aud:
            mn = a["paymentMethodName"]
            all_audit.setdefault(mn, {"paymentMethodName": mn, "count": 0, "amount": 0.0})
            all_audit[mn]["count"] += a["count"]
            all_audit[mn]["amount"] += a["amount"]

        b_daily_sorted = {}
        for d_k in sorted((daily_by_branch.get(bcode) or {}).keys()):
            b_daily_sorted[d_k] = daily_by_branch[bcode][d_k]
            for c_k, vals in b_daily_sorted[d_k].items():
                dst_d = all_daily.setdefault(d_k, {}).setdefault(c_k, {"in": 0.0, "sold": 0.0, "bs": 0.0})
                dst_d["in"] += vals["in"]
                dst_d["sold"] += vals["sold"]
                dst_d["bs"] += vals["bs"]

        rep = {
            "meta": {
                "branchID": bobj["branchID"],
                "branchCode": bcode,
                "branchName": bobj["branchName"],
                "outletLocation": "Import Report ESB",
                "month": month_str,
                "startDate": f"{month_str}-01",
                "endDate": f"{month_str}-30",
                "daysCount": 30,
                "generatedAt": datetime.datetime.now().isoformat(timespec="seconds"),
                "stockMovementTxSummary": {},
                "bsPaymentAudit": aud
            },
            "summary": totals,
            "byCategory": by_category,
            "bySubCategory": by_sub,
            "dailyByCategory": b_daily_sorted,
            "byItem": by_item
        }
        out_f = os.path.join(REPORTS_DIR, f"{bcode}_{month_str}.json")
        with open(out_f, "w", encoding="utf-8") as f:
            json.dump(rep, f, ensure_ascii=False, indent=2)
        saved_files.append(out_f)

        all_by_branch.append({
            "branchID": bobj["branchID"],
            "branchCode": bcode,
            "branchName": bobj["branchName"],
            "outletLocation": "Import Report ESB",
            "startDate": f"{month_str}-01",
            "endDate": f"{month_str}-30",
            "daysCount": 30,
            "itemCount": len(by_item),
            "bsItemCount": bs_item_cnt,
            "over2Count": over2_cnt,
            "qtyIn": totals["qtyIn"],
            "amountIn": totals["amountIn"],
            "qtySold": totals["qtySold"],
            "salesAmount": totals["salesAmount"],
            "qtyBS": totals["qtyBS"],
            "bsAmount": totals["bsAmount"],
            "bsCogs": totals["bsCogs"],
            "qtyBalance": totals["qtyBalance"],
            "bsRatioInPct": totals["bsRatioInPct"],
            "bsRatioOutPct": totals["bsRatioOutPct"]
        })
        for k in all_totals:
            all_totals[k] += totals[k]

    # Save ALL_{month_str}.json if >= 1 branch
    if len(all_by_branch) > 1:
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
            all_cat_map.setdefault(c, {"category": c, "itemCount": 0, "bsItemCount": 0, "qtyIn": 0.0, "amountIn": 0.0, "qtySold": 0.0, "salesAmount": 0.0, "salesCogs": 0.0, "qtyBS": 0.0, "bsAmount": 0.0, "bsCogs": 0.0, "qtyBalance": 0.0})
            all_cat_map[c]["itemCount"] += 1
            if it["qtyBS"] > 0:
                all_cat_map[c]["bsItemCount"] += 1
            for k in all_totals:
                all_cat_map[c][k] += it[k]
            s = it["subCategory"]
            all_sub_map.setdefault(s, {"subCategory": s, "category": c, "itemCount": 0, "qtyIn": 0.0, "qtySold": 0.0, "qtyBS": 0.0, "bsAmount": 0.0, "bsCogs": 0.0, "qtyBalance": 0.0})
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

        exp_cnt = sum(1 for code in branches_by_code if code not in ("HOF", "SMTR", "SAIL")) or len(all_by_branch)

        all_rep = {
            "meta": {
                "branchID": 0, "branchCode": "ALL",
                "branchName": f"Semua Cabang ({len(all_by_branch)} Cabang)",
                "syncedBranchCount": len(all_by_branch),
                "expectedBranchCount": max(exp_cnt, len(all_by_branch)),
                "outletLocation": "Import Report ESB",
                "month": month_str, "startDate": f"{month_str}-01", "endDate": f"{month_str}-30",
                "daysCount": 30, "generatedAt": datetime.datetime.now().isoformat(timespec="seconds"),
                "stockMovementTxSummary": {},
                "bsPaymentAudit": sorted(all_audit.values(), key=lambda x: x["paymentMethodName"])
            },
            "summary": all_totals, "byBranch": all_by_branch,
            "byCategory": all_cats, "bySubCategory": all_subs,
            "dailyByCategory": {k: all_daily[k] for k in sorted(all_daily.keys())},
            "byItem": all_item_list
        }
        out_all = os.path.join(REPORTS_DIR, f"ALL_{month_str}.json")
        with open(out_all, "w", encoding="utf-8") as f:
            json.dump(all_rep, f, ensure_ascii=False, indent=2)
        saved_files.append(out_all)
    else:
        try:
            from sync_esb import rebuild_all_locked
            res_all = rebuild_all_locked(month_str)
            if res_all:
                saved_files.append(res_all[0])
        except Exception:
            pass

    return saved_files, list(data_by_branch.keys()), all_totals


def main():
    parser = argparse.ArgumentParser(description="Import ESB ZIP/XLSX reports with Auto-Split")
    parser.add_argument("--month", required=True, help="Target month YYYY-MM")
    parser.add_argument("--branch", default="SAIA", help="Default branch if not in sheet")
    parser.add_argument("--job-file", help="Optional JSON job status file for async UI polling")
    parser.add_argument("--cleanup", action="store_true", help="Delete input files after processing")
    parser.add_argument("files", nargs="+", help="Paths to .zip or .xlsx files")
    args = parser.parse_args()

    try:
        write_job(args.job_file, "running", "Memulai ekstraksi & pembacaan dokumen ESB...")
        saved, branches, all_tot = process_files(args.files, args.branch, args.month, job_file=args.job_file)
        msg = f"Upload & Pemrosesan {len(branches)} cabang periode {args.month} berhasil!"
        write_job(args.job_file, "done", msg, {
            "branches": sorted(branches),
            "month": args.month,
            "hasAll": len(branches) > 1,
            "summary": {
                "qtyIn": all_tot.get("qtyIn", 0),
                "qtySold": all_tot.get("qtySold", 0),
                "qtyBS": all_tot.get("qtyBS", 0),
                "bsRatioInPct": round((all_tot["qtyBS"] / all_tot["qtyIn"] * 100.0), 2) if all_tot.get("qtyIn", 0) > 0 else 0,
            }
        })
        print(f"Processed {len(args.files)} file(s) -> {len(branches)} branch(es): {', '.join(sorted(branches))}")
        for s in saved:
            print("  Saved:", s)
    except Exception as e:
        write_job(args.job_file, "error", f"Gagal memproses: {e}")
        raise
    finally:
        if args.cleanup:
            for fp in args.files:
                try:
                    if os.path.exists(fp):
                        os.remove(fp)
                except OSError:
                    pass


if __name__ == "__main__":
    main()
