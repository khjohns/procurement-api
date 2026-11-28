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
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

from openpyxl import Workbook
from openpyxl.formatting.rule import FormulaRule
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

# ── Farger (Analysebordet, se src/frontend/src/app.css) ──

INK = "1E2530"
INK_MUTED = "6B6660"
HEADER_BG = "1E2530"
HEADER_FG = "EDEAE4"
INPUT_BG = "FFFFFF"
CALC_BG = "F4F2EE"
SECTION_BG = "EBF2F5"
VEKT = "2B6B7F"
WIRE = "CCC8BF"
SCORE_HIGH = ("3D7A5A", "EDF5F0")
SCORE_MID = ("6B7A5A", "F1F3EC")
SCORE_LOW = ("8B5A3D", "FDF5F0")
WARN = ("8B6914", "FDF6E8")

_SIDE = Side(style="thin", color=WIRE)
_BORDER = Border(left=_SIDE, right=_SIDE, top=_SIDE, bottom=_SIDE)
_UNLOCKED = Protection(locked=False)

FMT_SCORE = "0.0"
FMT_PCT = "0.0"
FMT_NOK = "#,##0"


def _fill(color: str) -> PatternFill:
    return PatternFill("solid", start_color=color, end_color=color)


@dataclass(frozen=True)
class Layout:
    """Plassering av rader og kolonner. Brukes av byggeren og av testene."""

    leverandorer: int = 5
    kriterier: int = 8
    rader: int = 40

    MAX_LEVERANDORER: ClassVar[int] = 20
    MAX_KRITERIER: ClassVar[int] = 30
    MAX_RADER: ClassVar[int] = 300

    # Oppsett
    INFO_FIRST: ClassVar[int] = 4  # Anskaffelse, Referanse, Evaluator, Dato
    LEV_HEADER: ClassVar[int] = 10
    # Kriterier
    KRIT_HEADER: ClassVar[int] = 4
    # Evaluering
    EVAL_STATUS: ClassVar[int] = 2
    EVAL_HEADER: ClassVar[int] = 4
    EVAL_FIRST_SCORE_COL: ClassVar[int] = 6  # F
    # Vurdering / Resultat
    VURD_HEADER: ClassVar[int] = 4
    RES_HEADER: ClassVar[int] = 4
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

    def vurd_lev_col(self, i: int) -> int:
        return 2 + i

    @property
    def vurd_samlet_col(self) -> int:
        return self.vurd_lev_col(self.leverandorer)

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
        return self.res_last + 4


# ── Små hjelpere ──


def _abs(col: int, row: int) -> str:
    return f"${get_column_letter(col)}${row}"


def _rng(sheet: str, col: int, first: int, last: int) -> str:
    c = get_column_letter(col)
    return f"'{sheet}'!${c}${first}:${c}${last}"


def _lev_name_ref(layout: Layout, i: int) -> str:
    return f"'{ARK_OPPSETT}'!$A${layout.lev_row(i)}"


def _lev_header_formula(layout: Layout, i: int) -> str:
    ref = _lev_name_ref(layout, i)
    return f'=IF({ref}="","Leverandør {i + 1}",{ref})'


def _style_header(cell, *, align: str = "left") -> None:
    cell.font = Font(bold=True, color=HEADER_FG)
    cell.fill = _fill(HEADER_BG)
    cell.alignment = Alignment(horizontal=align, vertical="center", wrap_text=True)
    cell.border = _BORDER


def _style_input(cell, *, number_format: str | None = None, wrap: bool = False) -> None:
    cell.fill = _fill(INPUT_BG)
    cell.border = _BORDER
    cell.protection = _UNLOCKED
    cell.alignment = Alignment(vertical="top", wrap_text=wrap)
    if number_format:
        cell.number_format = number_format


def _style_calc(cell, *, number_format: str | None = None, bold: bool = False) -> None:
    cell.fill = _fill(CALC_BG)
    cell.border = _BORDER
    cell.font = Font(bold=bold, color=INK)
    cell.alignment = Alignment(vertical="top")
    if number_format:
        cell.number_format = number_format


def _title(ws: Worksheet, title: str, subtitle: str) -> None:
    ws["A1"] = title
    ws["A1"].font = Font(bold=True, size=16, color=INK)
    ws["A2"] = subtitle
    ws["A2"].font = Font(italic=True, color=INK_MUTED)


def _protect(ws: Worksheet) -> None:
    """Beskytt formler uten passord. Kolonnebredde og radhøyde kan fortsatt endres."""
    ws.protection.sheet = True
    ws.protection.formatColumns = False
    ws.protection.formatRows = False
    ws.protection.formatCells = False


def _print_setup(ws: Worksheet) -> None:
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True


def _score_colors(ws: Worksheet, rng: str, top_left: str) -> None:
    """Fargeterskler fra designsystemet: ≥7 høy, ≥4 middels, <4 lav."""
    for expr, (fg, bg) in (
        (f"AND(ISNUMBER({top_left}),{top_left}>=7)", SCORE_HIGH),
        (f"AND(ISNUMBER({top_left}),{top_left}>=4,{top_left}<7)", SCORE_MID),
        (f"AND(ISNUMBER({top_left}),{top_left}<4)", SCORE_LOW),
    ):
        ws.conditional_formatting.add(
            rng,
            FormulaRule(formula=[expr], font=Font(color=fg, bold=True), fill=_fill(bg)),
        )


def _warn_rule(ws: Worksheet, rng: str, expr: str) -> None:
    fg, bg = WARN
    ws.conditional_formatting.add(
        rng, FormulaRule(formula=[expr], font=Font(color=fg, bold=True), fill=_fill(bg))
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
        "Hvite celler fylles inn. Grå celler beregnes.",
    )

    for k, label in enumerate(("Anskaffelse", "Referanse", "Evaluator", "Dato")):
        row = layout.INFO_FIRST + k
        ws.cell(row, 1, label).font = Font(bold=True)
        _style_input(ws.cell(row, 2))

    for c, label in enumerate(
        ("Leverandør", "Tilbudt pris (NOK)", "Prispoeng"), start=1
    ):
        _style_header(
            ws.cell(layout.LEV_HEADER, c, label), align="left" if c == 1 else "right"
        )

    for i in range(layout.leverandorer):
        row = layout.lev_row(i)
        _style_input(ws.cell(row, 1))
        _style_input(ws.cell(row, 2), number_format=FMT_NOK)
        price, valid = f"B{row}", f"D{row}"
        # Hjelpekolonne (skjult): pris som teller, dvs. leverandør med navn og pris > 0.
        _style_calc(
            ws.cell(row, 4, f'=IF(AND(A{row}<>"",N({price})>0),{price},"")'),
            number_format=FMT_NOK,
        )
        cell = ws.cell(
            row,
            3,
            f'=IF({valid}="","",IFERROR(MAX(0,MIN(10,10-10*({valid}-LavestePris)/LavestePris)),""))',
        )
        _style_calc(cell, number_format="0.00")

    ws.cell(layout.pb_row, 1, "Laveste pris (Pb)").font = Font(bold=True)
    prices = f"B{layout.lev_row(0)}:B{layout.lev_last}"
    valid_prices = f"D{layout.lev_row(0)}:D{layout.lev_last}"
    pb = ws.cell(layout.pb_row, 2, f'=IFERROR(SMALL({valid_prices},1),"")')
    _style_calc(pb, number_format=FMT_NOK, bold=True)

    _decimal_validation(
        ws, prices, 0, None, "Pris må være et tall større enn eller lik 0."
    )

    ws.column_dimensions["A"].width = 34
    ws.column_dimensions["B"].width = 20
    ws.column_dimensions["C"].width = 12
    ws.column_dimensions["D"].hidden = True
    lf = layout.lev_row(0)
    _warn_rule(ws, f"A{lf}:A{layout.lev_last}", f'AND(A{lf}="",B{lf}<>"")')
    ws.freeze_panes = ws.cell(layout.LEV_HEADER + 1, 1)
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
        "Kriterievektene skal summere til 100. Underkriteriene legges inn i arket Evaluering.",
    )

    headers = ("Kriterium", "Type", "Vekt (%)", "Sum undervekter", "Kontroll")
    for c, label in enumerate(headers, start=1):
        _style_header(
            ws.cell(layout.KRIT_HEADER, c, label),
            align="right" if c in (3, 4) else "left",
        )

    ea = _rng(eval_sheet, 1, layout.eval_first, layout.eval_last)
    ec = _rng(eval_sheet, 3, layout.eval_first, layout.eval_last)

    for j in range(layout.kriterier):
        r = layout.krit_row(j)
        _style_input(ws.cell(r, 1))
        _style_input(ws.cell(r, 2))
        _style_input(ws.cell(r, 3), number_format="0.0")
        name, typ, vekt, subsum = f"A{r}", f"B{r}", f"C{r}", f"D{r}"
        _style_calc(
            ws.cell(
                r,
                4,
                f'=IF(OR({name}="",{typ}="{TYPE_PRIS}"),"",SUMPRODUCT(--({ea}={name}),{ec}))',
            ),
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
        _style_calc(ws.cell(r, 5, kontroll))

    s = layout.krit_sum_row
    first, last = layout.krit_row(0), layout.krit_last
    ws.cell(s, 1, "Sum").font = Font(bold=True)
    _style_calc(
        ws.cell(s, 3, f"=SUM(C{first}:C{last})"), number_format="0.0", bold=True
    )
    _style_calc(
        ws.cell(
            s,
            5,
            f'=IF(ROUND(C{s},6)=100,"OK","Kriterievektene summerer til "&ROUND(C{s},2)&" (skal være 100)")',
        ),
        bold=True,
    )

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

    for letter, width in zip("ABCDE", (36, 12, 10, 16, 44)):
        ws.column_dimensions[letter].width = width
    ws.freeze_panes = ws.cell(layout.KRIT_HEADER + 1, 1)
    _print_setup(ws)
    _protect(ws)


# ── Ark: Evaluering (én per evaluator) ──


def build_evaluering_sheet(
    wb: Workbook, layout: Layout, sheet_name: str = ARK_EVALUERING
) -> Worksheet:
    """Bygg ett evalueringsark. Tatt ut som egen funksjon for flere evaluatorer senere."""
    ws = wb.create_sheet(sheet_name)
    ws["A1"] = sheet_name
    ws["A1"].font = Font(bold=True, size=16, color=INK)

    first, last = layout.eval_first, layout.eval_last
    h, sh = layout.EVAL_HEADER, layout.eval_sub_header
    a_rng = f"$A${first}:$A${last}"
    c_rng = f"$C${first}:$C${last}"

    # Faste kolonner (topptekst over to rader)
    for c, label in enumerate(
        (
            "Kriterium",
            "Underkriterium",
            "Vekt i kriteriet (%)",
            "Andel av total (%)",
            "Beste",
        ),
        start=1,
    ):
        ws.merge_cells(start_row=h, start_column=c, end_row=sh, end_column=c)
        _style_header(ws.cell(h, c, label), align="left" if c <= 2 else "right")
        _style_header(ws.cell(sh, c))

    for i in range(layout.leverandorer):
        sc, nc = layout.eval_score_col(i), layout.eval_note_col(i)
        ws.merge_cells(start_row=h, start_column=sc, end_row=h, end_column=nc)
        _style_header(ws.cell(h, sc, _lev_header_formula(layout, i)))
        _style_header(ws.cell(h, nc))
        _style_header(ws.cell(sh, sc, "Poeng"), align="right")
        _style_header(ws.cell(sh, nc, "Begrunnelse"))
        ws.column_dimensions[get_column_letter(sc)].width = 8
        ws.column_dimensions[get_column_letter(nc)].width = 40

    score_cols = [
        get_column_letter(layout.eval_score_col(i)) for i in range(layout.leverandorer)
    ]

    for r in range(layout.rader):
        row = layout.eval_row(r)
        _style_input(ws.cell(row, 1), wrap=True)
        _style_input(ws.cell(row, 2), wrap=True)
        _style_input(ws.cell(row, 3), number_format="0.0")
        andel = (
            f'=IF(OR(A{row}="",N(C{row})=0),"",'
            f'IF(SUMPRODUCT(--(KritNavn=A{row}))=0,"",'
            f"IFERROR(SUMPRODUCT(--(KritNavn=A{row}),KritVekt)*C{row}"
            f"/SUMPRODUCT(--({a_rng}=A{row}),{c_rng})"
            f'/SUMPRODUCT(--(KritNavn<>""),KritVekt)*100,"")))'
        )
        _style_calc(ws.cell(row, 4, andel), number_format=FMT_PCT)
        scores = ",".join(f"{c}{row}" for c in score_cols)
        _style_calc(
            ws.cell(row, 5, f'=IF(COUNT({scores})=0,"",MAX({scores}))'),
            number_format=FMT_SCORE,
        )
        for i in range(layout.leverandorer):
            _style_input(ws.cell(row, layout.eval_score_col(i)))
            _style_input(ws.cell(row, layout.eval_note_col(i)), wrap=True)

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
    ws.cell(st, 1, "Fremdrift").font = Font(bold=True, color=VEKT)
    ws.cell(
        st,
        2,
        f'=({filled_scores})&" av "&{total}&" poeng · "&({filled_notes})&" av "&{total}&" begrunnelser"',
    ).font = Font(color=VEKT)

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

    # Formatering
    # Relativ referanse fra første celle (E) forskyves til hver celle i alle områdene.
    _score_colors(ws, f"E{first}:E{last} {score_rng}", f"E{first}")
    _warn_rule(
        ws,
        f"A{first}:A{last}",
        f'AND(A{first}<>"",SUMPRODUCT(--(KritNavn=A{first}))=0)',
    )

    for letter, width in zip("ABCDE", (26, 34, 11, 11, 8)):
        ws.column_dimensions[letter].width = width
    ws.row_dimensions[h].height = 30
    ws.freeze_panes = ws.cell(first, layout.EVAL_FIRST_SCORE_COL)
    _print_setup(ws)
    _protect(ws)
    return ws


# ── Ark: Vurdering ──


def _build_vurdering(wb: Workbook, layout: Layout) -> None:
    ws = wb.create_sheet(ARK_VURDERING)
    _title(
        ws,
        "Vurdering per kriterium",
        "Overordnet vurdering per leverandør, og samlet vurdering på tvers (grunnlag for protokoll og meddelelsesbrev).",
    )
    h = layout.VURD_HEADER
    _style_header(ws.cell(h, 1, "Kriterium"))
    for i in range(layout.leverandorer):
        c = layout.vurd_lev_col(i)
        _style_header(ws.cell(h, c, _lev_header_formula(layout, i)))
        ws.column_dimensions[get_column_letter(c)].width = 40
    sc = layout.vurd_samlet_col
    _style_header(ws.cell(h, sc, "Samlet vurdering"))
    ws.column_dimensions[get_column_letter(sc)].width = 60

    for j in range(layout.kriterier):
        r = layout.vurd_row(j)
        ref = f"'{ARK_KRITERIER}'!$A${layout.krit_row(j)}"
        _style_calc(ws.cell(r, 1, f'=IF({ref}="","",{ref})'), bold=True)
        ws.cell(r, 1).alignment = Alignment(vertical="top", wrap_text=True)
        for c in range(2, sc + 1):
            _style_input(ws.cell(r, c), wrap=True)
        ws.row_dimensions[r].height = 60

    ws.column_dimensions["A"].width = 28
    ws.freeze_panes = ws.cell(h + 1, 2)
    _print_setup(ws)
    _protect(ws)


# ── Ark: Resultat ──


def _build_resultat(
    wb: Workbook, layout: Layout, eval_sheet: str = ARK_EVALUERING
) -> None:
    ws = wb.create_sheet(ARK_RESULTAT)
    _title(ws, "Resultat", "Beregnes automatisk fra Oppsett, Kriterier og Evaluering.")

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
        _style_calc(ws.cell(r, 1, f'=IF({ref}="","",{ref})'))
        _style_calc(ws.cell(r, 2, f'=IF($A{r}="","",\'{ARK_KRITERIER}\'!$B${kr}&"")'))
        _style_calc(
            ws.cell(r, 3, f'=IF($A{r}="","",N(\'{ARK_KRITERIER}\'!$C${kr}))'),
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
            _style_calc(ws.cell(r, c, formula), number_format=FMT_SCORE)

    t, rk = layout.res_total_row, layout.res_rank_row
    lc_first, lc_last = get_column_letter(lev_cols[0]), get_column_letter(lev_cols[-1])
    totals = f"${lc_first}${t}:${lc_last}${t}"
    ws.cell(t, 1, "Totalscore").font = Font(bold=True)
    ws.cell(rk, 1, "Rangering").font = Font(bold=True)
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
            number_format="0.00",
            bold=True,
        )
        _style_calc(
            ws.cell(rk, c, f'=IF({L}{t}="","",RANK({L}{t},{totals}))'), bold=True
        )

    # Oppsummering
    s = layout.res_summary_first
    headers = f"${lc_first}${h}:${lc_last}${h}"
    krit_kontroll = f"'{ARK_KRITERIER}'!$E${layout.krit_row(0)}:$E${layout.krit_last}"
    krit_sum = f"'{ARK_KRITERIER}'!$E${layout.krit_sum_row}"
    all_scores = ",".join(
        _rng(eval_sheet, layout.eval_score_col(i), layout.eval_first, layout.eval_last)
        for i in range(layout.leverandorer)
    )
    summary = (
        (
            "Vinner",
            (
                f'=IF(OR(COUNT({all_scores})=0,COUNT({totals})=0),"",'
                f'IF(COUNTIF({totals},MAX({totals}))>1,"Delt førsteplass – se rangering",'
                f'IFERROR(INDEX({headers},MATCH(MAX({totals}),{totals},0)),"")))'
            ),
        ),
        ("Margin til nr. 2", f'=IFERROR(LARGE({totals},1)-LARGE({totals},2),"")'),
        ("Fremdrift", f"='{eval_sheet}'!$B${layout.EVAL_STATUS}"),
        (
            "Kontroller",
            (
                f'=IF(AND(COUNTIF({krit_kontroll},"?*")=COUNTIF({krit_kontroll},"OK*"),'
                f'LEFT({krit_sum},2)="OK"),"OK","Se arket Kriterier")'
            ),
        ),
    )
    for k, (label, formula) in enumerate(summary):
        ws.cell(s + k, 1, label).font = Font(bold=True)
        _style_calc(ws.cell(s + k, 2, formula), number_format="0.00", bold=True)
    kontroll_cell = f"B{s + 3}"
    _warn_rule(ws, kontroll_cell, f'{kontroll_cell}<>"OK"')

    _score_colors(ws, f"{lc_first}{first}:{lc_last}{t}", f"{lc_first}{first}")
    ws.conditional_formatting.add(
        f"{lc_first}{rk}:{lc_last}{rk}",
        FormulaRule(
            formula=[f"{lc_first}{rk}=1"],
            font=Font(color=VEKT, bold=True),
            fill=_fill(SECTION_BG),
        ),
    )

    ws.column_dimensions["A"].width = 32
    ws.column_dimensions["B"].width = 12
    ws.column_dimensions["C"].width = 10
    ws.freeze_panes = ws.cell(h + 1, layout.RES_FIRST_LEV_COL)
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
        "4. Vurdering: skriv overordnet vurdering per leverandør og samlet vurdering per kriterium.",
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
    ("h", "Fargekoder"),
    ("p", "Hvite celler fylles inn. Grå celler beregnes og er låst."),
    (
        "p",
        "Poeng ≥ 7 vises grønt, 4–7 olivengrønt og < 4 brunt. Gul markering betyr at noe må rettes.",
    ),
    ("h", "Beskyttelse"),
    (
        "p",
        "Arkene er beskyttet uten passord for å hindre at formler overskrives. Kan oppheves under Se gjennom → Opphev arkbeskyttelse.",
    ),
)


def _build_metode(wb: Workbook) -> None:
    ws = wb.create_sheet(ARK_METODE)
    ws["A1"] = "Metode"
    ws["A1"].font = Font(bold=True, size=16, color=INK)
    row = 3
    for kind, text in METODE_TEKST:
        if kind == "h":
            row += 1
            ws.cell(row, 1, text).font = Font(bold=True, size=12, color=VEKT)
        else:
            cell = ws.cell(row, 1, text)
            cell.alignment = Alignment(wrap_text=True, vertical="top")
        row += 1
    ws.column_dimensions["A"].width = 120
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
