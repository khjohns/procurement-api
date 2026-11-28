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
Fordi tomme poeng teller som 0, sier Resultat «foreløpig» til alt er utfylt, og
Kontroller fanger feil som ellers ville gitt stille feil rangering.

Flere evaluatorer er forberedt, ikke bygget: `build_evaluering_sheet`,
Kriterier og Resultat tar arknavn, men aggregering på tvers av evaluatorark
må legges til.

Visuelt følger malen «Analysebordet» (`.interface-design/system.md`): varme
nøytraler, kun kantlinjer for dybde, teal som eneste aksent, og vektlinjen
(teal venstrekant på kriteriekolonnen + vektstolper) som signatur.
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
from openpyxl.worksheet.pagebreak import Break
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

# Tekster som Resultat/Kriterier viser, og som testene sjekker
STATUS_IKKE_STARTET = "Ikke startet"
STATUS_KOMPLETT = "Komplett"
STATUS_AVVIK = "Avvik – se Kontroller"
LEGG_INN_KRITERIER = "Legg inn kriterier"
INGEN_RADER = "Ingen rader ennå"
DELT_FORSTEPLASS = "Delt førsteplass – se rangering"
FORELOPIG = " (foreløpig)"
KONTROLL_KRITERIER = "Avvik i Kriterier →"
KONTROLL_PRIS = "Leverandør mangler gyldig pris →"
KONTROLL_UKJENT = "Ukjent kriterium i Evaluering →"
KONTROLL_TEKST = "Poeng lagt inn som tekst →"
KONTROLL_UTEN_NAVN = "Poeng gitt til leverandør uten navn →"

# Forslag til poengskala; kan endres i Oppsett.
POENGSKALA = (
    (10, "Fullt ut oppfylt – svært godt beskrevet og dokumentert"),
    (7, "Godt oppfylt – mindre svakheter"),
    (4, "Delvis oppfylt – vesentlige svakheter"),
    (0, "Ikke oppfylt eller ikke dokumentert"),
)

# ── Tokens (Analysebordet, se src/frontend/src/app.css) ──

INK = "1E2530"
INK_SECONDARY = "4D5666"
INK_MUTED = "6B6660"
INK_GHOST = "9A9488"
CANVAS = "EDEAE4"  # beregnede celler
FELT_ACTIVE = "E6E3DD"  # summerader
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
B_SPINE = Border(left=_SPINE, bottom=_WIRE)  # vektlinjen (kriteriekolonnen)
B_BLOCK = Border(left=_WIRE_STRONG, bottom=_WIRE)  # start på leverandørblokk
B_SEP = Border(left=_WIRE, bottom=_WIRE)  # tekst etter tall
B_HEAD = Border(bottom=_WIRE_STRONG)
B_HEAD_BLOCK = Border(left=_WIRE_STRONG, bottom=_WIRE_STRONG)
B_TOTAL = Border(top=_WIRE_STRONG, bottom=_WIRE_STRONG)

_UNLOCKED = Protection(locked=False)

FMT_SCORE = "0.0"
FMT_TOTAL = "0.00"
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
    underline: str | None = None,
) -> Font:
    return Font(
        name=FONT_DATA if data else FONT_UI,
        size=size or (10 if data else 11),
        bold=bold,
        italic=italic,
        color=color,
        underline=underline,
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
    SKALA_COL: ClassVar[int] = 6  # F: poengskala ved siden av leverandørene
    # Kriterier (F/G er skjulte hjelpekolonner for kvalitetslisten)
    KRIT_HEADER: ClassVar[int] = 5
    KRIT_RANK_COL: ClassVar[int] = 6
    KRIT_KVAL_COL: ClassVar[int] = 7
    # Evaluering
    EVAL_STATUS: ClassVar[int] = 3
    EVAL_HEADER: ClassVar[int] = 5
    EVAL_FIRST_SCORE_COL: ClassVar[int] = 5  # E
    # Hjelpetall i skjult kolonne i Evaluering (rad)
    HJ_TOTAL: ClassVar[int] = 1
    HJ_POENG: ClassVar[int] = 2
    HJ_BEGR: ClassVar[int] = 3
    HJ_UKJENT: ClassVar[int] = 4
    HJ_TEKST: ClassVar[int] = 5
    HJ_UTEN_NAVN: ClassVar[int] = 6
    # Vurdering
    VURD_HEADER: ClassVar[int] = 5
    # Resultat: konklusjon øverst, så tabellen
    RES_SUMMARY_FIRST: ClassVar[int] = (
        5  # Høyest rangert, Margin, Status, Kontroller, Fremdrift
    )
    RES_HEADER: ClassVar[int] = 11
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

    @property
    def eval_helper_col(self) -> int:
        return self.eval_note_col(self.leverandorer - 1) + 1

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


# ── Små hjelpere ──


def _rng(sheet: str, col: int, first: int, last: int) -> str:
    c = get_column_letter(col)
    return f"'{sheet}'!${c}${first}:${c}${last}"


def _ref(sheet: str, col: int, row: int) -> str:
    return f"'{sheet}'!${get_column_letter(col)}${row}"


def _info_ref(layout: Layout, k: int) -> str:
    """Referanse til infofelt i Oppsett: 0 anskaffelse, 1 referanse, 2 evaluator, 3 dato."""
    return _ref(ARK_OPPSETT, 2, layout.INFO_FIRST + k)


def _lev_name_ref(layout: Layout, i: int) -> str:
    return _ref(ARK_OPPSETT, 1, layout.lev_row(i))


def _lev_header_formula(layout: Layout, i: int) -> str:
    ref = _lev_name_ref(layout, i)
    return f'=IF({ref}="","Leverandør {i + 1}",{ref})'


def _link(sheet: str, cell: str, text: str) -> str:
    return f'HYPERLINK("#\'{sheet}\'!{cell}","{text}")'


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
    """Dempet tabelloverskrift: små versaler, sekundær blekk, sterkere linje under.

    Med `upper=False` brukes større, fet blekk (leverandørnavn over en blokk).
    """
    if upper:
        value = cell.value
        if isinstance(value, str):
            cell.value = (
                f"=UPPER({value[1:]})" if value.startswith("=") else value.upper()
            )
        cell.font = _font(bold=True, color=INK_SECONDARY, size=9)
    else:
        cell.font = _font(bold=True, color=INK, size=11)
    cell.alignment = Alignment(horizontal=align, vertical="bottom")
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
    fill: str = CANVAS,
    color: str = INK,
    wrap: bool = False,
    align: str | None = None,
) -> None:
    cell.fill = _fill(fill)
    cell.border = border
    cell.font = _font(data=data, bold=bold, color=color)
    cell.alignment = Alignment(horizontal=align, vertical="top", wrap_text=wrap)
    if number_format:
        cell.number_format = number_format


def _label(ws: Worksheet, row: int, col: int, text: str, *, color: str = INK) -> None:
    cell = ws.cell(row, col, text)
    cell.font = _font(bold=True, color=color)
    cell.alignment = Alignment(vertical="center")


def _title(
    ws: Worksheet, title: str, layout: Layout | None = None, hint: str | None = None
) -> None:
    """Rad 1 tittel, rad 2 kontekst (formel), rad 3 hjelpetekst."""
    ws["A1"] = title
    ws["A1"].font = _font(bold=True, size=16)
    if layout is not None:
        ws["A2"] = _context_formula(layout)
        ws["A2"].font = _font(color=INK_SECONDARY)
    if hint:
        # Uten kontekstlinje rykker hjelpeteksten opp, så den ikke klistrer seg til innholdet
        cell = ws["A3"] if layout is not None else ws["A2"]
        cell.value = hint
        cell.font = _font(italic=True, color=INK_MUTED, size=10)


def _sheet_defaults(ws: Worksheet, tab: str | None = WIRE_STRONG) -> None:
    """Uten rutenett: skillelinjene og vektlinjen skal bære strukturen."""
    ws.sheet_view.showGridLines = False
    if tab:
        ws.sheet_properties.tabColor = tab


def _protect(ws: Worksheet, *, rows: bool = False) -> None:
    """Beskytt formler uten passord. Kolonnebredde og radhøyde kan fortsatt endres."""
    ws.protection.sheet = True
    ws.protection.formatColumns = False
    ws.protection.formatRows = False
    ws.protection.formatCells = False
    if rows:
        ws.protection.insertRows = False
        ws.protection.deleteRows = False


def _print_setup(
    ws: Worksheet,
    *,
    title_rows: str | None = None,
    title_cols: str | None = None,
    col_breaks: tuple[int, ...] = (),
    scale: int | None = None,
) -> None:
    """Liggende A4. Brede ark skrives over flere sider i bredden i lesbar størrelse."""
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    if scale:
        ws.page_setup.scale = scale
    else:
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0
        ws.sheet_properties.pageSetUpPr.fitToPage = True
    if title_rows:
        ws.print_title_rows = title_rows
    if title_cols:
        ws.print_title_cols = title_cols
    for col in col_breaks:
        ws.col_breaks.append(Break(id=col))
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
        rng,
        FormulaRule(
            formula=[expr],
            font=Font(color=fg, bold=True),
            fill=_fill(bg),
            stopIfTrue=True,
        ),
    )


def _font_rule(ws: Worksheet, rng: str, expr: str, color: str) -> None:
    ws.conditional_formatting.add(
        rng, FormulaRule(formula=[expr], font=Font(color=color), stopIfTrue=True)
    )


def _ghost_unnamed(ws: Worksheet, cell: str, i: int) -> None:
    """Demp overskriften til en leverandør som ikke har navn ennå."""
    _font_rule(ws, cell, f'INDEX(LevNavn,{i + 1})=""', INK_GHOST)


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


def _validation(
    ws: Worksheet,
    rng: str,
    dv: DataValidation,
    error: str,
    *,
    title: str = "Ugyldig verdi",
    prompt: str | None = None,
) -> None:
    """Felles for alle valideringer: feilmeldingen vises og håndheves alltid."""
    dv.allow_blank = True
    dv.error = error
    dv.errorTitle = title
    dv.showErrorMessage = True
    if prompt:
        dv.prompt = prompt
        dv.showInputMessage = True
    ws.add_data_validation(dv)
    for part in rng.split():
        dv.add(part)


def _decimal_validation(
    ws: Worksheet,
    rng: str,
    low: float,
    high: float | None,
    message: str,
    *,
    prompt: str | None = None,
) -> None:
    if high is None:
        dv = DataValidation(
            type="decimal", operator="greaterThanOrEqual", formula1=str(low)
        )
    else:
        dv = DataValidation(
            type="decimal", operator="between", formula1=str(low), formula2=str(high)
        )
    _validation(ws, rng, dv, message, prompt=prompt)


# ── Navngitte områder ──


def _define_names(wb: Workbook, layout: Layout) -> None:
    lev = (layout.lev_row(0), layout.lev_last)
    krit = (layout.krit_row(0), layout.krit_last)
    rank = _rng(ARK_KRITERIER, layout.KRIT_RANK_COL, *krit)
    kval_first = _ref(ARK_KRITERIER, layout.KRIT_KVAL_COL, krit[0])
    names = {
        "LevNavn": _rng(ARK_OPPSETT, 1, *lev),
        "LevGyldigPris": _rng(ARK_OPPSETT, 4, *lev),
        "LavestePris": _ref(ARK_OPPSETT, 2, layout.pb_row),
        "KritNavn": _rng(ARK_KRITERIER, 1, *krit),
        "KritType": _rng(ARK_KRITERIER, 2, *krit),
        "KritVekt": _rng(ARK_KRITERIER, 3, *krit),
        # Kvalitetskriterier uten tomme plasser: nedtrekkslisten i Evaluering
        "KvalListe": f"OFFSET({kval_first},0,0,MAX(1,COUNT({rank})),1)",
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
    _validation(
        ws,
        f"B{layout.INFO_FIRST + 3}",
        DataValidation(type="date", operator="greaterThan", formula1="1"),
        "Skriv en dato, f.eks. 28.11.2026.",
        title="Ugyldig dato",
    )

    for c, label in enumerate(
        ("Leverandør", "Tilbudt pris (NOK eks. mva)", "Prispoeng"), start=1
    ):
        _style_header(
            ws.cell(layout.LEV_HEADER, c, label), align="left" if c == 1 else "right"
        )

    for i in range(layout.leverandorer):
        row = layout.lev_row(i)
        _style_input(ws.cell(row, 1), bold=True)
        _style_input(ws.cell(row, 2), data=True, number_format=FMT_NOK)
        price, valid = f"B{row}", f"D{row}"
        # Hjelpekolonne (skjult): pris som teller, dvs. leverandør med navn og pris > 0.
        _style_calc(
            ws.cell(
                row,
                4,
                f'=IF(AND(A{row}<>"",ISNUMBER({price}),N({price})>0),{price},"")',
            ),
            data=True,
            number_format=FMT_NOK,
        )
        cell = ws.cell(
            row,
            3,
            f'=IF({valid}="","",IFERROR(MAX(0,MIN(10,10-10*({valid}-LavestePris)/LavestePris)),""))',
        )
        _style_calc(cell, data=True, number_format=FMT_SCORE)

    _label(ws, layout.pb_row, 1, "Laveste pris (Pb)")
    first, last = layout.lev_row(0), layout.lev_last
    pb = ws.cell(layout.pb_row, 2, f'=IFERROR(SMALL(D{first}:D{last},1),"")')
    _style_calc(
        pb,
        data=True,
        number_format=FMT_NOK,
        bold=True,
        border=B_TOTAL,
        fill=FELT_ACTIVE,
    )

    _decimal_validation(
        ws, f"B{first}:B{last}", 0, None, "Pris må være et tall større enn eller lik 0."
    )
    _warn_rule(ws, f"A{first}:A{last}", f'AND(A{first}="",B{first}<>"")')
    # Navngitt leverandør uten gyldig pris får 0 prispoeng – marker når pris vektes
    _warn_rule(
        ws,
        f"B{first}:B{last}",
        f'OR(ISTEXT(B{first}),AND($A{first}<>"",N(B{first})<=0,'
        f'SUMPRODUCT(--(KritType="{TYPE_PRIS}"))>0))',
    )
    _score_rules(ws, f"C{first}:C{last}", f"C{first}")

    # Poengskala: forslag som kan tilpasses anskaffelsen
    sc = layout.SKALA_COL
    _style_header(ws.cell(layout.LEV_HEADER, sc, "Poeng"), align="center")
    _style_header(ws.cell(layout.LEV_HEADER, sc + 1, "Poengskala (forslag – tilpass)"))
    for k, (poeng, tekst) in enumerate(POENGSKALA):
        row = layout.LEV_HEADER + 1 + k
        _style_input(ws.cell(row, sc, poeng), data=True, align="center")
        _style_input(ws.cell(row, sc + 1, tekst), wrap=True)

    ws.column_dimensions["A"].width = 34
    ws.column_dimensions["B"].width = 26
    ws.column_dimensions["C"].width = 12
    ws.column_dimensions["D"].hidden = True
    ws.column_dimensions["E"].width = 4
    ws.column_dimensions[get_column_letter(sc)].width = 8
    ws.column_dimensions[get_column_letter(sc + 1)].width = 56
    ws.freeze_panes = ws.cell(layout.LEV_HEADER + 1, 1)
    _sheet_defaults(ws)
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
            border=Border(left=_WIRE, bottom=_WIRE_STRONG) if c == 5 else B_HEAD,
        )
    ws.cell(layout.KRIT_HEADER, 5).alignment = Alignment(vertical="bottom", indent=1)

    ea = _rng(eval_sheet, 1, layout.eval_first, layout.eval_last)
    ec = _rng(eval_sheet, 3, layout.eval_first, layout.eval_last)
    first, last = layout.krit_row(0), layout.krit_last
    rc, kc = layout.KRIT_RANK_COL, layout.KRIT_KVAL_COL
    rL, kL = get_column_letter(rc), get_column_letter(kc)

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
        _style_calc(ws.cell(r, 5, kontroll), color=INK_MUTED, border=B_SEP)
        ws.cell(r, 5).alignment = Alignment(vertical="top", indent=1)
        # Skjulte hjelpekolonner: løpenummer for kvalitetskriterier, og kompakt liste
        ws.cell(
            r,
            rc,
            f'=IF(AND({name}<>"",{typ}<>"{TYPE_PRIS}"),MAX({rL}${layout.KRIT_HEADER}:{rL}{r - 1})+1,"")',
        )
        ws.cell(
            r,
            kc,
            f"=IFERROR(INDEX($A${first}:$A${last},MATCH(ROW()-ROW(${kL}${layout.KRIT_HEADER}),"
            f'${rL}${first}:${rL}${last},0)),"")',
        )

    s = layout.krit_sum_row
    _label(ws, s, 1, "Sum")
    ws.cell(s, 1).border = B_TOTAL
    _style_calc(
        ws.cell(s, 3, f"=SUM(C{first}:C{last})"),
        data=True,
        number_format="0.0",
        bold=True,
        border=B_TOTAL,
        fill=FELT_ACTIVE,
    )
    _style_calc(
        ws.cell(
            s,
            5,
            f'=IF(COUNTA(A{first}:A{last})=0,"{LEGG_INN_KRITERIER}",'
            f'IF(ROUND(C{s},6)=100,"OK","Kriterievektene summerer til "&ROUND(C{s},2)&" (skal være 100)"))',
        ),
        bold=True,
        border=B_TOTAL,
        fill=FELT_ACTIVE,
    )
    ws.cell(s, 5).alignment = Alignment(indent=1)
    for c in (2, 4):
        _style_calc(ws.cell(s, c), border=B_TOTAL, fill=FELT_ACTIVE)

    _validation(
        ws,
        f"B{first}:B{last}",
        DataValidation(type="list", formula1=f'"{TYPE_KVALITET},{TYPE_PRIS}"'),
        f"Velg {TYPE_KVALITET} eller {TYPE_PRIS}.",
        title="Ugyldig type",
    )
    _decimal_validation(
        ws, f"C{first}:C{last}", 0, 100, "Vekt må være mellom 0 og 100."
    )

    _warn_rule(
        ws,
        f"E{first}:E{s}",
        f'AND(E{first}<>"",LEFT(E{first},2)<>"OK",E{first}<>"{LEGG_INN_KRITERIER}")',
    )
    _weight_bars(ws, f"C{first}:C{last}")

    for letter, width in zip("ABCDE", (36, 12, 14, 16, 44)):
        ws.column_dimensions[letter].width = width
    ws.column_dimensions[rL].hidden = True
    ws.column_dimensions[kL].hidden = True
    ws.freeze_panes = ws.cell(layout.KRIT_HEADER + 1, 1)
    _sheet_defaults(ws)
    _print_setup(ws, title_rows=f"1:{layout.KRIT_HEADER}")
    _protect(ws)


# ── Ark: Evaluering (én per evaluator) ──


def build_evaluering_sheet(
    wb: Workbook, layout: Layout, sheet_name: str = ARK_EVALUERING
) -> Worksheet:
    """Bygg ett evalueringsark. Tatt ut som egen funksjon for flere evaluatorer senere."""
    ws = wb.create_sheet(sheet_name)
    _title(ws, f"{sheet_name} – poeng og begrunnelse", layout)

    n = layout.leverandorer
    first, last = layout.eval_first, layout.eval_last
    h, sh = layout.EVAL_HEADER, layout.eval_sub_header
    a_rng = f"$A${first}:$A${last}"
    c_rng = f"$C${first}:$C${last}"
    hc = layout.eval_helper_col
    hL = get_column_letter(hc)

    for c, label in enumerate(
        ("Kriterium", "Underkriterium", "Vekt (%)", "Andel (%)"), start=1
    ):
        _style_header(ws.cell(sh, c, label), align="left" if c <= 2 else "right")

    # Leverandørblokker: navn over Poeng + Begrunnelse, skilt med sterkere linje.
    # Navnet flyter inn i tom nabocelle (ingen sammenslåing).
    for i in range(n):
        sc, nc = layout.eval_score_col(i), layout.eval_note_col(i)
        name_cell = ws.cell(h, sc, _lev_header_formula(layout, i))
        _style_header(name_cell, upper=False, border=Border(left=_WIRE_STRONG))
        _ghost_unnamed(ws, name_cell.coordinate, i)
        _style_header(ws.cell(sh, sc, "Poeng"), align="center", border=B_HEAD_BLOCK)
        _style_header(ws.cell(sh, nc, "Begrunnelse"))
        ws.column_dimensions[get_column_letter(sc)].width = 8
        ws.column_dimensions[get_column_letter(nc)].width = 55

    score_cols = [get_column_letter(layout.eval_score_col(i)) for i in range(n)]
    note_cols = [get_column_letter(layout.eval_note_col(i)) for i in range(n)]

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
        for i in range(n):
            _style_input(
                ws.cell(row, layout.eval_score_col(i)),
                data=True,
                border=B_BLOCK,
                align="center",
            )
            _style_input(ws.cell(row, layout.eval_note_col(i)), wrap=True)
        # Skjult flagg: kriteriet finnes ikke i Kriterier
        ws.cell(row, hc, f'=IF(A{row}="",0,IF(SUMPRODUCT(--(KritNavn=A{row}))=0,1,0))')
        # Ingen fast radhøyde: raden vokser med begrunnelsen.

    # Skjulte hjelpetall (brukes av Fremdrift, Status og Kontroller)
    def per_lev(template: str) -> str:
        return "+".join(
            template.format(
                name=_lev_name_ref(layout, i), s=score_cols[i], n=note_cols[i]
            )
            for i in range(n)
        )

    def col_rng(c: str) -> str:
        return f"${c}${first}:${c}${last}"

    helpers = {
        layout.HJ_TOTAL: f'=COUNTIF({a_rng},"<>")*COUNTIF(LevNavn,"<>")',
        layout.HJ_POENG: "="
        + per_lev(
            f'({{name}}<>"")*COUNTIFS({a_rng},"<>",${{s}}${first}:${{s}}${last},"<>")'
        ),
        layout.HJ_BEGR: "="
        + per_lev(
            f'({{name}}<>"")*COUNTIFS({a_rng},"<>",${{n}}${first}:${{n}}${last},"?*")'
        ),
        layout.HJ_UKJENT: f"=SUM({hL}{first}:{hL}{last})",
        layout.HJ_TEKST: f"=COUNTA({','.join(col_rng(c) for c in score_cols)})"
        f"-COUNT({','.join(col_rng(c) for c in score_cols)})",
        layout.HJ_UTEN_NAVN: "="
        + per_lev(f'({{name}}="")*COUNTA(${{s}}${first}:${{s}}${last})'),
    }
    for row, formula in helpers.items():
        ws.cell(row, hc, formula)
    ws.column_dimensions[hL].hidden = True

    def hj(row: int) -> str:
        return f"${hL}${row}"

    st = layout.EVAL_STATUS
    _label(ws, st, 1, "Fremdrift", color=VEKT)
    ws.cell(
        st,
        2,
        f'=IF({hj(layout.HJ_TOTAL)}=0,"{INGEN_RADER}",'
        f'{hj(layout.HJ_POENG)}&" av "&{hj(layout.HJ_TOTAL)}&" poeng · "'
        f'&{hj(layout.HJ_BEGR)}&" av "&{hj(layout.HJ_TOTAL)}&" begrunnelser")',
    ).font = _font(color=VEKT)

    # Validering
    _validation(
        ws,
        f"A{first}:A{last}",
        DataValidation(type="list", formula1="KvalListe"),
        "Velg et kvalitetskriterium fra arket Kriterier.",
        title="Ukjent kriterium",
    )
    _decimal_validation(
        ws, f"C{first}:C{last}", 0, 100, "Vekt må være mellom 0 og 100."
    )
    score_rng = " ".join(f"{c}{first}:{c}{last}" for c in score_cols)
    note_rng = " ".join(f"{c}{first}:{c}{last}" for c in note_cols)
    _decimal_validation(
        ws,
        score_rng,
        0,
        10,
        "Poeng må være mellom 0 og 10.",
        prompt="0–10 etter poengskalaen i Oppsett. Begrunn i kolonnen til høyre.",
    )

    # Formatering. Rekkefølgen er prioritet: tidligere regel vinner ved konflikt.
    _warn_rule(ws, f"A{first}:A{last}", f"${hL}{first}=1")  # ukjent kriterium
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
    s0, n0 = f"{score_cols[0]}{first}", f"{note_cols[0]}{first}"
    # Poeng og begrunnelse hører sammen: marker den som mangler
    _warn_rule(ws, score_rng, f"ISTEXT({s0})")
    _warn_rule(ws, score_rng, f'AND($A{first}<>"",{s0}="",LEN(TRIM({n0}))>0)')
    _warn_rule(ws, note_rng, f'AND($A{first}<>"",ISNUMBER({s0}),LEN(TRIM({n0}))=0)')
    row_cells = ",".join(f"${c}{first}" for c in score_cols)
    _score_rules(ws, score_rng, s0, row_cells)
    _weight_bars(ws, f"D{first}:D{last}")

    for letter, width in zip("ABCD", (24, 26, 9, 10)):
        ws.column_dimensions[letter].width = width
    ws.freeze_panes = ws.cell(first, layout.EVAL_FIRST_SCORE_COL)
    ws.sheet_view.zoomScale = 90
    _sheet_defaults(ws)
    # Én leverandør per side, med kriteriekolonnene gjentatt
    _print_setup(
        ws,
        title_rows=f"1:{sh}",
        title_cols="A:D",
        col_breaks=tuple(layout.eval_note_col(i) for i in range(n - 1)),
        scale=90,
    )
    _protect(ws, rows=True)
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
    n = layout.leverandorer
    h = layout.VURD_HEADER
    _style_header(ws.cell(h, 1, "Kriterium"))
    for i in range(n):
        sc, tc = layout.vurd_score_col(i), layout.vurd_lev_col(i)
        name_cell = ws.cell(h, sc, _lev_header_formula(layout, i))
        _style_header(name_cell, border=B_HEAD_BLOCK)
        _ghost_unnamed(ws, name_cell.coordinate, i)
        _style_header(ws.cell(h, tc))
        ws.column_dimensions[get_column_letter(sc)].width = 6
        ws.column_dimensions[get_column_letter(tc)].width = 50
    samlet = layout.vurd_samlet_col
    _style_header(ws.cell(h, samlet, "Samlet vurdering"), border=B_HEAD_BLOCK)
    ws.column_dimensions[get_column_letter(samlet)].width = 60

    first = layout.vurd_row(0)
    for j in range(layout.kriterier):
        r = layout.vurd_row(j)
        ref = _ref(ARK_KRITERIER, 1, layout.krit_row(j))
        _style_calc(ws.cell(r, 1, f'=IF({ref}="","",{ref})'), bold=True, wrap=True)
        for i in range(n):
            res = _ref(ARK_RESULTAT, layout.res_lev_col(i), layout.res_row(j))
            # Kriteriescoren står ved teksten, så vurderingen skrives med tallet i sikte
            _style_calc(
                ws.cell(r, layout.vurd_score_col(i), f'=IF({res}="","",{res})'),
                data=True,
                number_format=FMT_SCORE,
                border=B_BLOCK,
            )
            _style_input(ws.cell(r, layout.vurd_lev_col(i)), wrap=True)
        _style_input(ws.cell(r, samlet), wrap=True, border=B_BLOCK)

    last = layout.vurd_row(layout.kriterier - 1)
    sc0 = get_column_letter(layout.vurd_score_col(0))
    score_rng = " ".join(
        f"{get_column_letter(layout.vurd_score_col(i))}{first}:"
        f"{get_column_letter(layout.vurd_score_col(i))}{last}"
        for i in range(n)
    )
    _score_rules(ws, score_rng, f"{sc0}{first}")

    ws.column_dimensions["A"].width = 28
    ws.freeze_panes = ws.cell(h + 1, 2)
    _sheet_defaults(ws)
    # To leverandører per side, kriteriekolonnen gjentatt
    _print_setup(
        ws,
        title_rows=f"1:{h}",
        title_cols="A:A",
        col_breaks=tuple(layout.vurd_lev_col(i) for i in range(1, n, 2)),
        scale=85,
    )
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
        cell = ws.cell(h, c, _lev_header_formula(layout, i))
        _style_header(cell, align="right")
        _ghost_unnamed(ws, cell.coordinate, i)
        ws.column_dimensions[get_column_letter(c)].width = 14

    ea = _rng(eval_sheet, 1, layout.eval_first, layout.eval_last)
    ec = _rng(eval_sheet, 3, layout.eval_first, layout.eval_last)
    first, last = layout.res_row(0), layout.res_last

    for j in range(layout.kriterier):
        r = layout.res_row(j)
        kr = layout.krit_row(j)
        ref = _ref(ARK_KRITERIER, 1, kr)
        _style_calc(ws.cell(r, 1, f'=IF({ref}="","",{ref})'), bold=True, border=B_SPINE)
        _style_calc(
            ws.cell(r, 2, f'=IF($A{r}="","",{_ref(ARK_KRITERIER, 2, kr)}&"")'),
            color=INK_MUTED,
        )
        _style_calc(
            ws.cell(r, 3, f'=IF($A{r}="","",N({_ref(ARK_KRITERIER, 3, kr)}))'),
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
            prispoeng = _ref(ARK_OPPSETT, 3, layout.lev_row(i))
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
        _style_calc(ws.cell(t, c), border=B_TOTAL, fill=FELT_ACTIVE)
        _style_calc(ws.cell(rk, c))
    ws.cell(t, 1).value = "Totalscore"
    ws.cell(t, 1).font = _font(bold=True)
    ws.cell(rk, 1).value = "Rangering"
    ws.cell(rk, 1).font = _font(bold=True)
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
            number_format=FMT_TOTAL,
            bold=True,
            border=B_TOTAL,
            fill=FELT_ACTIVE,
        )
        _style_calc(
            ws.cell(rk, c, f'=IF({L}{t}="","",RANK({L}{t},{totals}))'),
            data=True,
            bold=True,
            align="right",
        )

    # Konklusjon øverst: det man kommer til arket for – ærlig om tilstanden
    s = layout.RES_SUMMARY_FIRST
    rows = {
        "leder": s,
        "margin": s + 1,
        "status": s + 2,
        "kontroll": s + 3,
        "fremdrift": s + 4,
    }
    kontroll_cell, status_cell = f"$B${rows['kontroll']}", f"$B${rows['status']}"
    krit_kontroll = _rng(ARK_KRITERIER, 5, layout.krit_row(0), layout.krit_last)
    krit_sum = _ref(ARK_KRITERIER, 5, layout.krit_sum_row)

    def hj(row: int) -> str:
        return _ref(eval_sheet, layout.eval_helper_col, row)

    mangler_poeng = f"({hj(layout.HJ_TOTAL)}-{hj(layout.HJ_POENG)})"
    mangler_begr = f"({hj(layout.HJ_TOTAL)}-{hj(layout.HJ_BEGR)})"
    pris_mangler = (
        f'IF(SUMPRODUCT(--(KritType="{TYPE_PRIS}"))=0,0,'
        f'SUMPRODUCT((LevNavn<>"")*(LevGyldigPris="")))'
    )
    krit_ok = (
        f'AND(COUNTIF({krit_kontroll},"?*")=COUNTIF({krit_kontroll},"OK*"),'
        f'LEFT({krit_sum},2)="OK")'
    )
    leder = (
        f'=IF(OR(COUNT({totals})=0,MAX({totals})<=0),"",'
        f'IF(COUNTIF({totals},MAX({totals}))>1,"{DELT_FORSTEPLASS}",'
        f"INDEX(LevNavn,MATCH(MAX({totals}),{totals},0)))"
        f'&IF({status_cell}="{STATUS_KOMPLETT}","","{FORELOPIG}"))'
    )
    status = (
        f'=IF(OR(COUNTA(KritNavn)=0,COUNTIF(LevNavn,"<>")=0),"{STATUS_IKKE_STARTET}",'
        f'IF({kontroll_cell}<>"OK","{STATUS_AVVIK}",'
        f"IF(OR({mangler_poeng}>0,{mangler_begr}>0),"
        f'"Foreløpig – "&{mangler_poeng}&" poeng og "&{mangler_begr}&" begrunnelser mangler",'
        f'"{STATUS_KOMPLETT}")))'
    )
    kontroller = (
        f'=IF(COUNTA(KritNavn)=0,"{LEGG_INN_KRITERIER}",'
        f"IF(NOT({krit_ok}),{_link(ARK_KRITERIER, 'A1', KONTROLL_KRITERIER)},"
        f"IF({pris_mangler}>0,{_link(ARK_OPPSETT, f'A{layout.LEV_HEADER}', KONTROLL_PRIS)},"
        f"IF({hj(layout.HJ_UKJENT)}>0,{_link(eval_sheet, 'A1', KONTROLL_UKJENT)},"
        f"IF({hj(layout.HJ_TEKST)}>0,{_link(eval_sheet, 'A1', KONTROLL_TEKST)},"
        f"IF({hj(layout.HJ_UTEN_NAVN)}>0,{_link(eval_sheet, 'A1', KONTROLL_UTEN_NAVN)},"
        f'"OK"))))))'
    )
    summary = (
        ("leder", "Høyest rangert", leder, {"size": 16, "color": VEKT}),
        (
            "margin",
            "Margin til nr. 2",
            f'=IFERROR(LARGE({totals},1)-LARGE({totals},2),"")',
            {"data": True},
        ),
        ("status", "Status", status, {}),
        ("kontroll", "Kontroller", kontroller, {}),
        ("fremdrift", "Fremdrift", f"={_ref(eval_sheet, 2, layout.EVAL_STATUS)}", {}),
    )
    for key, label, formula, style in summary:
        row = rows[key]
        _label(ws, row, 1, label, color=INK_SECONDARY)
        cell = ws.cell(row, 2, formula)
        cell.font = _font(bold=True, **style)
        cell.alignment = Alignment(horizontal="left", vertical="center")
        if key == "margin":
            cell.number_format = FMT_TOTAL
    ws.row_dimensions[rows["leder"]].height = 24

    kc, stc = f"B{rows['kontroll']}", f"B{rows['status']}"
    _warn_rule(ws, kc, f'AND({kc}<>"",{kc}<>"OK",{kc}<>"{LEGG_INN_KRITERIER}")')
    _warn_rule(ws, stc, f'{stc}="{STATUS_AVVIK}"')
    _font_rule(ws, stc, f'{stc}="{STATUS_KOMPLETT}"', SCORE_HIGH)
    _font_rule(ws, stc, f'{stc}<>"{STATUS_KOMPLETT}"', INK_MUTED)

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
    _sheet_defaults(ws, tab=VEKT)
    _print_setup(ws, title_rows=f"1:{h}")
    _protect(ws)


# ── Ark: Metode ──

# (type, tekst, lenke til ark). "h" = overskrift, "p" = avsnitt.
METODE_TEKST: tuple[tuple[str, str, str | None], ...] = (
    ("h", "Slik bruker du arket", None),
    (
        "p",
        "1. Oppsett: fyll inn anskaffelse, evaluator og leverandører med tilbudt pris. Tilpass poengskalaen.",
        ARK_OPPSETT,
    ),
    (
        "p",
        f"2. Kriterier: legg inn tildelingskriteriene med type ({TYPE_KVALITET}/{TYPE_PRIS}) og vekt. Vektene skal summere til 100.",
        ARK_KRITERIER,
    ),
    (
        "p",
        "3. Evaluering: én rad per underkriterium. Et kriterium uten underkriterier får én rad med vekt 100. Gi poeng 0–10 og skriv begrunnelse.",
        ARK_EVALUERING,
    ),
    (
        "p",
        f"   Kriterier av typen {TYPE_PRIS} skal ikke ha rader i Evaluering; prispoengene beregnes fra tilbudt pris.",
        None,
    ),
    (
        "p",
        "4. Vurdering: skriv overordnet vurdering per leverandør og samlet vurdering per kriterium. Kriteriescoren står ved hver tekst.",
        ARK_VURDERING,
    ),
    (
        "p",
        "5. Resultat: beregnes automatisk. Resultatet er foreløpig til Status viser Komplett og Kontroller viser OK.",
        ARK_RESULTAT,
    ),
    ("h", "Beregninger", None),
    (
        "p",
        "Prispoeng = 10 − 10 · (Pe − Pb) / Pb, begrenset til 0–10. Pe er tilbudt pris, Pb er laveste pris større enn 0.",
        None,
    ),
    (
        "p",
        "Kriteriescore = vektet snitt av underkriteriene. Undervektene normaliseres, så de vektes innbyrdes selv om summen avviker fra 100.",
        None,
    ),
    ("p", "Totalscore = Σ(kriteriescore · kriterievekt) / Σ kriterievekter.", None),
    (
        "p",
        "Tomme poengceller teller som 0. Derfor står resultatet som foreløpig til alle poeng og begrunnelser er fylt inn.",
        None,
    ),
    ("p", "Ved lik totalscore får leverandørene samme rangering.", None),
    ("p", "Andel viser hvor mye hvert underkriterium utgjør av totalscoren.", None),
    ("h", "Lesehjelp", None),
    ("p", "Hvite celler fylles inn. Grå celler beregnes og er låst.", None),
    (
        "p",
        "Teal kant markerer kriteriekolonnen, og teal stolper viser vekt. Gjentatt kriterienavn er dempet, så underkriteriene leses som én gruppe.",
        None,
    ),
    (
        "p",
        "Poengtall farges grønt (≥ 7), oliven (4–7) eller brunt (< 4). Høyeste poeng i hver rad har tonet bakgrunn.",
        None,
    ),
    (
        "p",
        "Gul markering betyr at noe må rettes, f.eks. poeng uten begrunnelse, begrunnelse uten poeng, eller pris som mangler.",
        None,
    ),
    ("h", "Rader, tekst og utskrift", None),
    (
        "p",
        "Lange begrunnelser: raden vokser når du skriver. Dobbeltklikk på radskillet for å tilpasse høyden på nytt.",
        None,
    ),
    (
        "p",
        "Flere rader: lag en ny mal med flere rader (--rader), eller opphev beskyttelsen, sett inn rader inne i tabellen og kopier en eksisterende rad.",
        None,
    ),
    (
        "p",
        "Stavekontroll er ikke tilgjengelig på beskyttede ark i alle Excel-versjoner. Opphev beskyttelsen midlertidig ved behov.",
        None,
    ),
    (
        "p",
        (
            "Utskrift: Evaluering skrives med én leverandør per side og Vurdering med to, med kriteriene gjentatt. "
            "Kriterier, Evaluering, Vurdering og Resultat viser anskaffelse, referanse og evaluator øverst; alle sider har arknavn og sidetall nederst."
        ),
        None,
    ),
    (
        "p",
        "Arkene er beskyttet uten passord for å hindre at formler overskrives. Kan oppheves under Se gjennom → Opphev arkbeskyttelse.",
        None,
    ),
)


def _build_metode(wb: Workbook) -> None:
    ws = wb.create_sheet(ARK_METODE)
    _title(ws, "Metode")
    row = 2
    for kind, text, link in METODE_TEKST:
        if kind == "h":
            row += 1
            ws.cell(row, 1, text).font = _font(bold=True, size=12, color=VEKT)
        else:
            cell = ws.cell(row, 1, text)
            cell.alignment = Alignment(wrap_text=True, vertical="top")
            if link:
                cell.hyperlink = f"#'{link}'!A1"
                cell.font = _font(color=VEKT, underline="single")
            else:
                cell.font = _font()
        row += 1
    ws.column_dimensions["A"].width = 120
    _sheet_defaults(ws, tab=None)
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
