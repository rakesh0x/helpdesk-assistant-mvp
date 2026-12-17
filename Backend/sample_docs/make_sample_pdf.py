"""Generate sample_docs/employee_handbook.pdf: a policy PDF containing a ruled table.

Run:  .venv/bin/python sample_docs/make_sample_pdf.py
"""
from pathlib import Path

import pymupdf

PARAGRAPHS_BEFORE = [
    ("h1", "Employee Handbook 2026"),
    ("h2", "1. Notice Period"),
    ("p", "Employees who resign must serve a notice period based on their level. The notice "
          "period starts on the day the resignation is accepted in the HR portal. Notice periods "
          "may be bought out with approval from the reporting manager and HR."),
    ("h2", "2. Hardware Allowance"),
    ("p", "Each employee is entitled to a laptop allowance according to the table below."),
]
TABLE = [
    ["Level", "Laptop limit", "Monitors"],
    ["L1", "INR 60,000", "1"],
    ["L2", "INR 80,000", "1"],
    ["L3", "INR 100,000", "2"],
]
PARAGRAPHS_AFTER = [
    ("h2", "3. Requesting a New Laptop"),
    ("p", "To request a new laptop, open the IT portal, go to Assets, choose New Laptop and attach "
          "your manager's approval. Requests are fulfilled within 5 working days."),
]
SIZES = {"h1": 20, "h2": 14, "p": 11}
LEFT, WIDTH = 50, 495


def _write(page: pymupdf.Page, y: float, items) -> float:
    for kind, text in items:
        size = SIZES[kind]
        font = "hebo" if kind != "p" else "helv"
        rect = pymupdf.Rect(LEFT, y, LEFT + WIDTH, y + 200)
        # insert_textbox returns the unused height; use it to advance y.
        unused = page.insert_textbox(rect, text, fontsize=size, fontname=font)
        y += 200 - unused + (12 if kind != "p" else 14)
    return y


def build(path: Path) -> Path:
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    y = _write(page, 50, PARAGRAPHS_BEFORE)
    col_w, row_h = WIDTH / 3, 22
    for r, row in enumerate(TABLE):
        for c, cell in enumerate(row):
            rect = pymupdf.Rect(LEFT + c * col_w, y + r * row_h, LEFT + (c + 1) * col_w, y + (r + 1) * row_h)
            page.draw_rect(rect, color=(0, 0, 0), width=0.8)
            page.insert_text((rect.x0 + 5, rect.y0 + 15), cell, fontsize=11,
                             fontname="hebo" if r == 0 else "helv")
    y += len(TABLE) * row_h + 20
    _write(page, y, PARAGRAPHS_AFTER)
    doc.save(str(path))
    return path


if __name__ == "__main__":
    print(f"wrote {build(Path(__file__).with_name('employee_handbook.pdf'))}")
