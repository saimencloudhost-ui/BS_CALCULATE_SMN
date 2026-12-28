#!/usr/bin/env python3
"""
Generate an executive-grade multi-sheet Excel (.xlsx) BS Report & Dashboard
from data/reports/{branch}_{month}.json, including 3-month % BS comparison,
conditional red/green >2.00% status highlights, and native Excel charts.
"""

import argparse
import datetime
import glob
import json
import os
import sys

import openpyxl
from openpyxl.chart import BarChart, Reference
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
REPORTS_DIR = os.path.join(BASE_DIR, "data", "reports")
EXPORTS_DIR = os.path.join(BASE_DIR, "data", "exports")

EXCLUDED_CATS_LOWER = {"food", "beverages", "beverage", "consignment", "consigment", "voucher"}
MONTH_NAMES_ID = [
    "Januari", "Februari", "Maret", "April", "Mei", "Juni",
    "Juli", "Agustus", "September", "Oktober", "November", "Desember"
]

# Borders
THIN_BORDER_SIDE = Side(style="thin", color="CBD5E1")
MED_DIVIDER_SIDE = Side(style="medium", color="94A3B8")
DOUBLE_BOTTOM_SIDE = Side(style="double", color="0F172A")
TOP_TOTAL_SIDE = Side(style="thin", color="0F172A")
TEAL_ACCENT_SIDE = Side(style="medium", color="0F766E")
RED_ACCENT_SIDE = Side(style="medium", color="DC2626")

BORDER_CELL = Border(left=THIN_BORDER_SIDE, right=THIN_BORDER_SIDE, top=THIN_BORDER_SIDE, bottom=THIN_BORDER_SIDE)
BORDER_TOTAL = Border(left=THIN_BORDER_SIDE, right=THIN_BORDER_SIDE, top=TOP_TOTAL_SIDE, bottom=DOUBLE_BOTTOM_SIDE)
BORDER_HIST_START = Border(left=MED_DIVIDER_SIDE, right=THIN_BORDER_SIDE, top=THIN_BORDER_SIDE, bottom=THIN_BORDER_SIDE)

# Fills
FILL_NAVY = PatternFill("solid", fgColor="0F172A")
FILL_SLATE_DARK = PatternFill("solid", fgColor="1E293B")
FILL_SLATE_MID = PatternFill("solid", fgColor="334155")
FILL_TEAL = PatternFill("solid", fgColor="0F766E")
FILL_TEAL_DARK = PatternFill("solid", fgColor="115E59")
FILL_SUBHDR = PatternFill("solid", fgColor="F1F5F9")
FILL_SUBHDR_HIST = PatternFill("solid", fgColor="E2E8F0")
FILL_SUBHDR_ACT = PatternFill("solid", fgColor="CCFBF1")
FILL_ZEBRA = PatternFill("solid", fgColor="F8FAFC")
FILL_HIST_COL = PatternFill("solid", fgColor="FAFBFD")
FILL_ACT_COL = PatternFill("solid", fgColor="F0FDFA")
FILL_TOTAL = PatternFill("solid", fgColor="E2E8F0")

FILL_KPI_NEUTRAL = PatternFill("solid", fgColor="F8FAFC")
FILL_KPI_TEAL = PatternFill("solid", fgColor="F0FDFA")
FILL_OK = PatternFill("solid", fgColor="DCFCE7")
FILL_DANGER = PatternFill("solid", fgColor="FEE2E2")
FILL_MUTED = PatternFill("solid", fgColor="F1F5F9")

# Fonts (Segoe UI)
FONT_BANNER_TITLE = Font(name="Segoe UI", size=14, bold=True, color="FFFFFF")
FONT_BANNER_SUB = Font(name="Segoe UI", size=9.5, color="CBD5E1")
FONT_SEC_TITLE = Font(name="Segoe UI", size=11, bold=True, color="0F172A")
FONT_SEC_DESC = Font(name="Segoe UI", size=9, italic=True, color="64748B")

FONT_GRP_WHITE = Font(name="Segoe UI", size=9.5, bold=True, color="FFFFFF")
FONT_TH = Font(name="Segoe UI", size=9.5, bold=True, color="0F172A")
FONT_TH_TEAL = Font(name="Segoe UI", size=9.5, bold=True, color="115E59")

FONT_TD = Font(name="Segoe UI", size=9.5, color="1E293B")
FONT_TD_MUTED = Font(name="Segoe UI", size=9.5, color="64748B")
FONT_BOLD = Font(name="Segoe UI", size=9.5, bold=True, color="0F172A")

FONT_KPI_LBL = Font(name="Segoe UI", size=8.5, bold=True, color="475569")
FONT_KPI_VAL = Font(name="Segoe UI", size=14, bold=True, color="0F172A")
FONT_KPI_VAL_TEAL = Font(name="Segoe UI", size=14, bold=True, color="0F766E")
FONT_KPI_VAL_RED = Font(name="Segoe UI", size=14, bold=True, color="DC2626")
FONT_KPI_SUB = Font(name="Segoe UI", size=8.5, color="64748B")

FONT_OK = Font(name="Segoe UI", size=9.5, bold=True, color="059669")
FONT_DANGER = Font(name="Segoe UI", size=9.5, bold=True, color="DC2626")
FONT_MUTED_BADGE = Font(name="Segoe UI", size=9, color="94A3B8")

FMT_NUM = "#,##0"
FMT_DEC = "#,##0.00"
FMT_INT = "#,##0"
FMT_PCT = "0.00%"


def set_qty(cell, val):
    v = round(float(val or 0), 2)
    if v == int(v):
        cell.value = int(v)
        cell.number_format = FMT_INT
    else:
        cell.value = v
        cell.number_format = FMT_DEC
    return cell


def fmt_month_indo(ym):
    if not ym or "-" not in ym:
        return ym or "-"
    y, m = ym.split("-")
    idx = max(1, min(12, int(m))) - 1
    return f"{MONTH_NAMES_ID[idx]} {y}"


def fmt_month_short_indo(ym):
    if not ym or "-" not in ym:
        return ym or "-"
    y, m = ym.split("-")
    idx = max(1, min(12, int(m))) - 1
    return f"{MONTH_NAMES_ID[idx][:3]} {y}"


def fmt_date_indo(iso_str):
    if not iso_str or "-" not in str(iso_str):
        return str(iso_str or "-")
    parts = str(iso_str)[:10].split("-")
    if len(parts) != 3:
        return str(iso_str)
    y, m, d = parts
    idx = max(1, min(12, int(m))) - 1
    return f"{int(d):02d} {MONTH_NAMES_ID[idx][:3]} {y}"


def get_prev_3_months(base_ym):
    y, m = map(int, base_ym.split("-"))
    res = []
    for offset in (3, 2, 1):
        total_m = (y * 12 + (m - 1)) - offset
        py = total_m // 12
        pm = (total_m % 12) + 1
        res.append(f"{py:04d}-{pm:02d}")
    return res


def load_branch_history(branch_code, base_ym):
    """Load previous 3 months category, sub-category, and summary % BS for branch_code."""
    prev3 = get_prev_3_months(base_ym)
    cat_hist = {ym: {} for ym in prev3}
    sub_hist = {ym: {} for ym in prev3}
    sub_only_hist = {ym: {} for ym in prev3}
    sum_hist = {ym: None for ym in prev3}

    for ym in prev3:
        fp = os.path.join(REPORTS_DIR, f"{branch_code}_{ym}.json")
        if not os.path.exists(fp):
            continue
        try:
            with open(fp, "r", encoding="utf-8") as f:
                r = json.load(f)
        except Exception:
            continue

        s = r.get("summary") or {}
        if s.get("bsRatioInPct") is not None:
            sum_hist[ym] = float(s["bsRatioInPct"])

        for c in (r.get("byCategory") or []):
            ck = str(c.get("category") or "").strip().lower()
            if not ck or ck in EXCLUDED_CATS_LOWER:
                continue
            if c.get("bsRatioInPct") is not None:
                cat_hist[ym][ck] = float(c["bsRatioInPct"])

        for sc in (r.get("bySubCategory") or []):
            ck = str(sc.get("category") or "").strip().lower()
            sk = str(sc.get("subCategory") or "").strip().lower()
            if not sk or ck in EXCLUDED_CATS_LOWER:
                continue
            if sc.get("bsRatioInPct") is not None:
                val = float(sc["bsRatioInPct"])
                sub_hist[ym][f"{ck}||{sk}"] = val
                sub_only_hist[ym].setdefault(sk, val)

    # Load all saved months for Monthly Trend sheet
    all_pts = []
    pattern = os.path.join(REPORTS_DIR, f"{branch_code}_*.json")
    for fp in sorted(glob.glob(pattern)):
        try:
            with open(fp, "r", encoding="utf-8") as f:
                r = json.load(f)
            m = r.get("meta") or {}
            s = r.get("summary") or {}
            if m.get("month"):
                all_pts.append({
                    "month": m["month"],
                    "startDate": m.get("startDate", ""),
                    "endDate": m.get("endDate", ""),
                    "qtyIn": float(s.get("qtyIn", 0) or 0),
                    "qtySold": float(s.get("qtySold", 0) or 0),
                    "qtyBS": float(s.get("qtyBS", 0) or 0),
                    "qtyBalance": float(s.get("qtyBalance", (s.get("qtyIn", 0) - s.get("qtySold", 0) - s.get("qtyBS", 0))) or 0),
                    "bsRatioInPct": float(s.get("bsRatioInPct", 0) or 0),
                })
        except Exception:
            continue
    all_pts.sort(key=lambda x: x["month"])
    return prev3, cat_hist, sub_hist, sub_only_hist, sum_hist, all_pts


def style_range(ws, min_col, min_row, max_col, max_row, fill=None, font=None, border=BORDER_CELL, align=None):
    for row in ws.iter_rows(min_row=min_row, max_row=max_row, min_col=min_col, max_col=max_col):
        for cell in row:
            if fill is not None:
                cell.fill = fill
            if font is not None:
                cell.font = font
            if border is not None:
                cell.border = border
            if align is not None:
                cell.alignment = align


def apply_pct_cell(cell, pct_val, is_formula=False, formula_str=None):
    """Write a percentage cell (0.00%) with automatic red (>2%) / green (<=2%) highlight."""
    if is_formula and formula_str:
        cell.value = formula_str
        cell.number_format = FMT_PCT
        cell.alignment = Alignment(horizontal="right", vertical="center")
        if pct_val is not None and pct_val > 2.0:
            cell.fill = FILL_DANGER
            cell.font = FONT_DANGER
        else:
            cell.fill = FILL_OK
            cell.font = FONT_OK
        return

    if pct_val is None:
        cell.value = "—"
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.fill = FILL_MUTED
        cell.font = FONT_MUTED_BADGE
    else:
        cell.value = pct_val / 100.0
        cell.number_format = FMT_PCT
        cell.alignment = Alignment(horizontal="right", vertical="center")
        if pct_val > 2.0:
            cell.fill = FILL_DANGER
            cell.font = FONT_DANGER
        else:
            cell.fill = FILL_OK
            cell.font = FONT_OK


def apply_status_cell(cell, pct_val, qty_bs=None):
    cell.alignment = Alignment(horizontal="center", vertical="center")
    if qty_bs is not None and qty_bs <= 0 and (pct_val is None or pct_val <= 0):
        cell.value = "AMAN (0 BS)"
        cell.fill = FILL_OK
        cell.font = FONT_OK
    elif pct_val is None:
        cell.value = "—"
        cell.fill = FILL_MUTED
        cell.font = FONT_MUTED_BADGE
    elif pct_val > 2.0:
        cell.value = "OVER (> 2%)"
        cell.fill = FILL_DANGER
        cell.font = FONT_DANGER
    else:
        cell.value = "AMAN (<= 2%)"
        cell.fill = FILL_OK
        cell.font = FONT_OK


def write_sheet_banner(ws, max_col, title_text, sub_text):
    last_l = get_column_letter(max_col)
    ws.merge_cells(f"A1:{last_l}1")
    ws.merge_cells(f"A2:{last_l}2")
    ws["A1"] = title_text
    ws["A2"] = sub_text
    style_range(ws, 1, 1, max_col, 1, fill=FILL_NAVY, font=FONT_BANNER_TITLE, border=None,
                align=Alignment(horizontal="left", vertical="center", indent=1))
    style_range(ws, 1, 2, max_col, 2, fill=FILL_SLATE_DARK, font=FONT_BANNER_SUB,
                border=Border(bottom=TEAL_ACCENT_SIDE),
                align=Alignment(horizontal="left", vertical="center", indent=1))
    ws.row_dimensions[1].height = 29
    ws.row_dimensions[2].height = 20


def setup_print_landscape(ws):
    ws.page_setup.orientation = ws.ORIENTATION_LANDSCAPE
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0


def autofit_columns(ws, min_width=10, max_width=40, skip_rows=(1, 2)):
    for col in ws.columns:
        col_idx = col[0].column
        col_letter = get_column_letter(col_idx)
        max_len = 0
        for cell in col:
            if cell.row in skip_rows:
                continue
            if isinstance(cell, openpyxl.cell.cell.MergedCell):
                continue
            val = str(cell.value or "")
            if val.startswith("="):
                val = "123,456.00%"
            if "\n" in val:
                val = max(val.split("\n"), key=len)
            if len(val) > max_len:
                max_len = len(val)
        ws.column_dimensions[col_letter].width = max(min_width, min(max_width, max_len + 4))


def build_excel_dashboard(report_json_path, output_xlsx_path=None):
    with open(report_json_path, "r", encoding="utf-8") as f:
        rep = json.load(f)

    meta = rep["meta"]
    summary = rep["summary"]
    by_cat = [c for c in rep.get("byCategory", []) if str(c.get("category") or "").strip().lower() not in EXCLUDED_CATS_LOWER]
    by_sub = [s for s in rep.get("bySubCategory", []) if str(s.get("category") or "").strip().lower() not in EXCLUDED_CATS_LOWER]
    by_item = [i for i in rep.get("byItem", []) if str(i.get("category") or "").strip().lower() not in EXCLUDED_CATS_LOWER]
    by_branch = rep.get("byBranch", [])

    branch_code = meta["branchCode"]
    branch_name = meta["branchName"]
    month = meta["month"]
    month_full = fmt_month_indo(month)
    month_short = fmt_month_short_indo(month)

    prev3, cat_hist, sub_hist, sub_only_hist, sum_hist, all_pts = load_branch_history(branch_code, month)

    if not output_xlsx_path:
        os.makedirs(EXPORTS_DIR, exist_ok=True)
        output_xlsx_path = os.path.join(EXPORTS_DIR, f"Laporan_BS_{branch_code}_{month}.xlsx")

    gen_raw = str(meta.get("generatedAt", "")).replace("T", " ")[:16]
    period_str = f"{fmt_date_indo(meta.get('startDate'))} s/d {fmt_date_indo(meta.get('endDate'))} ({month_full})"
    banner_sub = (
        f"Periode: {period_str}   |   Gudang: {meta.get('outletLocation', 'Outlet')}   |   "
        f"Standar Batas BS: Maks. 2,00%   |   Update: {gen_raw}"
    )

    wb = openpyxl.Workbook()

    # =========================================================================
    # SHEET 1: EXECUTIVE DASHBOARD (KPI + REKAP KATEGORI 3 BULAN + TOP 10 & CHARTS)
    # =========================================================================
    ws1 = wb.active
    ws1.title = "EXECUTIVE DASHBOARD"
    ws1.views.sheetView[0].showGridLines = False
    setup_print_landscape(ws1)

    write_sheet_banner(
        ws1, 11,
        f"LAPORAN EKSEKUTIF BAD STOCK (BS) — {branch_code} ({branch_name})",
        banner_sub
    )

    # 5 Executive KPI Cards across Columns A..K (Rows 4..6)
    tot_in = round(float(summary.get("qtyIn", 0) or 0))
    tot_sold = round(float(summary.get("qtySold", 0) or 0))
    tot_bs = round(float(summary.get("qtyBS", 0) or 0))
    bs_item_cnt = sum(1 for x in by_item if float(x.get("qtyBS", 0) or 0) > 0)
    over2_cnt = sum(1 for x in by_item if float(x.get("qtyBS", 0) or 0) > 0 and float(x.get("bsRatioInPct") or 0) > 2.0)
    tot_pct = float(summary.get("bsRatioInPct", 0) or 0)
    is_over2 = tot_pct > 2.0

    kpi_specs = [
        (1, 2, "PRODUKSI / MASUK (PCS)", tot_in, '#,##0" Pcs"', "Total fisik produk masuk", False, False),
        (3, 4, "QTY TERJUAL / SALES (PCS)", tot_sold, '#,##0" Pcs"', "Total fisik produk terjual", False, False),
        (5, 6, "TOTAL FISIK BS (PCS)", tot_bs, '#,##0" Pcs"', f"Tersebar di {bs_item_cnt} jenis menu", is_over2, not is_over2),
        (7, 9, "PERSENTASE BS (% MASUK)", tot_pct / 100.0, FMT_PCT, "STATUS: OVER (> 2,00%)" if is_over2 else "STATUS: AMAN (<= 2,00%)", is_over2, not is_over2),
        (10, 11, "MENU LEWAT BATAS (> 2%)", over2_cnt, '#,##0" Jenis Menu"', f"dari {len(by_item)} jenis menu dijual", over2_cnt > 0, over2_cnt == 0),
    ]
    ws1.row_dimensions[3].height = 10
    ws1.row_dimensions[4].height = 18
    ws1.row_dimensions[5].height = 26
    ws1.row_dimensions[6].height = 17

    for c1, c2, lbl, val, nfmt, sub_txt, danger_card, ok_card in kpi_specs:
        l1, l2 = get_column_letter(c1), get_column_letter(c2)
        if c1 != c2:
            ws1.merge_cells(f"{l1}4:{l2}4")
            ws1.merge_cells(f"{l1}5:{l2}5")
            ws1.merge_cells(f"{l1}6:{l2}6")
        ws1[f"{l1}4"] = lbl
        ws1[f"{l1}5"] = val
        ws1[f"{l1}5"].number_format = nfmt
        ws1[f"{l1}6"] = sub_txt

        bg = FILL_DANGER if danger_card else (FILL_KPI_TEAL if ok_card else FILL_KPI_NEUTRAL)
        vfont = FONT_KPI_VAL_RED if danger_card else (FONT_KPI_VAL_TEAL if ok_card else FONT_KPI_VAL)
        sfont = FONT_DANGER if danger_card else (FONT_OK if ok_card else FONT_KPI_SUB)
        top_side = RED_ACCENT_SIDE if danger_card else TEAL_ACCENT_SIDE

        style_range(ws1, c1, 4, c2, 4, fill=bg, font=FONT_KPI_LBL,
                    border=Border(top=top_side, left=THIN_BORDER_SIDE, right=THIN_BORDER_SIDE),
                    align=Alignment(horizontal="center", vertical="center"))
        style_range(ws1, c1, 5, c2, 5, fill=bg, font=vfont,
                    border=Border(left=THIN_BORDER_SIDE, right=THIN_BORDER_SIDE),
                    align=Alignment(horizontal="center", vertical="center"))
        style_range(ws1, c1, 6, c2, 6, fill=bg, font=sfont,
                    border=Border(bottom=THIN_BORDER_SIDE, left=THIN_BORDER_SIDE, right=THIN_BORDER_SIDE),
                    align=Alignment(horizontal="center", vertical="center"))

    # Section Title: Rekap BS per Category (Row 8)
    ws1.row_dimensions[7].height = 12
    ws1["A8"] = f"1. REKAP BAD STOCK PER CATEGORY & TREN 3 BULAN SEBELUMNYA ({', '.join(fmt_month_short_indo(x) for x in prev3)})"
    ws1["A8"].font = FONT_SEC_TITLE
    ws1.row_dimensions[8].height = 22

    # 2-Tier Grouped Header (Rows 9 & 10), Columns A..K (11 cols)
    # A: No | B: Category | C..F: Data Periode Dipilih (Jml Item, Produksi, Qty Terjual, Bad Stock)
    # G..I: Persentase BS - 3 Bulan Sebelumnya | J: % BS Bulan Aktif | K: Status BS
    ws1.row_dimensions[9].height = 22
    ws1.row_dimensions[10].height = 24

    ws1.merge_cells("A9:A10")
    ws1.merge_cells("B9:B10")
    ws1.merge_cells("C9:F9")
    ws1.merge_cells("G9:I9")
    ws1.merge_cells("J9:J10")
    ws1.merge_cells("K9:K10")

    ws1["A9"] = "No"
    ws1["B9"] = "Category"
    ws1["C9"] = f"Data Transaksi Periode Dipilih ({month_full})"
    ws1["G9"] = "Persentase BS — 3 Bulan Sebelumnya"
    ws1["J9"] = f"% BS\n{month_short}"
    ws1["K9"] = "Status\nStandar"

    sub_headers_cat = [
        (3, "Jml Item"),
        (4, "Produksi (Qty In)"),
        (5, "Qty Terjual"),
        (6, "Bad Stock (Qty BS)"),
        (7, f"% BS {fmt_month_short_indo(prev3[0])}"),
        (8, f"% BS {fmt_month_short_indo(prev3[1])}"),
        (9, f"% BS {fmt_month_short_indo(prev3[2])}"),
    ]
    for col_i, htxt in sub_headers_cat:
        ws1.cell(row=10, column=col_i, value=htxt)

    style_range(ws1, 1, 9, 2, 10, fill=FILL_SLATE_DARK, font=FONT_GRP_WHITE,
                align=Alignment(horizontal="center", vertical="center"))
    ws1["B9"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
    style_range(ws1, 3, 9, 6, 9, fill=FILL_SLATE_DARK, font=FONT_GRP_WHITE,
                align=Alignment(horizontal="center", vertical="center"))
    style_range(ws1, 7, 9, 9, 9, fill=FILL_SLATE_MID, font=FONT_GRP_WHITE,
                align=Alignment(horizontal="center", vertical="center"))
    style_range(ws1, 10, 9, 10, 10, fill=FILL_TEAL, font=FONT_GRP_WHITE,
                align=Alignment(horizontal="center", vertical="center", wrap_text=True))
    style_range(ws1, 11, 9, 11, 10, fill=FILL_SLATE_DARK, font=FONT_GRP_WHITE,
                align=Alignment(horizontal="center", vertical="center", wrap_text=True))

    style_range(ws1, 3, 10, 6, 10, fill=FILL_SUBHDR, font=FONT_TH,
                align=Alignment(horizontal="right", vertical="center"))
    style_range(ws1, 7, 10, 9, 10, fill=FILL_SUBHDR_HIST, font=FONT_TH,
                align=Alignment(horizontal="right", vertical="center"))

    cat_start = 11
    for idx, c in enumerate(by_cat):
        r = cat_start + idx
        ws1.row_dimensions[r].height = 21
        row_fill = FILL_ZEBRA if idx % 2 == 1 else None
        cat_name = c["category"]
        cat_key = cat_name.strip().lower()

        ws1.cell(row=r, column=1, value=idx + 1)
        ws1.cell(row=r, column=2, value=cat_name)
        ws1.cell(row=r, column=3, value=c.get("itemCount", 0)).number_format = FMT_INT
        set_qty(ws1.cell(row=r, column=4), c.get("qtyIn", 0))
        set_qty(ws1.cell(row=r, column=5), c.get("qtySold", 0))
        set_qty(ws1.cell(row=r, column=6), c.get("qtyBS", 0))

        style_range(ws1, 1, r, 6, r, fill=row_fill, font=FONT_TD)
        ws1.cell(row=r, column=1).alignment = Alignment(horizontal="center", vertical="center")
        ws1.cell(row=r, column=2).font = FONT_BOLD
        ws1.cell(row=r, column=6).font = FONT_BOLD
        for ci in (3, 4, 5, 6):
            ws1.cell(row=r, column=ci).alignment = Alignment(horizontal="right", vertical="center")

        for h_i, pym in enumerate(prev3):
            hc = ws1.cell(row=r, column=7 + h_i)
            hc.border = BORDER_HIST_START if h_i == 0 else BORDER_CELL
            apply_pct_cell(hc, cat_hist[pym].get(cat_key))

        act_cell = ws1.cell(row=r, column=10)
        act_cell.border = BORDER_HIST_START
        apply_pct_cell(act_cell, c.get("bsRatioInPct"), is_formula=True, formula_str=f"=IFERROR(F{r}/D{r},0)")

        st_cell = ws1.cell(row=r, column=11)
        st_cell.border = BORDER_CELL
        apply_status_cell(st_cell, c.get("bsRatioInPct"), c.get("qtyBS", 0))

    cat_end = max(cat_start, cat_start + len(by_cat) - 1)
    cat_tot = cat_end + 1
    ws1.row_dimensions[cat_tot].height = 23
    ws1.merge_cells(f"A{cat_tot}:B{cat_tot}")
    ws1[f"A{cat_tot}"] = "TOTAL KESELURUHAN"

    for col_i, col_l, nf in [(3, "C", FMT_INT), (4, "D", FMT_NUM), (5, "E", FMT_NUM), (6, "F", FMT_NUM)]:
        cell = ws1.cell(row=cat_tot, column=col_i, value=f"=SUM({col_l}{cat_start}:{col_l}{cat_end})")
        cell.number_format = nf

    style_range(ws1, 1, cat_tot, 11, cat_tot, fill=FILL_TOTAL, font=FONT_BOLD, border=BORDER_TOTAL)
    ws1[f"A{cat_tot}"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
    for ci in (3, 4, 5, 6):
        ws1.cell(row=cat_tot, column=ci).alignment = Alignment(horizontal="right", vertical="center")

    for h_i, pym in enumerate(prev3):
        hc = ws1.cell(row=cat_tot, column=7 + h_i)
        hc.border = BORDER_TOTAL
        apply_pct_cell(hc, sum_hist.get(pym))

    tot_pct_cell = ws1.cell(row=cat_tot, column=10)
    tot_pct_cell.border = BORDER_TOTAL
    apply_pct_cell(tot_pct_cell, tot_pct, is_formula=True, formula_str=f"=IFERROR(F{cat_tot}/D{cat_tot},0)")

    tot_st_cell = ws1.cell(row=cat_tot, column=11)
    tot_st_cell.border = BORDER_TOTAL
    apply_status_cell(tot_st_cell, tot_pct, tot_bs)

    # Top 10 Item BS Table (full width cols A..K aligned with Category table above, no chart)
    top_items = [it for it in by_item if float(it.get("qtyBS", 0) or 0) > 0][:10]
    sec2_row = cat_tot + 2
    ws1.row_dimensions[cat_tot + 1].height = 14
    ws1.row_dimensions[sec2_row].height = 22
    ws1.cell(row=sec2_row, column=1, value="2. TOP 10 ITEM BAD STOCK TERTINGGI (QTY)").font = FONT_SEC_TITLE

    top_hdr = sec2_row + 1
    ws1.row_dimensions[top_hdr].height = 24
    ws1.merge_cells(f"B{top_hdr}:C{top_hdr}")
    t_headers = [
        (1, "No", "center"),
        (2, "Nama Produk / Item", "left"),
        (4, "Category", "left"),
        (5, "Sub Category", "left"),
        (6, "Kode Item", "center"),
        (7, "Produksi (Qty In)", "right"),
        (8, "Qty Terjual", "right"),
        (9, "Bad Stock (Qty BS)", "right"),
        (10, f"% BS ({month_short})", "right"),
        (11, "Status Standar", "center"),
    ]
    style_range(ws1, 1, top_hdr, 11, top_hdr, fill=FILL_SLATE_DARK, font=FONT_GRP_WHITE)
    for col_i, htxt, hal in t_headers:
        c = ws1.cell(row=top_hdr, column=col_i, value=htxt)
        if col_i == 10:
            c.fill = FILL_TEAL
        c.alignment = Alignment(horizontal=hal, vertical="center", indent=(1 if hal == "left" else 0))

    top_start = top_hdr + 1
    for i, it in enumerate(top_items):
        r = top_start + i
        ws1.row_dimensions[r].height = 20.5
        ws1.merge_cells(f"B{r}:C{r}")
        ws1.cell(row=r, column=1, value=i + 1)
        ws1.cell(row=r, column=2, value=it["productName"])
        ws1.cell(row=r, column=4, value=it["category"])
        ws1.cell(row=r, column=5, value=it.get("subCategory", "-"))
        ws1.cell(row=r, column=6, value=it.get("productCode", ""))
        set_qty(ws1.cell(row=r, column=7), it.get("qtyIn", 0))
        set_qty(ws1.cell(row=r, column=8), it.get("qtySold", 0))
        set_qty(ws1.cell(row=r, column=9), it.get("qtyBS", 0))

        style_range(ws1, 1, r, 9, r, fill=(FILL_ZEBRA if i % 2 == 1 else None), font=FONT_TD)
        ws1.cell(row=r, column=1).alignment = Alignment(horizontal="center", vertical="center")
        ws1.cell(row=r, column=2).font = FONT_BOLD
        ws1.cell(row=r, column=2).alignment = Alignment(horizontal="left", vertical="center", indent=1)
        ws1.cell(row=r, column=6).alignment = Alignment(horizontal="center", vertical="center")
        ws1.cell(row=r, column=6).font = FONT_TD_MUTED
        ws1.cell(row=r, column=9).font = FONT_BOLD
        for ci in (7, 8, 9):
            ws1.cell(row=r, column=ci).alignment = Alignment(horizontal="right", vertical="center")

        pcell = ws1.cell(row=r, column=10)
        pcell.border = BORDER_HIST_START
        apply_pct_cell(pcell, it.get("bsRatioInPct"), is_formula=True, formula_str=f"=IFERROR(I{r}/G{r},0)")

        scell = ws1.cell(row=r, column=11)
        scell.border = BORDER_CELL
        apply_status_cell(scell, it.get("bsRatioInPct"), it.get("qtyBS", 0))

    # Explicit polished column widths on Sheet 1
    col_widths_s1 = {
        "A": 6, "B": 24, "C": 12, "D": 18, "E": 16, "F": 18,
        "G": 14, "H": 14, "I": 14, "J": 14, "K": 16
    }
    for cl, w in col_widths_s1.items():
        ws1.column_dimensions[cl].width = w

    # =========================================================================
    # SHEET 2: REKAP SUB KATEGORI (WITH 3-MONTH % BS COMPARISON)
    # =========================================================================
    ws2 = wb.create_sheet("REKAP SUB KATEGORI")
    ws2.views.sheetView[0].showGridLines = False
    setup_print_landscape(ws2)

    write_sheet_banner(
        ws2, 11,
        f"REKAP BAD STOCK PER SUB-CATEGORY — {branch_code} ({branch_name})",
        banner_sub
    )

    ws2.row_dimensions[3].height = 10
    ws2.row_dimensions[4].height = 22
    ws2.row_dimensions[5].height = 24

    ws2.merge_cells("A4:A5")
    ws2.merge_cells("B4:B5")
    ws2.merge_cells("C4:C5")
    ws2.merge_cells("D4:F4")
    ws2.merge_cells("G4:I4")
    ws2.merge_cells("J4:J5")
    ws2.merge_cells("K4:K5")

    ws2["A4"] = "No"
    ws2["B4"] = "Sub Category"
    ws2["C4"] = "Category"
    ws2["D4"] = f"Periode Dipilih ({month_full})"
    ws2["G4"] = "Persentase BS — 3 Bulan Sebelumnya"
    ws2["J4"] = f"% BS\n{month_short}"
    ws2["K4"] = "Status\nStandar"

    for ci, htxt in [
        (4, "Jml Item"),
        (5, "Produksi (Qty In)"),
        (6, "Bad Stock (Qty BS)"),
        (7, f"% BS {fmt_month_short_indo(prev3[0])}"),
        (8, f"% BS {fmt_month_short_indo(prev3[1])}"),
        (9, f"% BS {fmt_month_short_indo(prev3[2])}"),
    ]:
        ws2.cell(row=5, column=ci, value=htxt)

    style_range(ws2, 1, 4, 3, 5, fill=FILL_SLATE_DARK, font=FONT_GRP_WHITE,
                align=Alignment(horizontal="center", vertical="center"))
    ws2["B4"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws2["C4"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
    style_range(ws2, 4, 4, 6, 4, fill=FILL_SLATE_DARK, font=FONT_GRP_WHITE,
                align=Alignment(horizontal="center", vertical="center"))
    style_range(ws2, 7, 4, 9, 4, fill=FILL_SLATE_MID, font=FONT_GRP_WHITE,
                align=Alignment(horizontal="center", vertical="center"))
    style_range(ws2, 10, 4, 10, 5, fill=FILL_TEAL, font=FONT_GRP_WHITE,
                align=Alignment(horizontal="center", vertical="center", wrap_text=True))
    style_range(ws2, 11, 4, 11, 5, fill=FILL_SLATE_DARK, font=FONT_GRP_WHITE,
                align=Alignment(horizontal="center", vertical="center", wrap_text=True))

    style_range(ws2, 4, 5, 6, 5, fill=FILL_SUBHDR, font=FONT_TH,
                align=Alignment(horizontal="right", vertical="center"))
    style_range(ws2, 7, 5, 9, 5, fill=FILL_SUBHDR_HIST, font=FONT_TH,
                align=Alignment(horizontal="right", vertical="center"))

    sub_start = 6
    for idx, s in enumerate(by_sub):
        r = sub_start + idx
        ws2.row_dimensions[r].height = 20
        ck = str(s.get("category") or "").strip().lower()
        sk = str(s.get("subCategory") or "").strip().lower()

        ws2.cell(row=r, column=1, value=idx + 1)
        ws2.cell(row=r, column=2, value=s.get("subCategory", "-"))
        ws2.cell(row=r, column=3, value=s.get("category", "-"))
        ws2.cell(row=r, column=4, value=s.get("itemCount", 0)).number_format = FMT_INT
        set_qty(ws2.cell(row=r, column=5), s.get("qtyIn", 0))
        set_qty(ws2.cell(row=r, column=6), s.get("qtyBS", 0))

        style_range(ws2, 1, r, 6, r, fill=(FILL_ZEBRA if idx % 2 == 1 else None), font=FONT_TD)
        ws2.cell(row=r, column=1).alignment = Alignment(horizontal="center", vertical="center")
        ws2.cell(row=r, column=2).font = FONT_BOLD
        ws2.cell(row=r, column=6).font = FONT_BOLD
        for ci in (4, 5, 6):
            ws2.cell(row=r, column=ci).alignment = Alignment(horizontal="right", vertical="center")

        for h_i, pym in enumerate(prev3):
            hc = ws2.cell(row=r, column=7 + h_i)
            hc.border = BORDER_HIST_START if h_i == 0 else BORDER_CELL
            hpct = sub_hist[pym].get(f"{ck}||{sk}", sub_only_hist[pym].get(sk))
            apply_pct_cell(hc, hpct)

        ac = ws2.cell(row=r, column=10)
        ac.border = BORDER_HIST_START
        apply_pct_cell(ac, s.get("bsRatioInPct"), is_formula=True, formula_str=f"=IFERROR(F{r}/E{r},0)")

        sc = ws2.cell(row=r, column=11)
        sc.border = BORDER_CELL
        apply_status_cell(sc, s.get("bsRatioInPct"), s.get("qtyBS", 0))

    if by_sub:
        sub_end = sub_start + len(by_sub) - 1
        sub_tot = sub_end + 1
        ws2.row_dimensions[sub_tot].height = 23
        ws2.merge_cells(f"A{sub_tot}:C{sub_tot}")
        ws2[f"A{sub_tot}"] = "TOTAL SUB CATEGORY"
        ws2.cell(row=sub_tot, column=4, value=f"=SUM(D{sub_start}:D{sub_end})").number_format = FMT_INT
        ws2.cell(row=sub_tot, column=5, value=f"=SUM(E{sub_start}:E{sub_end})").number_format = FMT_NUM
        ws2.cell(row=sub_tot, column=6, value=f"=SUM(F{sub_start}:F{sub_end})").number_format = FMT_NUM
        style_range(ws2, 1, sub_tot, 11, sub_tot, fill=FILL_TOTAL, font=FONT_BOLD, border=BORDER_TOTAL)
        ws2[f"A{sub_tot}"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
        for ci in (4, 5, 6):
            ws2.cell(row=sub_tot, column=ci).alignment = Alignment(horizontal="right", vertical="center")
        for h_i, pym in enumerate(prev3):
            hc = ws2.cell(row=sub_tot, column=7 + h_i)
            hc.border = BORDER_TOTAL
            apply_pct_cell(hc, sum_hist.get(pym))
        ac_tot = ws2.cell(row=sub_tot, column=10)
        ac_tot.border = BORDER_TOTAL
        apply_pct_cell(ac_tot, tot_pct, is_formula=True, formula_str=f"=IFERROR(F{sub_tot}/E{sub_tot},0)")
        sc_tot = ws2.cell(row=sub_tot, column=11)
        sc_tot.border = BORDER_TOTAL
        apply_status_cell(sc_tot, tot_pct, tot_bs)

    ws2.freeze_panes = "A6"
    autofit_columns(ws2)

    # =========================================================================
    # SHEET 3: REPORT PER-ITEM (FROZEN HEADER + AUTOFILTER + STATUS BADGE)
    # =========================================================================
    ws3 = wb.create_sheet("REPORT PER-ITEM")
    setup_print_landscape(ws3)

    write_sheet_banner(
        ws3, 11,
        f"RINCIAN BAD STOCK PER ITEM PRODUK — {branch_code} ({branch_name})",
        banner_sub
    )
    ws3.row_dimensions[3].height = 8
    ws3.row_dimensions[4].height = 24

    hdrs_it = [
        "No", "Kode Item", "Nama Produk / Item", "Category", "Sub Category", "UOM",
        "Produksi (Qty In)", "Qty Terjual", "Bad Stock (Qty BS)", "% BS (Masuk)", "Status BS"
    ]
    for idx, h in enumerate(hdrs_it, 1):
        c = ws3.cell(row=4, column=idx, value=h)
        c.fill = FILL_TEAL if idx == 10 else FILL_SLATE_DARK
        c.font = FONT_GRP_WHITE
        c.border = BORDER_CELL
        c.alignment = Alignment(
            horizontal=("center" if idx in (1, 6, 11) else ("right" if idx in (7, 8, 9, 10) else "left")),
            vertical="center"
        )

    it_start = 5
    for i, it in enumerate(by_item):
        r = it_start + i
        ws3.row_dimensions[r].height = 19.5
        q_in = float(it.get("qtyIn", 0) or 0)
        q_sold = float(it.get("qtySold", 0) or 0)
        q_bs = float(it.get("qtyBS", 0) or 0)

        ws3.cell(row=r, column=1, value=i + 1)
        ws3.cell(row=r, column=2, value=it.get("productCode", ""))
        ws3.cell(row=r, column=3, value=it.get("productName", ""))
        ws3.cell(row=r, column=4, value=it.get("category", ""))
        ws3.cell(row=r, column=5, value=it.get("subCategory", "-"))
        ws3.cell(row=r, column=6, value=it.get("uom", "Pcs"))
        set_qty(ws3.cell(row=r, column=7), q_in)
        set_qty(ws3.cell(row=r, column=8), q_sold)
        set_qty(ws3.cell(row=r, column=9), q_bs)

        style_range(ws3, 1, r, 9, r, fill=(FILL_ZEBRA if i % 2 == 1 else None), font=FONT_TD)
        ws3.cell(row=r, column=1).alignment = Alignment(horizontal="center", vertical="center")
        ws3.cell(row=r, column=2).font = FONT_TD_MUTED
        ws3.cell(row=r, column=3).font = FONT_BOLD if q_bs > 0 else FONT_TD
        ws3.cell(row=r, column=6).alignment = Alignment(horizontal="center", vertical="center")
        ws3.cell(row=r, column=9).font = FONT_BOLD if q_bs > 0 else FONT_TD
        for ci in (7, 8, 9):
            ws3.cell(row=r, column=ci).alignment = Alignment(horizontal="right", vertical="center")

        pcell = ws3.cell(row=r, column=10)
        pcell.border = BORDER_CELL
        if q_in > 0:
            apply_pct_cell(pcell, it.get("bsRatioInPct"), is_formula=True, formula_str=f"=IFERROR(I{r}/G{r},0)")
        else:
            apply_pct_cell(pcell, None)

        scell = ws3.cell(row=r, column=11)
        scell.border = BORDER_CELL
        apply_status_cell(scell, it.get("bsRatioInPct"), q_bs)

    if by_item:
        it_end = it_start + len(by_item) - 1
        it_tot = it_end + 1
        ws3.row_dimensions[it_tot].height = 23
        ws3.merge_cells(f"A{it_tot}:F{it_tot}")
        ws3[f"A{it_tot}"] = f"TOTAL KESELURUHAN ({len(by_item)} ITEM AKTIF)"
        for ci, cl in [(7, "G"), (8, "H"), (9, "I")]:
            c = ws3.cell(row=it_tot, column=ci, value=f"=SUM({cl}{it_start}:{cl}{it_end})")
            c.number_format = FMT_NUM
        style_range(ws3, 1, it_tot, 11, it_tot, fill=FILL_TOTAL, font=FONT_BOLD, border=BORDER_TOTAL)
        ws3[f"A{it_tot}"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
        for ci in (7, 8, 9):
            ws3.cell(row=it_tot, column=ci).alignment = Alignment(horizontal="right", vertical="center")
        ptot = ws3.cell(row=it_tot, column=10)
        ptot.border = BORDER_TOTAL
        apply_pct_cell(ptot, tot_pct, is_formula=True, formula_str=f"=IFERROR(I{it_tot}/G{it_tot},0)")
        stot = ws3.cell(row=it_tot, column=11)
        stot.border = BORDER_TOTAL
        apply_status_cell(stot, tot_pct, tot_bs)
        ws3.auto_filter.ref = f"A4:K{it_end}"

    ws3.freeze_panes = "A5"
    autofit_columns(ws3)

    # =========================================================================
    # SHEET 4: REKAP PER CABANG (WHEN EXPORTING CONSOLIDATED 'ALL')
    # =========================================================================
    if by_branch:
        ws4 = wb.create_sheet("REKAP PER CABANG")
        ws4.views.sheetView[0].showGridLines = False
        setup_print_landscape(ws4)

        write_sheet_banner(
            ws4, 11,
            f"PERINGKAT & REKAP BAD STOCK PER CABANG — PERIODE {month_full.upper()}",
            banner_sub
        )
        ws4.row_dimensions[3].height = 10
        ws4.row_dimensions[4].height = 24

        hdrs_br = [
            "No", "Kode", "Nama Cabang / Outlet", "Gudang Outlet", "Jml Menu",
            "Produksi (Pcs)", "Qty Terjual (Pcs)", "Total BS (Pcs)", "Menu BS > 2%", "% BS (Masuk)", "Status BS"
        ]
        for idx, h in enumerate(hdrs_br, 1):
            c = ws4.cell(row=4, column=idx, value=h)
            c.fill = FILL_TEAL if idx == 10 else FILL_SLATE_DARK
            c.font = FONT_GRP_WHITE
            c.border = BORDER_CELL
            c.alignment = Alignment(
                horizontal=("center" if idx in (1, 2, 11) else ("right" if idx in (5, 6, 7, 8, 9, 10) else "left")),
                vertical="center"
            )

        br_start = 5
        for i, b in enumerate(by_branch):
            r = br_start + i
            ws4.row_dimensions[r].height = 21
            ws4.cell(row=r, column=1, value=i + 1)
            ws4.cell(row=r, column=2, value=b.get("branchCode", ""))
            ws4.cell(row=r, column=3, value=b.get("branchName", ""))
            ws4.cell(row=r, column=4, value=b.get("outletLocation", "Outlet"))
            ws4.cell(row=r, column=5, value=b.get("itemCount", 0)).number_format = FMT_INT
            set_qty(ws4.cell(row=r, column=6), b.get("qtyIn", 0))
            set_qty(ws4.cell(row=r, column=7), b.get("qtySold", 0))
            set_qty(ws4.cell(row=r, column=8), b.get("qtyBS", 0))
            ws4.cell(row=r, column=9, value=int(b.get("over2Count", 0) or 0)).number_format = FMT_INT

            style_range(ws4, 1, r, 9, r, fill=(FILL_ZEBRA if i % 2 == 1 else None), font=FONT_TD)
            ws4.cell(row=r, column=1).alignment = Alignment(horizontal="center", vertical="center")
            ws4.cell(row=r, column=2).alignment = Alignment(horizontal="center", vertical="center")
            ws4.cell(row=r, column=2).font = FONT_BOLD
            ws4.cell(row=r, column=3).font = FONT_BOLD
            ws4.cell(row=r, column=8).font = FONT_BOLD
            for ci in (5, 6, 7, 8, 9):
                ws4.cell(row=r, column=ci).alignment = Alignment(horizontal="right", vertical="center")

            pcell = ws4.cell(row=r, column=10)
            pcell.border = BORDER_CELL
            apply_pct_cell(pcell, b.get("bsRatioInPct"), is_formula=True, formula_str=f"=IFERROR(H{r}/F{r},0)")

            scell = ws4.cell(row=r, column=11)
            scell.border = BORDER_CELL
            apply_status_cell(scell, b.get("bsRatioInPct"), b.get("qtyBS", 0))

        br_end = br_start + len(by_branch) - 1
        br_tot = br_end + 1
        ws4.row_dimensions[br_tot].height = 23
        ws4.merge_cells(f"A{br_tot}:D{br_tot}")
        ws4[f"A{br_tot}"] = f"TOTAL KONSOLIDASI ({len(by_branch)} CABANG)"
        ws4.cell(row=br_tot, column=5, value=f"=SUM(E{br_start}:E{br_end})").number_format = FMT_INT
        for ci, cl in [(6, "F"), (7, "G"), (8, "H"), (9, "I")]:
            ws4.cell(row=br_tot, column=ci, value=f"=SUM({cl}{br_start}:{cl}{br_end})").number_format = FMT_NUM
        style_range(ws4, 1, br_tot, 11, br_tot, fill=FILL_TOTAL, font=FONT_BOLD, border=BORDER_TOTAL)
        ws4[f"A{br_tot}"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
        for ci in (5, 6, 7, 8, 9):
            ws4.cell(row=br_tot, column=ci).alignment = Alignment(horizontal="right", vertical="center")

        ptot_b = ws4.cell(row=br_tot, column=10)
        ptot_b.border = BORDER_TOTAL
        apply_pct_cell(ptot_b, tot_pct, is_formula=True, formula_str=f"=IFERROR(H{br_tot}/F{br_tot},0)")
        stot_b = ws4.cell(row=br_tot, column=11)
        stot_b.border = BORDER_TOTAL
        apply_status_cell(stot_b, tot_pct, tot_bs)

        autofit_columns(ws4)

    # =========================================================================
    # SHEET 5: TREN BULANAN (HISTORICAL MONTHLY TREND + CHART)
    # =========================================================================
    if all_pts:
        ws5 = wb.create_sheet("TREN BULANAN")
        ws5.views.sheetView[0].showGridLines = False
        setup_print_landscape(ws5)

        write_sheet_banner(
            ws5, 8,
            f"RIWAYAT & TREN BAD STOCK BULANAN — {branch_code} ({branch_name})",
            f"Rekap seluruh bulan tersimpan untuk {branch_code}   |   Standar Batas BS: Maks. 2,00%"
        )
        ws5.row_dimensions[3].height = 10
        ws5.row_dimensions[4].height = 24

        hdrs_tr = [
            "No", "Bulan Laporan", "Rentang Tanggal", "Produksi (Qty In)",
            "Qty Terjual", "Bad Stock (Qty BS)", "% BS (Masuk)", "Status BS"
        ]
        for idx, h in enumerate(hdrs_tr, 1):
            c = ws5.cell(row=4, column=idx, value=h)
            c.fill = FILL_TEAL if idx == 7 else FILL_SLATE_DARK
            c.font = FONT_GRP_WHITE
            c.border = BORDER_CELL
            c.alignment = Alignment(
                horizontal=("center" if idx in (1, 8) else ("right" if idx in (4, 5, 6, 7) else "left")),
                vertical="center"
            )

        tr_start = 5
        for i, p in enumerate(all_pts):
            r = tr_start + i
            ws5.row_dimensions[r].height = 21
            rng_txt = f"{fmt_date_indo(p['startDate'])} – {fmt_date_indo(p['endDate'])}" if p["startDate"] else fmt_month_indo(p["month"])
            ws5.cell(row=r, column=1, value=i + 1)
            ws5.cell(row=r, column=2, value=fmt_month_indo(p["month"]))
            ws5.cell(row=r, column=3, value=rng_txt)
            set_qty(ws5.cell(row=r, column=4), p["qtyIn"])
            set_qty(ws5.cell(row=r, column=5), p["qtySold"])
            set_qty(ws5.cell(row=r, column=6), p["qtyBS"])

            is_cur = (p["month"] == month)
            style_range(ws5, 1, r, 6, r, fill=(FILL_ACT_COL if is_cur else (FILL_ZEBRA if i % 2 == 1 else None)), font=FONT_TD)
            ws5.cell(row=r, column=1).alignment = Alignment(horizontal="center", vertical="center")
            ws5.cell(row=r, column=2).font = FONT_BOLD
            ws5.cell(row=r, column=6).font = FONT_BOLD
            for ci in (4, 5, 6):
                ws5.cell(row=r, column=ci).alignment = Alignment(horizontal="right", vertical="center")

            pcell = ws5.cell(row=r, column=7)
            pcell.border = BORDER_CELL
            apply_pct_cell(pcell, p["bsRatioInPct"], is_formula=True, formula_str=f"=IFERROR(F{r}/D{r},0)")

            scell = ws5.cell(row=r, column=8)
            scell.border = BORDER_CELL
            apply_status_cell(scell, p["bsRatioInPct"], p["qtyBS"])

        autofit_columns(ws5)

    wb.save(output_xlsx_path)
    return output_xlsx_path


def main():
    parser = argparse.ArgumentParser(description="Export Executive Excel Dashboard from report JSON")
    parser.add_argument("--branch", default="SAIA", help="Branch code (e.g. SAIA or ALL)")
    parser.add_argument("--month", required=True, help="Month YYYY-MM")
    parser.add_argument("--out", help="Optional output .xlsx path")
    args = parser.parse_args()

    json_path = os.path.join(REPORTS_DIR, f"{args.branch}_{args.month}.json")
    if not os.path.exists(json_path):
        print(f"Report JSON not found: {json_path}", file=sys.stderr)
        sys.exit(1)

    out = build_excel_dashboard(json_path, args.out)
    print("Generated Excel Dashboard:", out)


if __name__ == "__main__":
    main()
