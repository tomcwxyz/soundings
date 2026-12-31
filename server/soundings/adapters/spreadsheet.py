"""Reads named sheets from an Excel (.xlsx) or OpenDocument (.ods) workbook."""

import io
import zipfile
from typing import Any
from xml.etree import ElementTree

import openpyxl

_NS = "{urn:oasis:names:tc:opendocument:xmlns:%s:1.0}"
_TABLE, _OFFICE, _TEXT = (_NS % name for name in ("table", "office", "text"))


def read_sheets(content: bytes, names: list[str]) -> dict[str, list[list[Any]]]:
    """Rows of each named sheet that exists. Numbers are numbers; blanks are None."""
    if "content.xml" in zipfile.ZipFile(io.BytesIO(content)).namelist():
        return _read_ods(content, names)
    workbook = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    return {
        name: [list(row) for row in workbook[name].iter_rows(values_only=True)]
        for name in names
        if name in workbook.sheetnames
    }


def _read_ods(content: bytes, names: list[str]) -> dict[str, list[list[Any]]]:
    sheets: dict[str, list[list[Any]]] = {}
    current = ""
    with zipfile.ZipFile(io.BytesIO(content)).open("content.xml") as xml:
        # A whole workbook is large, so read it as a stream and drop each part once used.
        for event, element in ElementTree.iterparse(xml, events=("start", "end")):  # noqa: S314
            if event == "start":
                if element.tag == f"{_TABLE}table":
                    current = element.get(f"{_TABLE}name", "")
                continue
            if element.tag == f"{_TABLE}table-row":
                if current in names:
                    sheets.setdefault(current, []).append(_ods_row(element))
                element.clear()
            elif element.tag == f"{_TABLE}table":
                element.clear()
                if len(sheets) == len(names):
                    break
    return sheets


def _ods_row(row: ElementTree.Element) -> list[Any]:
    cells: list[Any] = []
    blanks = 0
    for cell in row:
        if cell.tag not in (f"{_TABLE}table-cell", f"{_TABLE}covered-table-cell"):
            continue
        # One element can stand for several identical cells, often thousands of
        # blank ones at the end of a row; those are dropped.
        repeat = int(cell.get(f"{_TABLE}number-columns-repeated", "1"))
        number = cell.get(f"{_OFFICE}value")
        lines = ["".join(p.itertext()) for p in cell.findall(f"{_TEXT}p")]
        value = float(number) if number is not None else "\n".join(lines) or None
        if value is None:
            blanks += repeat
            continue
        cells += [None] * blanks + [value] * repeat
        blanks = 0
    return cells
