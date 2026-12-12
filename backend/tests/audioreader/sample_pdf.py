import sys
from pathlib import Path

import pymupdf

PAGE_WIDTH = 595
PAGE_HEIGHT = 842
RUNNING_TITLE = "Harbor Handbook"
BODY_PARAGRAPHS = [
    (
        "Pilots check the tide table every morning, e.g. before the first tug leaves the dock. "
        "Costs are tracked in dollars: a typical mooring season costs $1,250 and covers 12 weeks."
    ),
    (
        "Visibility below 2 km (about 1.2 mi) triggers a delay of 30 minutes, and wind above 25 knots "
        "adds an escort. See https://www.example.org/harbor/rules for the full policy, "
        "which is updated in Q3 each year & reviewed by the port office."
    ),
    (
        "Berth allocation is coor- dinated by the control room, which balances arrivals against the "
        "available depth. Delays are reported in the 2024-05-17 incident log, etc."
    ),
]
BULLET_LINES = [
    "• Reading tide tables across seasons",
    "• Coordinating tugs and port control",
]
TABLE_ROWS = [
    ("Credential", "Harbor Pilot"),
    ("Exam code", "HPF-1"),
    ("Time limit", "90 minutes"),
]
REFERENCES = [
    "1. Doe, J., Roe, R.: Safe berthing in narrow channels. Journal of Port Studies 12(3), 45-67 (2019)",
    "2. Poe, P.: Tidal prediction for pilots. Maritime Review 8, 101-110 (2021)",
]


def _draw_table(page: pymupdf.Page, top: float) -> None:
    for row_index, (left_cell, right_cell) in enumerate(TABLE_ROWS):
        y = top + row_index * 24
        page.draw_rect(pymupdf.Rect(60, y, 230, y + 24), width=0.6)
        page.draw_rect(pymupdf.Rect(230, y, 420, y + 24), width=0.6)
        page.insert_text((66, y + 16), left_cell, fontsize=10)
        page.insert_text((236, y + 16), right_cell, fontsize=10)


def _body_page(document: pymupdf.Document, page_number: int) -> None:
    page = document.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
    page.insert_text((60, 40), RUNNING_TITLE, fontsize=9)
    page.insert_text((290, 810), str(page_number), fontsize=9)
    page.insert_text(
        (60, 100), f"{page_number}. Chapter {page_number} Overview", fontsize=18
    )
    top = 120.0
    for paragraph in BODY_PARAGRAPHS:
        page.insert_textbox(
            pymupdf.Rect(60, top, 535, top + 90), paragraph, fontsize=11
        )
        top += 100
    for line in BULLET_LINES:
        page.insert_text((70, top + 14), line, fontsize=11)
        top += 20
    if page_number % 4 == 0:
        _draw_table(page, top + 20)


def _references_page(document: pymupdf.Document, page_number: int) -> None:
    page = document.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
    page.insert_text((60, 40), RUNNING_TITLE, fontsize=9)
    page.insert_text((290, 810), str(page_number), fontsize=9)
    page.insert_text((60, 100), "References", fontsize=18)
    top = 120.0
    for reference in REFERENCES:
        page.insert_textbox(
            pymupdf.Rect(60, top, 535, top + 50), reference, fontsize=10
        )
        top += 56


def build_sample_pdf(path: Path, body_page_count: int = 11) -> Path:
    """Synthetic multi-page document with the layout traits the ingest pipeline must handle."""
    document = pymupdf.open()
    for page_number in range(1, body_page_count + 1):
        _body_page(document, page_number)
    _references_page(document, body_page_count + 1)
    document.save(path)
    return path


if __name__ == "__main__":
    print(build_sample_pdf(Path(sys.argv[1])))
