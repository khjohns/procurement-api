"""Bygger en blank Excel-mal for tilbudsevaluering (poengmodell).

Malen følger de samme reglene som evalueringsarbeidsflaten i appen
(`src/frontend/src/lib/stores/evaluation-computations.ts`):

- Prispoeng: 10 − 10·(Pe − Pb)/Pb, begrenset til [0, 10]. Pb er laveste pris > 0.
- Kriteriescore: vektet snitt av underkriteriene. Undervektene normaliseres.
- Totalscore: Σ(kriteriescore · kriterievekt) / Σ kriterievekter.
- Tomme poeng teller som 0.

Avvik fra appen: ved lik totalscore får leverandørene samme rangering (RANK),
mens appen gir fortløpende rangering etter sortering.

Alle resultater er formler, slik at arket regner selv når evaluator fyller inn.
Evalueringsarket bygges av en egen funksjon med arknavn som parameter, slik at
flere evaluatorer kan legges til senere uten å endre resten av malen.

Visuelt følger malen «Analysebordet» (`.interface-design/system.md`): varme
nøytraler, kun kantlinjer for dybde, teal som eneste aksent, og vektlinjen
(teal venstrekant + vektstolper) som signatur.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

from openpyxl import Workbook
from openpyxl.formatting.rule import DataBarRule, FormulaRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Protection, Side
from openpyxl.utils import get_column_letter
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.worksheet.worksheet import Worksheet

# ── Arknavn ──

ARK_OPPSETT = "Oppsett"
ARK_KRITERIER = "Kriterier"
ARK_EVALUERING = "Evaluering"
ARK_VURDERING = "Vurdering"
ARK_RESULTAT = "Resultat"
ARK_METODE = "Metode"

TYPE_KVALITET = "Kvalitet"
TYPE_PRIS = "Pris"

# ── Tokens (Analysebordet, se src/frontend/src/app.css) ──

INK = "1E2530"
INK_SECONDARY = "4D5666"
INK_MUTED = "6B6660"
INK_GHOST = "9A9488"
CANVAS = "EDEAE4"
FELT_RAISED = "F4F2EE"  # beregnede celler
INPUT_BG = "FFFFFF"  # inndata: hvit, Excel-konvensjon
WIRE = "CCC8BF"
WIRE_STRONG = "B8B4AB"
VEKT = "2B6B7F"
VEKT_BG = "EBF2F5"
VEKT_BAR = "9CC3CE"  # vektstolper: lys teal, tallet skal fortsatt lese
SCORE_HIGH = "3D7A5A"
SCORE_HIGH_BG = "EDF5F0"
SCORE_MID = "6B7A5A"
SCORE_LOW = "8B5A3D"
WARN = ("8B6914", "FDF6E8")

# Calibri/Consolas følger med Office på både Windows og Mac.
FONT_UI = "Calibri"
FONT_DATA = "Consolas"

_WIRE = Side(style="thin", color=WIRE)
_WIRE_STRONG = Side(style="thin", color=WIRE_STRONG)
_SPINE = Side(style="medium", color=VEKT)

B_ROW = Border(bottom=_WIRE)  # rad i tabell: kun skillelinje under
B_BOX = Border(left=_WIRE, right=_WIRE, top=_WIRE, bottom=_WIRE)  # frittstående felt
B_SPINE = Border(left=_SPINE, bottom=_WIRE)  # vektlinjen
B_BLOCK = Border(left=_WIRE_STRONG, bottom=_WIRE)  # start på leverandørblokk
B_HEAD = Border(bottom=_WIRE_STRONG)
B_HEAD_BLOCK = Border(left=_WIRE_STRONG, bottom=_WIRE_STRONG)
B_TOTAL = Border(top=_WIRE_STRONG, bottom=_WIRE_STRONG)

_UNLOCKED = Protection(locked=False)

FMT_SCORE = "0.0"
FMT_PCT = "0.0"
FMT_NOK = "#,##0"
FMT_DATE = "dd.mm.yyyy"


def _fill(color: str) -> PatternFill:
    return PatternFill("solid", start_color=color, end_color=color)


def _font(
    *,
    data: bool = False,
    bold: bool = False,
    color: str = INK,
    size: float | None = None,
    italic: bool = False,
) -> Font:
    return Font(
        name=FONT_DATA if data else FONT_UI,
        size=size or (10 if data else 11),
        bold=bold,
        italic=italic,
        color=color,
    )


@dataclass(frozen=True)
class Layout:
    """Plassering av rader og kolonner. Brukes av byggeren og av testene."""

    leverandorer: int = 5
    kriterier: int = 8
    rader: int = 40

    MAX_LEVERANDORER: ClassVar[int] = 20
    MAX_KRITERIER: ClassVar[int] = 30
    MAX_RADER: ClassVar[int] = 300

    # Felles: rad 1 tittel, rad 2 kontekst (anskaffelse · referanse · evaluator), rad 3 hjelpetekst
    # Oppsett
    INFO_FIRST: ClassVar[int] = 4  # Anskaffelse, Referanse, Evaluator, Dato
    LEV_HEADER: ClassVar[int] = 10
    # Kriterier
    KRIT_HEADER: ClassVar[int] = 5
    # Evaluering
    EVAL_STATUS: ClassVar[int] = 3
    EVAL_HEADER: ClassVar[int] = 5
    EVAL_FIRST_SCORE_COL: ClassVar[int] = 5  # E
    # Vurdering
    VURD_HEADER: ClassVar[int] = 5
    # Resultat: konklusjon øverst, så tabellen
    RES_SUMMARY_FIRST: ClassVar[int] = 5
    RES_HEADER: ClassVar[int] = 10
    RES_FIRST_LEV_COL: ClassVar[int] = 4  # D

    def __post_init__(self) -> None:
        for name, value, maximum in (
            ("leverandorer", self.leverandorer, self.MAX_LEVERANDORER),
            ("kriterier", self.kriterier, self.MAX_KRITERIER),
            ("rader", self.rader, self.MAX_RADER),
        ):
            if not 1 <= value <= maximum:
                raise ValueError(f"{name} må være mellom 1 og {maximum} (fikk {value})")

    # ── Oppsett ──
    def lev_row(self, i: int) -> int:
        return self.LEV_HEADER + 1 + i

    @property
    def lev_last(self) -> int:
        return self.lev_row(self.leverandorer - 1)

    @property
    def pb_row(self) -> int:
        return self.lev_last + 2

    # ── Kriterier ──
    def krit_row(self, j: int) -> int:
        return self.KRIT_HEADER + 1 + j

    @property
    def krit_last(self) -> int:
        return self.krit_row(self.kriterier - 1)

    @property
    def krit_sum_row(self) -> int:
        return self.krit_last + 1

    # ── Evaluering ──
    @property
    def eval_sub_header(self) -> int:
        return self.EVAL_HEADER + 1

    def eval_row(self, r: int) -> int:
        return self.EVAL_HEADER + 2 + r

    @property
    def eval_first(self) -> int:
        return self.eval_row(0)

    @property
    def eval_last(self) -> int:
        return self.eval_row(self.rader - 1)

    def eval_score_col(self, i: int) -> int:
        return self.EVAL_FIRST_SCORE_COL + 2 * i

    def eval_note_col(self, i: int) -> int:
        return self.eval_score_col(i) + 1

    # ── Vurdering ──
    def vurd_row(self, j: int) -> int:
        return self.VURD_HEADER + 1 + j

    def vurd_score_col(self, i: int) -> int:
        return 2 + 2 * i

    def vurd_lev_col(self, i: int) -> int:
        return self.vurd_score_col(i) + 1

    @property
    def vurd_samlet_col(self) -> int:
        return self.vurd_score_col(self.leverandorer)

    # ── Resultat ──
    def res_row(self, j: int) -> int:
        return self.RES_HEADER + 1 + j

    def res_lev_col(self, i: int) -> int:
        return self.RES_FIRST_LEV_COL + i

    @property
    def res_last(self) -> int:
        return self.res_row(self.kriterier - 1)

    @property
    def res_total_row(self) -> int:
        return self.res_last + 1

    @property
    def res_rank_row(self) -> int:
        return self.res_last + 2

    @property
    def res_summary_first(self) -> int:
        return self.RES_SUMMARY_FIRST


# ── Små hjelpere ──


def _rng(sheet: str, col: int, first: int, last: int) -> str:
    c = get_column_letter(col)
    return f"'{sheet}'!${c}${first}:${c}${last}"


def _info_ref(layout: Layout, k: int) -> str:
    """Referanse til infofelt i Oppsett: 0 anskaffelse, 1 referanse, 2 evaluator, 3 dato."""
    return f"'{ARK_OPPSETT}'!$B${layout.INFO_FIRST + k}"


def _lev_name_ref(layout: Layout, i: int) -> str:
    return f"'{ARK_OPPSETT}'!$A${layout.lev_row(i)}"


def _lev_header_formula(layout: Layout, i: int) -> str:
    ref = _lev_name_ref(layout, i)
    return f'=IF({ref}="","Leverandør {i + 1}",{ref})'


def _context_formula(layout: Layout) -> str:
    """Anskaffelse · referanse · evaluator. Gir sporbarhet på hver utskrevne side."""
    a, r, e = (_info_ref(layout, k) for k in range(3))
    return (
        f'=IF({a}="","Fyll inn anskaffelse i Oppsett",{a})'
        f'&IF({r}="",""," · "&{r})'
        f'&IF({e}="",""," · Evaluator: "&{e})'
    )


def _style_header(
    cell, *, align: str = "left", border: Border = B_HEAD, upper: bool = True
) -> None:
    """Dempet tabelloverskrift: små versaler, sekundær blekk, sterkere linje under."""
    if upper and isinstance(cell.value, str) and not cell.value.startswith("="):
        cell.value = cell.value.upper()
        cell.font = _font(bold=True, color=INK_SECONDARY, size=9)
    else:
        cell.font = _font(bold=True, color=INK, size=11)
    cell.alignment = Alignment(horizontal=align, vertical="bottom", wrap_text=True)
    cell.border = border


def _style_input(
    cell,
    *,
    data: bool = False,
    number_format: str | None = None,
    wrap: bool = False,
    border: Border = B_ROW,
    bold: bool = False,
    align: str | None = None,
) -> None:
    cell.fill = _fill(INPUT_BG)
    cell.border = border
    cell.font = _font(data=data, bold=bold)
    cell.protection = _UNLOCKED
    cell.alignment = Alignment(horizontal=align, vertical="top", wrap_text=wrap)
    if number_format:
        cell.number_format = number_format


def _style_calc(
    cell,
    *,
    data: bool = False,
    number_format: str | None = None,
    bold: bool = False,
    border: Border = B_ROW,
    fill: str = FELT_RAISED,
    size: float | None = None,
    color: str = INK,
    wrap: bool = False,
) -> None:
    cell.fill = _fill(fill)
    cell.border = border
    cell.font = _font(data=data, bold=bold, size=size, color=color)
    cell.alignment = Alignment(vertical="top", wrap_text=wrap)
    if number_format:
        cell.number_format = number_format


def _label(ws: Worksheet, row: int, col: int, text: str, *, color: str = INK) -> None:
    ws.cell(row, col, text).font = _font(bold=True, color=color)


def _title(
    ws: Worksheet, title: str, layout: Layout | None = None, hint: str | None = None
) -> None:
    """Rad 1 tittel, rad 2 kontekst (formel), rad 3 hjelpetekst (rad 2 uten kontekst)."""
    ws["A1"] = title
    ws["A1"].font = _font(bold=True, size=16)
    if layout is not None:
        ws["A2"] = _context_formula(layout)
        ws["A2"].font = _font(color=INK_SECONDARY)
    if hint:
        cell = ws["A3"] if layout is not None else ws["A2"]
        cell.value = hint
        cell.font = _font(italic=True, color=INK_MUTED, size=10)


def _protect(ws: Worksheet) -> None:
    """Beskytt formler uten passord. Kolonnebredde og radhøyde kan fortsatt endres."""
    ws.protection.sheet = True
    ws.protection.formatColumns = False
    ws.protection.formatRows = False
    ws.protection.formatCells = False


def _print_setup(ws: Worksheet, *, title_rows: str | None = None) -> None:
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    if title_rows:
        ws.print_title_rows = title_rows
    for part, text in (
        (ws.oddFooter.left, "&A"),
        (ws.oddFooter.center, "&F"),
        (ws.oddFooter.right, "Side &P av &N"),
    ):
        part.text = text
        part.size = 8
        part.color = INK_MUTED


_THRESHOLDS = (
    (">=7", None, SCORE_HIGH),
    (">=4", "<7", SCORE_MID),
    ("<4", None, SCORE_LOW),
)


def _score_rules(
    ws: Worksheet, rng: str, anchor: str, row_cells: str | None = None
) -> None:
    """Poengfarge på teksten (≥7 høy, ≥4 middels, <4 lav), som i appen.

    Med `row_cells` får høyeste poeng i raden tonet bakgrunn og fet skrift
    (score-best). Hver terskel har egen beste-variant først, fordi ikke alle
    regneark kombinerer flere sanne regler.
    """
    best = f"COUNT({row_cells})>1,{anchor}=MAX({row_cells})" if row_cells else None
    rules = []
    for lo, hi, color in _THRESHOLDS:
        cond = f"ISNUMBER({anchor}),{anchor}{lo}" + (f",{anchor}{hi}" if hi else "")
        if best:
            rules.append(
                (
                    f"AND({cond},{best})",
                    Font(color=color, bold=True),
                    _fill(SCORE_HIGH_BG),
                )
            )
        rules.append((f"AND({cond})", Font(color=color), None))
    for expr, font, fill in rules:
        ws.conditional_formatting.add(
            rng, FormulaRule(formula=[expr], font=font, fill=fill, stopIfTrue=True)
        )


def _warn_rule(ws: Worksheet, rng: str, expr: str) -> None:
    fg, bg = WARN
    ws.conditional_formatting.add(
        rng, FormulaRule(formula=[expr], font=Font(color=fg, bold=True), fill=_fill(bg))
    )


def _weight_bars(ws: Worksheet, rng: str) -> None:
    """Vektstolper i teal – vektlinjen gjort målbar."""
    ws.conditional_formatting.add(
        rng,
        DataBarRule(
            start_type="num",
            start_value=0,
            end_type="max",
            color=VEKT_BAR,
            showValue=True,
        ),
    )


def _decimal_validation(
    ws: Worksheet, rng: str, low: float, high: float | None, message: str
) -> None:
    if high is None:
        dv = DataValidation(
            type="decimal", operator="greaterThanOrEqual", formula1=str(low)
        )
    else:
        dv = DataValidation(
            type="decimal", operator="between", formula1=str(low), formula2=str(high)
        )
    dv.allow_blank = True
    dv.error = message
    dv.errorTitle = "Ugyldig verdi"
    dv.showErrorMessage = True
    ws.add_data_validation(dv)
    for part in rng.split():
        dv.add(part)


# ── Navngitte områder ──


def _define_names(wb: Workbook, layout: Layout) -> None:
    names = {
        "LevNavn": _rng(ARK_OPPSETT, 1, layout.lev_row(0), layout.lev_last),
        "LevPris": _rng(ARK_OPPSETT, 2, layout.lev_row(0), layout.lev_last),
        "LevPrispoeng": _rng(ARK_OPPSETT, 3, layout.lev_row(0), layout.lev_last),
        "LavestePris": f"'{ARK_OPPSETT}'!$B${layout.pb_row}",
        "KritNavn": _rng(ARK_KRITERIER, 1, layout.krit_row(0), layout.krit_last),
        "KritType": _rng(ARK_KRITERIER, 2, layout.krit_row(0), layout.krit_last),
        "KritVekt": _rng(ARK_KRITERIER, 3, layout.krit_row(0), layout.krit_last),
    }
    for name, ref in names.items():
        wb.defined_names[name] = DefinedName(name, attr_text=ref)


# ── Ark: Oppsett ──


def _build_oppsett(wb: Workbook, layout: Layout) -> None:
    ws = wb.create_sheet(ARK_OPPSETT)
    _title(
        ws,
        "Evalueringsark – poengmodell",
        hint="Hvite celler fylles inn. Grå celler beregnes. Se arket Metode for fremgangsmåte.",
    )

    for k, label in enumerate(("Anskaffelse", "Referanse", "Evaluator", "Dato")):
        row = layout.INFO_FIRST + k
        _label(ws, row, 1, label)
        is_date = label == "Dato"
        _style_input(
            ws.cell(row, 2),
            border=B_BOX,
            data=is_date,
            number_format=FMT_DATE if is_date else None,
            align="left",
        )
    date_dv = DataValidation(type="date", operator="greaterThan", formula1="1")
    date_dv.allow_blank = True
    date_dv.error = "Skriv en dato, f.eks. 28.11.2026."
    date_dv.errorTitle = "Ugyldig dato"
    ws.add_data_validation(date_dv)
    date_dv.add(f"B{layout.INFO_FIRST + 3}")

    for c, label in enumerate(
        ("Leverandør", "Tilbudt pris (NOK)", "Prispoeng"), start=1
    ):
        _style_header(
            ws.cell(layout.LEV_HEADER, c, label), align="left" if c == 1 else "right"
        )

    for i in range(layout.leverandorer):
        row = layout.lev_row(i)
        _style_input(ws.cell(row, 1), border=B_SPINE, bold=True)
        _style_input(ws.cell(row, 2), data=True, number_format=FMT_NOK)
        price, valid = f"B{row}", f"D{row}"
        # Hjelpekolonne (skjult): pris som teller, dvs. leverandør med navn og pris > 0.
        _style_calc(
            ws.cell(row, 4, f'=IF(AND(A{row}<>"",N({price})>0),{price},"")'),
            data=True,
            number_format=FMT_NOK,
        )
        cell = ws.cell(
            row,
            3,
            f'=IF({valid}="","",IFERROR(MAX(0,MIN(10,10-10*({valid}-LavestePris)/LavestePris)),""))',
        )
        _style_calc(cell, data=True, number_format="0.00")

    _label(ws, layout.pb_row, 1, "Laveste pris (Pb)")
    prices = f"B{layout.lev_row(0)}:B{layout.lev_last}"
    valid_prices = f"D{layout.lev_row(0)}:D{layout.lev_last}"
    pb = ws.cell(layout.pb_row, 2, f'=IFERROR(SMALL({valid_prices},1),"")')
    _style_calc(pb, data=True, number_format=FMT_NOK, bold=True, border=B_TOTAL)

    _decimal_validation(
        ws, prices, 0, None, "Pris må være et tall større enn eller lik 0."
    )

    lf = layout.lev_row(0)
    _warn_rule(ws, f"A{lf}:A{layout.lev_last}", f'AND(A{lf}="",B{lf}<>"")')
    _score_rules(ws, f"C{lf}:C{layout.lev_last}", f"C{lf}")

    ws.column_dimensions["A"].width = 34
    ws.column_dimensions["B"].width = 22
    ws.column_dimensions["C"].width = 12
    ws.column_dimensions["D"].hidden = True
    ws.freeze_panes = ws.cell(layout.LEV_HEADER + 1, 1)
    ws.sheet_properties.tabColor = WIRE_STRONG
    _print_setup(ws)
    _protect(ws)


# ── Ark: Kriterier ──


def _build_kriterier(
    wb: Workbook, layout: Layout, eval_sheet: str = ARK_EVALUERING
) -> None:
    ws = wb.create_sheet(ARK_KRITERIER)
    _title(
        ws,
        "Tildelingskriterier",
        layout,
        "Kriterievektene skal summere til 100. Underkriteriene legges inn i arket Evaluering.",
    )

    headers = ("Kriterium", "Type", "Vekt (%)", "Sum undervekt", "Kontroll")
    for c, label in enumerate(headers, start=1):
        _style_header(
            ws.cell(layout.KRIT_HEADER, c, label),
            align="right" if c in (3, 4) else "left",
        )
    ws.cell(layout.KRIT_HEADER, 5).alignment = Alignment(vertical="bottom", indent=1)

    ea = _rng(eval_sheet, 1, layout.eval_first, layout.eval_last)
    ec = _rng(eval_sheet, 3, layout.eval_first, layout.eval_last)

    for j in range(layout.kriterier):
        r = layout.krit_row(j)
        _style_input(ws.cell(r, 1), border=B_SPINE, bold=True)
        _style_input(ws.cell(r, 2))
        _style_input(ws.cell(r, 3), data=True, number_format="0.0")
        name, typ, vekt, subsum = f"A{r}", f"B{r}", f"C{r}", f"D{r}"
        _style_calc(
            ws.cell(
                r,
                4,
                f'=IF(OR({name}="",{typ}="{TYPE_PRIS}"),"",SUMPRODUCT(--({ea}={name}),{ec}))',
            ),
            data=True,
            number_format="0.0",
        )
        kontroll = (
            f'=IF({name}="",IF(N({vekt})>0,"Mangler navn",""),'
            f'IF(SUMPRODUCT(--(KritNavn={name}))>1,"Navnet er brukt flere ganger",'
            f'IF({typ}="","Velg type",'
            f'IF(N({vekt})<=0,"Mangler vekt",'
            f'IF({typ}="{TYPE_PRIS}",'
            f'IF(SUMPRODUCT(--({ea}={name}))>0,"Pris skal ikke ha rader i Evaluering","OK – prispoeng fra Oppsett"),'
            f'IF(SUMPRODUCT(--({ea}={name}))=0,"Mangler rader i Evaluering",'
            f'IF(ROUND({subsum},6)=100,"OK",'
            f'"Undervekter summerer til "&ROUND({subsum},2)&" (skal være 100)")))))))'
        )
        _style_calc(ws.cell(r, 5, kontroll), color=INK_MUTED)
        ws.cell(r, 5).alignment = Alignment(vertical="top", indent=1)

    s = layout.krit_sum_row
    first, last = layout.krit_row(0), layout.krit_last
    _label(ws, s, 1, "Sum")
    _style_calc(
        ws.cell(s, 3, f"=SUM(C{first}:C{last})"),
        data=True,
        number_format="0.0",
        bold=True,
        border=B_TOTAL,
        fill=CANVAS,
    )
    _style_calc(
        ws.cell(
            s,
            5,
            f'=IF(ROUND(C{s},6)=100,"OK","Kriterievektene summerer til "&ROUND(C{s},2)&" (skal være 100)")',
        ),
        bold=True,
        border=B_TOTAL,
        fill=CANVAS,
    )
    ws.cell(s, 5).alignment = Alignment(indent=1)
    for c in (2, 4):
        _style_calc(ws.cell(s, c), border=B_TOTAL, fill=CANVAS)
    ws.cell(s, 1).border = B_TOTAL

    dv = DataValidation(
        type="list", formula1=f'"{TYPE_KVALITET},{TYPE_PRIS}"', allow_blank=True
    )
    dv.error = f"Velg {TYPE_KVALITET} eller {TYPE_PRIS}."
    dv.errorTitle = "Ugyldig type"
    ws.add_data_validation(dv)
    dv.add(f"B{first}:B{last}")
    _decimal_validation(
        ws, f"C{first}:C{last}", 0, 100, "Vekt må være mellom 0 og 100."
    )

    _warn_rule(ws, f"E{first}:E{s}", f'AND(E{first}<>"",LEFT(E{first},2)<>"OK")')
    _weight_bars(ws, f"C{first}:C{last}")

    for letter, width in zip("ABCDE", (36, 12, 14, 16, 44)):
        ws.column_dimensions[letter].width = width
    ws.freeze_panes = ws.cell(layout.KRIT_HEADER + 1, 1)
    ws.sheet_properties.tabColor = WIRE_STRONG
    _print_setup(ws, title_rows=f"1:{layout.KRIT_HEADER}")
    _protect(ws)


# ── Ark: Evaluering (én per evaluator) ──


def build_evaluering_sheet(
    wb: Workbook, layout: Layout, sheet_name: str = ARK_EVALUERING
) -> Worksheet:
    """Bygg ett evalueringsark. Tatt ut som egen funksjon for flere evaluatorer senere."""
    ws = wb.create_sheet(sheet_name)
    _title(ws, sheet_name, layout)

    first, last = layout.eval_first, layout.eval_last
    h, sh = layout.EVAL_HEADER, layout.eval_sub_header
    a_rng = f"$A${first}:$A${last}"
    c_rng = f"$C${first}:$C${last}"
    last_col = get_column_letter(layout.eval_note_col(layout.leverandorer - 1))

    # Faste kolonner (topptekst over to rader)
    for c, label in enumerate(
        ("Kriterium", "Underkriterium", "Vekt (%)", "Andel (%)"),
        start=1,
    ):
        ws.merge_cells(start_row=h, start_column=c, end_row=sh, end_column=c)
        _style_header(ws.cell(h, c, label), align="left" if c <= 2 else "right")
        _style_header(ws.cell(sh, c))

    # Leverandørblokker: navn over Poeng + Begrunnelse, skilt med sterkere linje
    for i in range(layout.leverandorer):
        sc, nc = layout.eval_score_col(i), layout.eval_note_col(i)
        ws.merge_cells(start_row=h, start_column=sc, end_row=h, end_column=nc)
        _style_header(
            ws.cell(h, sc, _lev_header_formula(layout, i)), border=B_HEAD_BLOCK
        )
        _style_header(ws.cell(h, nc))
        _style_header(ws.cell(sh, sc, "Poeng"), align="center", border=B_HEAD_BLOCK)
        _style_header(ws.cell(sh, nc, "Begrunnelse"))
        ws.column_dimensions[get_column_letter(sc)].width = 8
        ws.column_dimensions[get_column_letter(nc)].width = 40

    score_cols = [
        get_column_letter(layout.eval_score_col(i)) for i in range(layout.leverandorer)
    ]

    for r in range(layout.rader):
        row = layout.eval_row(r)
        _style_input(ws.cell(row, 1), wrap=True, border=B_SPINE, bold=True)
        _style_input(ws.cell(row, 2), wrap=True)
        _style_input(ws.cell(row, 3), data=True, number_format="0.0")
        andel = (
            f'=IF(OR(A{row}="",N(C{row})=0),"",'
            f'IF(SUMPRODUCT(--(KritNavn=A{row}))=0,"",'
            f"IFERROR(SUMPRODUCT(--(KritNavn=A{row}),KritVekt)*C{row}"
            f"/SUMPRODUCT(--({a_rng}=A{row}),{c_rng})"
            f'/SUMPRODUCT(--(KritNavn<>""),KritVekt)*100,"")))'
        )
        _style_calc(ws.cell(row, 4, andel), data=True, number_format=FMT_PCT)
        for i in range(layout.leverandorer):
            _style_input(
                ws.cell(row, layout.eval_score_col(i)),
                data=True,
                border=B_BLOCK,
                align="center",
            )
            _style_input(ws.cell(row, layout.eval_note_col(i)), wrap=True)
        # Plass til begrunnelser som tåler innsyn og klage
        ws.row_dimensions[row].height = 45

    # Fremdrift: telles kun for rader med kriterium og leverandører med navn.
    total = f'COUNTIF({a_rng},"<>")*COUNTIF(LevNavn,"<>")'
    filled_scores = "+".join(
        f'({_lev_name_ref(layout, i)}<>"")*COUNTIFS({a_rng},"<>",'
        f'${score_cols[i]}${first}:${score_cols[i]}${last},"<>")'
        for i in range(layout.leverandorer)
    )
    filled_notes = "+".join(
        f'({_lev_name_ref(layout, i)}<>"")*COUNTIFS({a_rng},"<>",'
        f"${get_column_letter(layout.eval_note_col(i))}${first}:"
        f'${get_column_letter(layout.eval_note_col(i))}${last},"?*")'
        for i in range(layout.leverandorer)
    )
    st = layout.EVAL_STATUS
    _label(ws, st, 1, "Fremdrift", color=VEKT)
    ws.cell(
        st,
        2,
        f'=({filled_scores})&" av "&{total}&" poeng · "&({filled_notes})&" av "&{total}&" begrunnelser"',
    ).font = _font(color=VEKT)

    # Validering
    krit_dv = DataValidation(type="list", formula1="=KritNavn", allow_blank=True)
    krit_dv.error = "Velg et kriterium fra arket Kriterier."
    krit_dv.errorTitle = "Ukjent kriterium"
    ws.add_data_validation(krit_dv)
    krit_dv.add(f"A{first}:A{last}")
    _decimal_validation(
        ws, f"C{first}:C{last}", 0, 100, "Vekt må være mellom 0 og 100."
    )
    score_rng = " ".join(f"{c}{first}:{c}{last}" for c in score_cols)
    _decimal_validation(ws, score_rng, 0, 10, "Poeng må være mellom 0 og 10.")

    # Formatering. Rekkefølgen er prioritet: tidligere regel vinner ved konflikt.
    _warn_rule(
        ws,
        f"A{first}:A{last}",
        f'AND(A{first}<>"",SUMPRODUCT(--(KritNavn=A{first}))=0)',
    )
    if layout.rader > 1:
        nxt = first + 1
        # Gjentatt kriterienavn dempes, så rader leses som gruppe → underkriterier
        ws.conditional_formatting.add(
            f"A{nxt}:A{last}",
            FormulaRule(
                formula=[f'AND($A{nxt}<>"",$A{nxt}=$A{first})'],
                font=Font(color=INK_GHOST, bold=False),
            ),
        )
        # Ny gruppe får sterkere linje over
        ws.conditional_formatting.add(
            f"A{nxt}:{last_col}{last}",
            FormulaRule(
                formula=[f'AND($A{nxt}<>"",$A{nxt}<>$A{first})'],
                border=Border(top=_WIRE_STRONG),
            ),
        )
    row_cells = ",".join(f"${c}{first}" for c in score_cols)
    _score_rules(ws, score_rng, f"{score_cols[0]}{first}", row_cells)
    _weight_bars(ws, f"D{first}:D{last}")

    for letter, width in zip("ABCD", (26, 34, 11, 13)):
        ws.column_dimensions[letter].width = width
    ws.row_dimensions[h].height = 30
    ws.freeze_panes = ws.cell(first, layout.EVAL_FIRST_SCORE_COL)
    ws.sheet_properties.tabColor = WIRE_STRONG
    _print_setup(ws, title_rows=f"1:{sh}")
    _protect(ws)
    return ws


# ── Ark: Vurdering ──


def _build_vurdering(wb: Workbook, layout: Layout) -> None:
    ws = wb.create_sheet(ARK_VURDERING)
    _title(
        ws,
        "Vurdering per kriterium",
        layout,
        "Overordnet vurdering per leverandør, og samlet vurdering på tvers "
        "(grunnlag for protokoll og meddelelsesbrev).",
    )
    h = layout.VURD_HEADER
    _style_header(ws.cell(h, 1, "Kriterium"))
    for i in range(layout.leverandorer):
        sc, tc = layout.vurd_score_col(i), layout.vurd_lev_col(i)
        ws.merge_cells(start_row=h, start_column=sc, end_row=h, end_column=tc)
        _style_header(
            ws.cell(h, sc, _lev_header_formula(layout, i)), border=B_HEAD_BLOCK
        )
        _style_header(ws.cell(h, tc))
        ws.column_dimensions[get_column_letter(sc)].width = 6
        ws.column_dimensions[get_column_letter(tc)].width = 40
    samlet = layout.vurd_samlet_col
    _style_header(ws.cell(h, samlet, "Samlet vurdering"), border=B_HEAD_BLOCK)
    ws.column_dimensions[get_column_letter(samlet)].width = 60

    first = layout.vurd_row(0)
    for j in range(layout.kriterier):
        r = layout.vurd_row(j)
        ref = f"'{ARK_KRITERIER}'!$A${layout.krit_row(j)}"
        _style_calc(
            ws.cell(r, 1, f'=IF({ref}="","",{ref})'),
            bold=True,
            border=B_SPINE,
            wrap=True,
        )
        for i in range(layout.leverandorer):
            res = f"'{ARK_RESULTAT}'!${get_column_letter(layout.res_lev_col(i))}${layout.res_row(j)}"
            # Kriteriescoren står ved teksten, så vurderingen skrives med tallet i sikte
            _style_calc(
                ws.cell(r, layout.vurd_score_col(i), f'=IF({res}="","",{res})'),
                data=True,
                number_format=FMT_SCORE,
                border=B_BLOCK,
            )
            _style_input(ws.cell(r, layout.vurd_lev_col(i)), wrap=True)
        _style_input(ws.cell(r, samlet), wrap=True, border=B_BLOCK)
        ws.row_dimensions[r].height = 60

    last = layout.vurd_row(layout.kriterier - 1)
    sc0 = get_column_letter(layout.vurd_score_col(0))
    score_rng = " ".join(
        f"{get_column_letter(layout.vurd_score_col(i))}{first}:"
        f"{get_column_letter(layout.vurd_score_col(i))}{last}"
        for i in range(layout.leverandorer)
    )
    _score_rules(ws, score_rng, f"{sc0}{first}")

    ws.column_dimensions["A"].width = 28
    ws.freeze_panes = ws.cell(h + 1, 2)
    ws.sheet_properties.tabColor = WIRE_STRONG
    _print_setup(ws, title_rows=f"1:{h}")
    _protect(ws)


# ── Ark: Resultat ──


def _build_resultat(
    wb: Workbook, layout: Layout, eval_sheet: str = ARK_EVALUERING
) -> None:
    ws = wb.create_sheet(ARK_RESULTAT)
    _title(
        ws,
        "Resultat",
        layout,
        "Beregnes automatisk fra Oppsett, Kriterier og Evaluering.",
    )

    h = layout.RES_HEADER
    for c, label in enumerate(("Kriterium", "Type", "Vekt (%)"), start=1):
        _style_header(ws.cell(h, c, label), align="right" if c == 3 else "left")
    lev_cols = [layout.res_lev_col(i) for i in range(layout.leverandorer)]
    for i, c in enumerate(lev_cols):
        _style_header(ws.cell(h, c, _lev_header_formula(layout, i)), align="right")
        ws.column_dimensions[get_column_letter(c)].width = 14

    ea = _rng(eval_sheet, 1, layout.eval_first, layout.eval_last)
    ec = _rng(eval_sheet, 3, layout.eval_first, layout.eval_last)
    first, last = layout.res_row(0), layout.res_last

    for j in range(layout.kriterier):
        r = layout.res_row(j)
        kr = layout.krit_row(j)
        ref = f"'{ARK_KRITERIER}'!$A${kr}"
        _style_calc(ws.cell(r, 1, f'=IF({ref}="","",{ref})'), bold=True, border=B_SPINE)
        _style_calc(
            ws.cell(r, 2, f'=IF($A{r}="","",\'{ARK_KRITERIER}\'!$B${kr}&"")'),
            color=INK_MUTED,
        )
        _style_calc(
            ws.cell(r, 3, f'=IF($A{r}="","",N(\'{ARK_KRITERIER}\'!$C${kr}))'),
            data=True,
            number_format="0.0",
        )
        for i, c in enumerate(lev_cols):
            es = _rng(
                eval_sheet,
                layout.eval_score_col(i),
                layout.eval_first,
                layout.eval_last,
            )
            name = _lev_name_ref(layout, i)
            prispoeng = f"'{ARK_OPPSETT}'!$C${layout.lev_row(i)}"
            formula = (
                f'=IF(OR($A{r}="",{name}=""),"",'
                f'IF($B{r}="{TYPE_PRIS}",{prispoeng},'
                f'IFERROR(SUMPRODUCT(--({ea}=$A{r}),{ec},{es})/SUMPRODUCT(--({ea}=$A{r}),{ec}),"")))'
            )
            _style_calc(ws.cell(r, c, formula), data=True, number_format=FMT_SCORE)

    t, rk = layout.res_total_row, layout.res_rank_row
    lc_first, lc_last = get_column_letter(lev_cols[0]), get_column_letter(lev_cols[-1])
    totals = f"${lc_first}${t}:${lc_last}${t}"
    for c in range(1, 4):
        _style_calc(ws.cell(t, c), border=B_TOTAL, fill=CANVAS)
    ws.cell(t, 1).value = "Totalscore"
    ws.cell(t, 1).font = _font(bold=True)
    _label(ws, rk, 1, "Rangering")
    for i, c in enumerate(lev_cols):
        L = get_column_letter(c)
        name = _lev_name_ref(layout, i)
        _style_calc(
            ws.cell(
                t,
                c,
                f'=IF({name}="","",IFERROR(SUMPRODUCT($C${first}:$C${last},{L}${first}:{L}${last})'
                f'/SUM($C${first}:$C${last}),""))',
            ),
            data=True,
            number_format="0.00",
            bold=True,
            border=B_TOTAL,
            fill=CANVAS,
        )
        _style_calc(
            ws.cell(rk, c, f'=IF({L}{t}="","",RANK({L}{t},{totals}))'),
            data=True,
            bold=True,
            fill=INPUT_BG,
        )
        ws.cell(rk, c).alignment = Alignment(horizontal="right")

    # Konklusjon øverst: det man kommer til arket for
    s = layout.res_summary_first
    headers = f"${lc_first}${h}:${lc_last}${h}"
    krit_kontroll = f"'{ARK_KRITERIER}'!$E${layout.krit_row(0)}:$E${layout.krit_last}"
    krit_sum = f"'{ARK_KRITERIER}'!$E${layout.krit_sum_row}"
    all_scores = ",".join(
        _rng(eval_sheet, layout.eval_score_col(i), layout.eval_first, layout.eval_last)
        for i in range(layout.leverandorer)
    )
    vinner = (
        f'=IF(OR(COUNT({all_scores})=0,COUNT({totals})=0),"",'
        f'IF(COUNTIF({totals},MAX({totals}))>1,"Delt førsteplass – se rangering",'
        f'IFERROR(INDEX({headers},MATCH(MAX({totals}),{totals},0)),"")))'
    )
    kontroller = (
        f'=IF(AND(COUNTIF({krit_kontroll},"?*")=COUNTIF({krit_kontroll},"OK*"),'
        f'LEFT({krit_sum},2)="OK"),"OK","Se arket Kriterier")'
    )
    summary = (
        ("Vinner", vinner, {"size": 16, "color": VEKT}),
        (
            "Margin til nr. 2",
            f'=IFERROR(LARGE({totals},1)-LARGE({totals},2),"")',
            {"data": True},
        ),
        ("Fremdrift", f"='{eval_sheet}'!$B${layout.EVAL_STATUS}", {}),
        ("Kontroller", kontroller, {}),
    )
    for k, (label, formula, style) in enumerate(summary):
        _label(ws, s + k, 1, label, color=INK_SECONDARY)
        cell = ws.cell(s + k, 2, formula)
        cell.font = _font(bold=True, **style)
        cell.number_format = "0.00"
        cell.alignment = Alignment(horizontal="left", vertical="center")
    ws.row_dimensions[s].height = 24
    kontroll_cell = f"B{s + 3}"
    _warn_rule(ws, kontroll_cell, f'AND({kontroll_cell}<>"",{kontroll_cell}<>"OK")')

    # Poeng: farge på teksten, beste i raden tonet
    score_rng = f"{lc_first}{first}:{lc_last}{t}"
    anchor = f"{lc_first}{first}"
    _score_rules(ws, score_rng, anchor, f"${lc_first}{first}:${lc_last}{first}")
    ws.conditional_formatting.add(
        f"{lc_first}{rk}:{lc_last}{rk}",
        FormulaRule(
            formula=[f"{lc_first}{rk}=1"],
            font=Font(color=VEKT, bold=True),
            fill=_fill(VEKT_BG),
        ),
    )
    _weight_bars(ws, f"C{first}:C{last}")

    ws.column_dimensions["A"].width = 32
    ws.column_dimensions["B"].width = 12
    ws.column_dimensions["C"].width = 14
    ws.freeze_panes = ws.cell(h + 1, layout.RES_FIRST_LEV_COL)
    ws.sheet_properties.tabColor = VEKT
    _print_setup(ws)
    _protect(ws)


# ── Ark: Metode ──

METODE_TEKST: tuple[tuple[str, str], ...] = (
    ("h", "Slik bruker du arket"),
    (
        "p",
        "1. Oppsett: fyll inn anskaffelse, evaluator og leverandører med tilbudt pris.",
    ),
    (
        "p",
        f"2. Kriterier: legg inn tildelingskriteriene med type ({TYPE_KVALITET}/{TYPE_PRIS}) og vekt. Vektene skal summere til 100.",
    ),
    (
        "p",
        "3. Evaluering: én rad per underkriterium. Et kriterium uten underkriterier får én rad med vekt 100. Gi poeng 0–10 og skriv begrunnelse.",
    ),
    (
        "p",
        f"   Kriterier av typen {TYPE_PRIS} skal ikke ha rader i Evaluering; prispoengene beregnes fra tilbudt pris.",
    ),
    (
        "p",
        "4. Vurdering: skriv overordnet vurdering per leverandør og samlet vurdering per kriterium. Kriteriescoren står ved hver tekst.",
    ),
    ("p", "5. Resultat: beregnes automatisk. Sjekk at Kontroller viser OK."),
    ("h", "Beregninger"),
    (
        "p",
        "Prispoeng = 10 − 10 · (Pe − Pb) / Pb, begrenset til 0–10. Pe er tilbudt pris, Pb er laveste pris større enn 0.",
    ),
    (
        "p",
        "Kriteriescore = vektet snitt av underkriteriene. Undervektene normaliseres, så de vektes innbyrdes selv om summen avviker fra 100.",
    ),
    ("p", "Totalscore = Σ(kriteriescore · kriterievekt) / Σ kriterievekter."),
    (
        "p",
        "Tomme poengceller teller som 0. Ved lik totalscore får leverandørene samme rangering.",
    ),
    ("p", "Andel av total viser hvor mye hvert underkriterium utgjør av totalscoren."),
    ("h", "Lesehjelp"),
    ("p", "Hvite celler fylles inn. Grå celler beregnes og er låst."),
    (
        "p",
        "Teal kant og stolper viser vekt. Gjentatt kriterienavn er dempet, så underkriteriene leses som én gruppe.",
    ),
    (
        "p",
        "Poengtall farges grønt (≥ 7), oliven (4–7) eller brunt (< 4). Høyeste poeng i hver rad har tonet bakgrunn.",
    ),
    ("p", "Gul markering betyr at noe må rettes."),
    ("h", "Utskrift og beskyttelse"),
    (
        "p",
        "Hver side viser anskaffelse, referanse og evaluator øverst, og arknavn og sidetall nederst.",
    ),
    (
        "p",
        "Arkene er beskyttet uten passord for å hindre at formler overskrives. Kan oppheves under Se gjennom → Opphev arkbeskyttelse.",
    ),
)


def _build_metode(wb: Workbook) -> None:
    ws = wb.create_sheet(ARK_METODE)
    _title(ws, "Metode")
    row = 2
    for kind, text in METODE_TEKST:
        if kind == "h":
            row += 1
            ws.cell(row, 1, text).font = _font(bold=True, size=12, color=VEKT)
        else:
            cell = ws.cell(row, 1, text)
            cell.font = _font()
            cell.alignment = Alignment(wrap_text=True, vertical="top")
        row += 1
    ws.column_dimensions["A"].width = 120
    _print_setup(ws)
    _protect(ws)


# ── Offentlig API ──


def build_workbook(layout: Layout | None = None) -> Workbook:
    """Lag en blank evalueringsmal (poengmodell)."""
    layout = layout or Layout()
    wb = Workbook()
    wb.remove(wb.active)
    _build_oppsett(wb, layout)
    _build_kriterier(wb, layout, ARK_EVALUERING)
    build_evaluering_sheet(wb, layout, ARK_EVALUERING)
    _build_vurdering(wb, layout)
    _build_resultat(wb, layout, ARK_EVALUERING)
    _build_metode(wb)
    _define_names(wb, layout)
    wb.active = 0
    return wb
