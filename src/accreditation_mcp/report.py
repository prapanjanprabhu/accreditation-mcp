"""Write attainment results to a formatted Excel workbook (SAR evidence)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

HEADER_FILL = PatternFill("solid", fgColor="1F3A5F")
HEADER_FONT = Font(bold=True, color="FFFFFF")
MET_FILL = PatternFill("solid", fgColor="E3F2E1")
MISS_FILL = PatternFill("solid", fgColor="FBE4E2")
THIN = Side(style="thin", color="C8CCD2")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)

CO_COLUMNS = {
    "co": "CO",
    "cie_student_target_pct": "CIE target %",
    "cie_students_assessed": "CIE students assessed",
    "cie_students_attained": "CIE students attained",
    "cie_pct_students_attained": "CIE % attained",
    "cie_level": "CIE level",
    "see_student_target_pct": "SEE target %",
    "see_students_assessed": "SEE students assessed",
    "see_students_attained": "SEE students attained",
    "see_pct_students_attained": "SEE % attained",
    "see_level": "SEE level",
    "direct_attainment": "Direct attainment",
    "survey_responses": "Survey responses",
    "indirect_attainment": "Indirect attainment",
    "final_attainment": "Final attainment",
    "target": "Target level",
    "target_met": "Target met",
    "gap_to_target": "Gap to target",
    "notes": "Notes",
}

SETTING_LABELS = {
    "student_target_mode": "Student target mode",
    "student_target_pct": "Student target % (fixed mode)",
    "level3_pct": "Level 3 if % students attaining >=",
    "level2_pct": "Level 2 if % students attaining >=",
    "level1_pct": "Level 1 if % students attaining >=",
    "cie_weight": "CIE weight in direct attainment",
    "see_weight": "SEE weight in direct attainment",
    "direct_weight": "Direct weight in final attainment",
    "indirect_weight": "Indirect (survey) weight in final attainment",
    "survey_scale_max": "Survey rating scale maximum",
    "target_attainment_level": "Target CO attainment level",
    "see_max_marks": "SEE maximum marks (default)",
    "see_absent": "SEE absentees",
}


def neutralise_formulas(wb) -> None:
    """Store text starting with "=" as text. Nothing here writes real formulas, so any
    formula cell came from input data (a roll number, course code...)."""
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                if cell.data_type == "f":
                    cell.data_type = "s"
                    cell.quotePrefix = True  # stays text if the cell is edited in Excel


def _style_sheet(ws, header_row: int = 1) -> None:
    for cell in ws[header_row]:
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(wrap_text=True, vertical="center", horizontal="center")
    for row in ws.iter_rows(min_row=header_row, max_row=ws.max_row):
        for cell in row:
            cell.border = BORDER
            if cell.row > header_row and cell.column > 1 and (
                isinstance(cell.value, (int, float)) or cell.value in ("-", "Yes", "No")
            ):
                cell.alignment = Alignment(horizontal="center")
    for idx, col in enumerate(ws.columns, start=1):
        width = max(len(str(c.value)) if c.value is not None else 0 for c in col)
        ws.column_dimensions[get_column_letter(idx)].width = min(max(10, width + 2), 48)
    ws.row_dimensions[header_row].height = 32
    ws.freeze_panes = ws.cell(row=header_row + 1, column=2)
    # Print on landscape pages, all columns on one page width.
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0


def export_workbook(co_result: dict[str, Any], po_result: dict[str, Any], output_path: str | Path) -> str:
    out = Path(output_path).expanduser()
    if out.suffix.lower() != ".xlsx":
        out = out.with_suffix(".xlsx")
    out.parent.mkdir(parents=True, exist_ok=True)

    co_df = pd.DataFrame(co_result["co_attainment"])[list(CO_COLUMNS)].rename(columns=CO_COLUMNS)
    co_df["Target met"] = co_df["Target met"].map({True: "Yes", False: "No"})

    matrix = pd.DataFrame(po_result["co_po_matrix"]).T
    matrix.index.name = "CO"
    matrix = matrix.replace(0, "-")
    po_row = pd.DataFrame([po_result["po_attainment"]], index=["Course PO attainment"])
    matrix_with_po = pd.concat([matrix, po_row.fillna("-")])
    matrix_with_po.index.name = "CO"

    student = co_result["_student_co_pct"].round(1)
    student.index.name = "Roll no"
    see = co_result["_student_see_pct"].round(1)
    student = student.join(see.rename("SEE %"), how="outer")

    summary = co_result["summary"]
    summary_rows = [
        ("Course", co_result["course_code"]),
        ("COs", summary["cos_total"]),
        ("COs meeting target", summary["cos_meeting_target"]),
        ("COs below target", ", ".join(summary["cos_below_target"]) or "None"),
        ("Mean final CO attainment", summary["mean_final_attainment"]),
        ("Students in CIE", summary["students_in_cie"]),
        ("Students with SEE result", summary["students_with_see_result"]),
    ]
    cfg = co_result["config_used"]
    settings_rows = [(label, cfg[key]) for key, label in SETTING_LABELS.items()]

    with pd.ExcelWriter(out, engine="openpyxl") as xw:
        pd.DataFrame(summary_rows, columns=["Item", "Value"]).to_excel(xw, sheet_name="Summary", index=False)
        co_df.to_excel(xw, sheet_name="CO Attainment", index=False)
        matrix_with_po.to_excel(xw, sheet_name="CO-PO Matrix & PO")
        student.to_excel(xw, sheet_name="Student CO %")
        pd.DataFrame(settings_rows, columns=["Setting", "Value"]).to_excel(xw, sheet_name="Settings", index=False)

        wb = xw.book
        neutralise_formulas(wb)
        for name in wb.sheetnames:
            _style_sheet(wb[name])
        ws = wb["CO Attainment"]
        met_col = list(CO_COLUMNS.values()).index("Target met") + 1
        for r in range(2, ws.max_row + 1):
            fill = MET_FILL if ws.cell(r, met_col).value == "Yes" else MISS_FILL
            for c in range(1, ws.max_column + 1):
                ws.cell(r, c).fill = fill
        ws_m = wb["CO-PO Matrix & PO"]
        for c in range(1, ws_m.max_column + 1):
            ws_m.cell(ws_m.max_row, c).font = Font(bold=True)
    return str(out)
