"""Bygger en blank Excel-mal for tilbudsevaluering (poengmodell).

Malen følger de samme reglene som evalueringsarbeidsflaten i appen
(`src/frontend/src/lib/stores/evaluation-computations.ts`):

- Prispoeng: 10 − 10·(Pe − Pb)/Pb, begrenset til [0, 10]. Pb er laveste pris > 0.
- Kriteriescore: vektet snitt av underkriteriene. Undervektene normaliseres.
  Er ingen undervekter oppgitt, vektes underkriteriene likt.
- Totalscore: Σ(kriteriescore · kriterievekt) / Σ kriterievekter.
- Tomme poeng teller som 0.

Avvik fra appen: ved lik totalscore får leverandørene samme rangering (RANK),
mens appen gir fortløpende rangering etter sortering.

Evalueringsarket er bygget i blokker, én per kriterium, som matrisen i appen:
en kriterierad (navn og vekt hentet fra Kriterier, kriteriescore, begrunnelse
for hele kriteriet og samlet vurdering) og et valgt antall underkriterierader.
Antall velges per kriterium i Kriterier; rader utover antallet dempes og
regnes ikke med.

Sensitiviteten i Resultat følger `sensitivity.svelte.ts`: robusthet etter
margin, og vekt som snur rangeringen mellom høyest rangerte og hver utfordrer.
I tillegg vises hvor mange poeng utfordreren må hente på hvert kriterium.

Alle resultater er formler, slik at arket regner selv når evaluator fyller inn.
Fordi tomme poeng teller som 0, sier Resultat «foreløpig» til alt er utfylt, og
Kontroller fanger feil som ellers ville gitt stille feil rangering.

Flere evaluatorer er forberedt, ikke bygget: `build_evaluering_sheet`,
Kriterier og Resultat tar arknavn, men aggregering på tvers av evaluatorark
må legges til.

Visuelt følger malen «Analysebordet» (`.interface-design/system.md`): varme
nøytraler, kun kantlinjer for dybde, teal som eneste aksent, og vektlinjen
(teal venstrekant på kriterier + vektstolper) som signatur.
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
ARK_RESULTAT = "Resultat"
ARK_METODE = "Metode"

TYPE_KVALITET = "Kvalitet"
TYPE_PRIS = "Pris"

# Tekster som Resultat/Kriterier viser, og som testene sjekker
STATUS_IKKE_STARTET = "Ikke startet"
STATUS_KOMPLETT = "Komplett"
STATUS_AVVIK = "Avvik – se Kontroller"
LEGG_INN_KRITERIER = "Legg inn kriterier"
INGEN_RADER = "Ingen poengrader"
DELT_FORSTEPLASS = "Delt førsteplass – se rangering"
FORELOPIG = " (foreløpig)"
IKKE_MULIG = "ikke mulig"
KONTROLL_KRITERIER = "Avvik i Kriterier →"
KONTROLL_PRIS = "Leverandør mangler gyldig pris →"
KONTROLL_TEKST = "Poeng lagt inn som tekst →"
KONTROLL_UTEN_NAVN = "Poeng gitt til leverandør uten navn →"
KONTROLL_UBRUKT = "Innhold i rader som ikke er i bruk →"

# Robusthet etter margin, som i appen (sensitivity.svelte.ts)
ROBUST = (0.5, "Robust")
MODERAT = (0.2, "Moderat robust")
SAARBART = "Sårbart"

# Radtyper i skjult flaggkolonne i Evaluering
FLAG_SUB_INAKTIV = 0
FLAG_SUB_AKTIV = 1
FLAG_KRIT_VURDERES = (
    2  # kvalitetskriterium med underkriterier: krever kriterievurdering
)
FLAG_KRIT_ENKEL = 3  # pris, eller kriterium som vurderes samlet
FLAG_KRIT_UBRUKT = 4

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
FELT_ACTIVE = "E6E3DD"  # summerader, rader som ikke er i bruk
INPUT_BG = "FFFFFF"  # inndata: hvit, Excel-konvensjon
WIRE = "CCC8BF"
WIRE_STRONG = "B8B4AB"
VEKT = "2B6B7F"
VEKT_BG = "EBF2F5"  # kriterierader
VEKT_BAR = "9CC3CE"  # vektstolper og svak vektlinje på underkriterier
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
_SPINE_SOFT = Side(style="thin", color=VEKT_BAR)

B_ROW = Border(bottom=_WIRE)  # rad i tabell: kun skillelinje under
B_BOX = Border(left=_WIRE, right=_WIRE, top=_WIRE, bottom=_WIRE)  # frittstående felt
B_SPINE = Border(left=_SPINE, bottom=_WIRE)  # vektlinjen (kriterier)
B_SPINE_GROUP = Border(left=_SPINE, top=_WIRE_STRONG, bottom=_WIRE)
B_SPINE_SUB = Border(left=_SPINE_SOFT, bottom=_WIRE)
B_GROUP = Border(top=_WIRE_STRONG, bottom=_WIRE)
B_BLOCK = Border(left=_WIRE_STRONG, bottom=_WIRE)  # start på leverandørblokk
B_BLOCK_GROUP = Border(left=_WIRE_STRONG, top=_WIRE_STRONG, bottom=_WIRE)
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
FMT_DELTA = "+0.0;-0.0;0.0"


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
    kriterier: int = 6
    underkriterier: int = 5  # maks per kriterium

    MAX_LEVERANDORER: ClassVar[int] = 20
    MAX_KRITERIER: ClassVar[int] = 30
    MAX_UNDERKRITERIER: ClassVar[int] = 15

    # Felles: rad 1 tittel, rad 2 kontekst (anskaffelse · referanse · evaluator), rad 3 hjelpetekst
    # Oppsett
    INFO_FIRST: ClassVar[int] = 4  # Anskaffelse, Referanse, Evaluator, Dato
    LEV_HEADER: ClassVar[int] = 10
    SKALA_COL: ClassVar[int] = 6  # F: poengskala ved siden av leverandørene
    # Kriterier
    KRIT_HEADER: ClassVar[int] = 5
    # Evaluering
    EVAL_STATUS: ClassVar[int] = 3
    EVAL_HEADER: ClassVar[int] = 5
    EVAL_FIRST_SCORE_COL: ClassVar[int] = 5  # E
    # Hjelpetall i skjult kolonne i Evaluering (rad)
    HJ_TOTAL: ClassVar[int] = 1
    HJ_POENG: ClassVar[int] = 2
    HJ_BEGR: ClassVar[int] = 3
    HJ_VURD_TOTAL: ClassVar[int] = 4
    HJ_VURD: ClassVar[int] = 5
    HJ_TEKST: ClassVar[int] = 6
    HJ_UTEN_NAVN: ClassVar[int] = 7
    HJ_UBRUKT: ClassVar[int] = 8
    HJ_FREMDRIFT: ClassVar[int] = 9  # fremdriftstekst (vises i Evaluering og Resultat)
    # Resultat: konklusjon øverst, så tabellen, så sensitivitet
    RES_SUMMARY_FIRST: ClassVar[int] = 5
    RES_SUMMARY_KEYS: ClassVar[tuple[str, ...]] = (
        "leder",
        "margin",
        "robusthet",
        "status",
        "kontroll",
        "fremdrift",
    )
    RES_HEADER: ClassVar[int] = 12
    RES_FIRST_LEV_COL: ClassVar[int] = 4  # D

    def __post_init__(self) -> None:
        for name, value, maximum in (
            ("leverandorer", self.leverandorer, self.MAX_LEVERANDORER),
            ("kriterier", self.kriterier, self.MAX_KRITERIER),
            ("underkriterier", self.underkriterier, self.MAX_UNDERKRITERIER),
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

    @property
    def eval_first(self) -> int:
        return self.EVAL_HEADER + 2

    def eval_group_row(self, j: int) -> int:
        return self.eval_first + j * (self.underkriterier + 1)

    def eval_sub_row(self, j: int, k: int) -> int:
        return self.eval_group_row(j) + 1 + k

    @property
    def eval_last(self) -> int:
        return self.eval_sub_row(self.kriterier - 1, self.underkriterier - 1)

    def eval_score_col(self, i: int) -> int:
        return self.EVAL_FIRST_SCORE_COL + 2 * i

    def eval_note_col(self, i: int) -> int:
        return self.eval_score_col(i) + 1

    @property
    def eval_samlet_col(self) -> int:
        return self.eval_note_col(self.leverandorer - 1) + 1

    @property
    def eval_flag_col(self) -> int:
        return self.eval_samlet_col + 1

    @property
    def eval_weight_col(self) -> int:
        return self.eval_samlet_col + 2

    @property
    def eval_helper_col(self) -> int:
        return self.eval_samlet_col + 3

    # ── Resultat ──
    def res_summary_row(self, key: str) -> int:
        return self.RES_SUMMARY_FIRST + self.RES_SUMMARY_KEYS.index(key)

    def res_row(self, j: int) -> int:
        return self.RES_HEADER + 1 + j

    def res_lev_col(self, i: int) -> int:
        return self.RES_FIRST_LEV_COL + i

    @property
    def res_hidden_col(self) -> int:
        return self.res_lev_col(self.leverandorer)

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
    def sens_title_row(self) -> int:
        return self.res_rank_row + 3

    @property
    def sens_poeng_header(self) -> int:
        return self.sens_title_row + 3

    def sens_poeng_row(self, j: int) -> int:
        return self.sens_poeng_header + 1 + j

    @property
    def sens_vekt_header(self) -> int:
        return self.sens_poeng_row(self.kriterier - 1) + 3

    def sens_vekt_row(self, j: int) -> int:
        return self.sens_vekt_header + 1 + j


# ── Små hjelpere ──


def _col(c: int) -> str:
    return get_column_letter(c)


def _rng(sheet: str, col: int, first: int, last: int) -> str:
    c = _col(col)
    return f"'{sheet}'!${c}${first}:${c}${last}"


def _ref(sheet: str, col: int, row: int) -> str:
    return f"'{sheet}'!${_col(col)}${row}"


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


def _hint(ws: Worksheet, row: int, text: str) -> None:
    ws.cell(row, 1, text).font = _font(italic=True, color=INK_MUTED, size=10)


def _sheet_defaults(ws: Worksheet, tab: str | None = WIRE_STRONG) -> None:
    """Uten rutenett: skillelinjene og vektlinjen skal bære strukturen."""
    ws.sheet_view.showGridLines = False
    if tab:
        ws.sheet_properties.tabColor = tab


def _protect(ws: Worksheet) -> None:
    """Beskytt formler uten passord. Kolonnebredde og radhøyde kan fortsatt endres."""
    ws.protection.sheet = True
    ws.protection.formatColumns = False
    ws.protection.formatRows = False
    ws.protection.formatCells = False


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


def _font_rule(
    ws: Worksheet, rng: str, expr: str, color: str, bold: bool | None = None
) -> None:
    ws.conditional_formatting.add(
        rng,
        FormulaRule(formula=[expr], font=Font(color=color, bold=bold), stopIfTrue=True),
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


def _number_validation(
    ws: Worksheet,
    rng: str,
    low: float,
    high: float | None,
    message: str,
    *,
    whole: bool = False,
    prompt: str | None = None,
) -> None:
    kind = "whole" if whole else "decimal"
    if high is None:
        dv = DataValidation(type=kind, operator="greaterThanOrEqual", formula1=str(low))
    else:
        dv = DataValidation(
            type=kind, operator="between", formula1=str(low), formula2=str(high)
        )
    _validation(ws, rng, dv, message, prompt=prompt)


# ── Navngitte områder ──


def _define_names(wb: Workbook, layout: Layout) -> None:
    lev = (layout.lev_row(0), layout.lev_last)
    krit = (layout.krit_row(0), layout.krit_last)
    names = {
        "LevNavn": _rng(ARK_OPPSETT, 1, *lev),
        "LevGyldigPris": _rng(ARK_OPPSETT, 4, *lev),
        "LavestePris": _ref(ARK_OPPSETT, 2, layout.pb_row),
        "KritNavn": _rng(ARK_KRITERIER, 1, *krit),
        "KritType": _rng(ARK_KRITERIER, 2, *krit),
        "KritVekt": _rng(ARK_KRITERIER, 3, *krit),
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

    _number_validation(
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
    ws.column_dimensions[_col(sc)].width = 8
    ws.column_dimensions[_col(sc + 1)].width = 56
    ws.freeze_panes = ws.cell(layout.LEV_HEADER + 1, 1)
    _sheet_defaults(ws)
    _print_setup(ws)
    _protect(ws)


# ── Ark: Kriterier ──


def _build_kriterier(
    wb: Workbook, layout: Layout, eval_sheet: str = ARK_EVALUERING
) -> None:
    ws = wb.create_sheet(ARK_KRITERIER)
    m = layout.underkriterier
    _title(
        ws,
        "Tildelingskriterier",
        layout,
        f"Kriterievektene skal summere til 100. Velg antall underkriterier (0–{m}); "
        "0 betyr at kriteriet vurderes samlet.",
    )

    headers = (
        "Kriterium",
        "Type",
        "Vekt (%)",
        "Underkriterier",
        "Sum undervekt",
        "Kontroll",
    )
    for c, label in enumerate(headers, start=1):
        _style_header(
            ws.cell(layout.KRIT_HEADER, c, label),
            align="right" if c in (3, 4, 5) else "left",
            border=Border(left=_WIRE, bottom=_WIRE_STRONG) if c == 6 else B_HEAD,
        )
    ws.cell(layout.KRIT_HEADER, 6).alignment = Alignment(vertical="bottom", indent=1)

    first, last = layout.krit_row(0), layout.krit_last

    for j in range(layout.kriterier):
        r = layout.krit_row(j)
        _style_input(ws.cell(r, 1), border=B_SPINE, bold=True)
        _style_input(ws.cell(r, 2))
        _style_input(ws.cell(r, 3), data=True, number_format="0.0")
        _style_input(ws.cell(r, 4), data=True, number_format="0")
        name, typ, vekt, ant, subsum = f"A{r}", f"B{r}", f"C{r}", f"D{r}", f"E{r}"
        # Sum av oppgitte undervekter, hentet fra kriterieraden i Evaluering
        wsum = _ref(eval_sheet, layout.eval_weight_col, layout.eval_group_row(j))
        _style_calc(
            ws.cell(
                r,
                5,
                f'=IF(OR({name}="",{typ}="{TYPE_PRIS}",N({ant})<1),"",{wsum})',
            ),
            data=True,
            number_format="0.0",
        )
        kontroll = (
            f'=IF({name}="",IF(OR(N({vekt})>0,N({ant})>0),"Mangler navn",""),'
            f'IF(SUMPRODUCT(--(KritNavn={name}))>1,"Navnet er brukt flere ganger",'
            f'IF({typ}="","Velg type",'
            f'IF(N({vekt})<=0,"Mangler vekt",'
            f'IF({typ}="{TYPE_PRIS}","OK – prispoeng fra Oppsett",'
            f'IF(N({ant})<1,"OK – vurderes samlet",'
            f'IF(N({subsum})=0,"OK – lik vekt på underkriteriene",'
            f'IF(OR(N({ant})=1,ROUND({subsum},6)=100),"OK",'
            f'"Undervekter summerer til "&ROUND({subsum},2)&" (skal være 100)"))))))))'
        )
        _style_calc(ws.cell(r, 6, kontroll), color=INK_MUTED, border=B_SEP)
        ws.cell(r, 6).alignment = Alignment(vertical="top", indent=1)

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
            6,
            f'=IF(COUNTA(A{first}:A{last})=0,"{LEGG_INN_KRITERIER}",'
            f'IF(ROUND(C{s},6)=100,"OK","Kriterievektene summerer til "&ROUND(C{s},2)&" (skal være 100)"))',
        ),
        bold=True,
        border=B_TOTAL,
        fill=FELT_ACTIVE,
    )
    ws.cell(s, 6).alignment = Alignment(indent=1)
    for c in (2, 4, 5):
        _style_calc(ws.cell(s, c), border=B_TOTAL, fill=FELT_ACTIVE)

    _validation(
        ws,
        f"B{first}:B{last}",
        DataValidation(type="list", formula1=f'"{TYPE_KVALITET},{TYPE_PRIS}"'),
        f"Velg {TYPE_KVALITET} eller {TYPE_PRIS}.",
        title="Ugyldig type",
    )
    _number_validation(ws, f"C{first}:C{last}", 0, 100, "Vekt må være mellom 0 og 100.")
    _number_validation(
        ws,
        f"D{first}:D{last}",
        0,
        m,
        f"Antall underkriterier må være et heltall mellom 0 og {m}.",
        whole=True,
        prompt=f"0 = kriteriet vurderes samlet. 1–{m} = antall underkriterier.",
    )

    _warn_rule(
        ws,
        f"F{first}:F{s}",
        f'AND(F{first}<>"",LEFT(F{first},2)<>"OK",F{first}<>"{LEGG_INN_KRITERIER}")',
    )
    _weight_bars(ws, f"C{first}:C{last}")

    for letter, width in zip("ABCDEF", (36, 12, 14, 15, 15, 40)):
        ws.column_dimensions[letter].width = width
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

    n, m = layout.leverandorer, layout.underkriterier
    first, last = layout.eval_first, layout.eval_last
    h, sh = layout.EVAL_HEADER, layout.eval_sub_header
    samlet = layout.eval_samlet_col
    fc, wc, hc = layout.eval_flag_col, layout.eval_weight_col, layout.eval_helper_col
    FL, WL, HL = _col(fc), _col(wc), _col(hc)
    SA = _col(samlet)
    score_cols = [_col(layout.eval_score_col(i)) for i in range(n)]
    note_cols = [_col(layout.eval_note_col(i)) for i in range(n)]
    tot_vekt = 'SUMPRODUCT(--(KritNavn<>""),KritVekt)'

    for c, label in enumerate(("Nr", "Kriterium", "Vekt (%)", "Andel (%)"), start=1):
        _style_header(ws.cell(sh, c, label), align="left" if c <= 2 else "right")

    # Leverandørblokker: navn over Poeng + Begrunnelse, skilt med sterkere linje.
    for i in range(n):
        sc, nc = layout.eval_score_col(i), layout.eval_note_col(i)
        name_cell = ws.cell(h, sc, _lev_header_formula(layout, i))
        _style_header(name_cell, upper=False, border=Border(left=_WIRE_STRONG))
        _ghost_unnamed(ws, name_cell.coordinate, i)
        _style_header(ws.cell(sh, sc, "Poeng"), align="center", border=B_HEAD_BLOCK)
        _style_header(ws.cell(sh, nc, "Begrunnelse"))
        ws.column_dimensions[_col(sc)].width = 8
        ws.column_dimensions[_col(nc)].width = 50
    _style_header(ws.cell(sh, samlet, "Samlet vurdering"), border=B_HEAD_BLOCK)
    ws.column_dimensions[SA].width = 50

    group_rows: list[int] = []
    sub_ranges: list[str] = []
    for j in range(layout.kriterier):
        kr = layout.krit_row(j)
        NAME, TYPE = _ref(ARK_KRITERIER, 1, kr), _ref(ARK_KRITERIER, 2, kr)
        KVEKT, ANT = _ref(ARK_KRITERIER, 3, kr), _ref(ARK_KRITERIER, 4, kr)
        g = layout.eval_group_row(j)
        s1, sm = layout.eval_sub_row(j, 0), layout.eval_sub_row(j, m - 1)
        group_rows.append(g)
        sub_ranges.append(f"{s1}:{sm}")

        def sub(col: str, s1: int = s1, sm: int = sm) -> str:
            return f"${col}${s1}:${col}${sm}"

        # ── Kriterierad ──
        _style_calc(
            ws.cell(g, 1, f'=IF({NAME}="","",{j + 1})'),
            data=True,
            bold=True,
            border=B_SPINE_GROUP,
            fill=VEKT_BG,
            align="left",
        )
        _style_calc(
            ws.cell(g, 2, f'=IF({NAME}="","",{NAME})'),
            bold=True,
            border=B_GROUP,
            fill=VEKT_BG,
            wrap=True,
        )
        _style_calc(
            ws.cell(g, 3, f'=IF({NAME}="","",N({KVEKT}))'),
            data=True,
            number_format="0.0",
            border=B_GROUP,
            fill=VEKT_BG,
        )
        _style_calc(
            ws.cell(
                g,
                4,
                f'=IF(OR({NAME}="",{tot_vekt}=0),"",N({KVEKT})/{tot_vekt}*100)',
            ),
            data=True,
            number_format=FMT_PCT,
            bold=True,
            border=B_GROUP,
            fill=VEKT_BG,
        )
        for i in range(n):
            lev = _lev_name_ref(layout, i)
            pris = _ref(ARK_OPPSETT, 3, layout.lev_row(i))
            s = score_cols[i]
            score = (
                f'=IF(OR({NAME}="",{lev}=""),"",IF({TYPE}="{TYPE_PRIS}",{pris},'
                f'IF(COUNTIFS({sub(FL)},{FLAG_SUB_AKTIV},{sub(s)},"<>")=0,"",'
                f'IFERROR(SUMPRODUCT({sub(WL)},{sub(s)})/SUM({sub(WL)}),""))))'
            )
            _style_calc(
                ws.cell(g, layout.eval_score_col(i), score),
                data=True,
                number_format=FMT_SCORE,
                bold=True,
                border=B_BLOCK_GROUP,
                fill=VEKT_BG,
                align="center",
            )
            # Begrunnelse for hele kriteriet (overordnet vurdering per leverandør)
            _style_input(ws.cell(g, layout.eval_note_col(i)), wrap=True, border=B_GROUP)
        _style_input(ws.cell(g, samlet), wrap=True, border=B_BLOCK_GROUP)
        ws.cell(
            g,
            fc,
            f'=IF({NAME}="",{FLAG_KRIT_UBRUKT},IF(OR({TYPE}="{TYPE_PRIS}",N({ANT})<1),'
            f"{FLAG_KRIT_ENKEL},{FLAG_KRIT_VURDERES}))",
        )
        # Sum av oppgitte undervekter i aktive rader (0 = lik vekt)
        ws.cell(g, wc, f"=SUMPRODUCT(--({sub(FL)}={FLAG_SUB_AKTIV}),{sub('C')})")

        # ── Underkriterierader ──
        for k in range(m):
            r = layout.eval_sub_row(j, k)
            ws.cell(
                r,
                fc,
                f'=IF(OR({NAME}="",{TYPE}="{TYPE_PRIS}"),{FLAG_SUB_INAKTIV},'
                f"IF({k + 1}<=MAX(1,MIN(N({ANT}),{m})),{FLAG_SUB_AKTIV},{FLAG_SUB_INAKTIV}))",
            )
            ws.cell(
                r,
                wc,
                f"=IF(${FL}{r}<>{FLAG_SUB_AKTIV},0,IF(${WL}${g}=0,1,N(C{r})))",
            )
            _style_calc(
                ws.cell(
                    r,
                    1,
                    f'=IF(${FL}{r}<>{FLAG_SUB_AKTIV},"",IF(N({ANT})<1,"–","{j + 1}.{k + 1}"))',
                ),
                data=True,
                color=INK_MUTED,
                border=B_SPINE_SUB,
                align="left",
            )
            _style_input(ws.cell(r, 2), wrap=True)
            _style_input(ws.cell(r, 3), data=True, number_format="0.0")
            _style_calc(
                ws.cell(
                    r,
                    4,
                    f'=IF(OR(${FL}{r}<>{FLAG_SUB_AKTIV},$D${g}="",SUM({sub(WL)})=0),"",'
                    f"$D${g}*${WL}{r}/SUM({sub(WL)}))",
                ),
                data=True,
                number_format=FMT_PCT,
            )
            for i in range(n):
                _style_input(
                    ws.cell(r, layout.eval_score_col(i)),
                    data=True,
                    border=B_BLOCK,
                    align="center",
                )
                _style_input(ws.cell(r, layout.eval_note_col(i)), wrap=True)
            _style_calc(ws.cell(r, samlet), border=B_BLOCK, fill=CANVAS)

    for col in (FL, WL, HL):
        ws.column_dimensions[col].hidden = True

    # ── Skjulte hjelpetall (Fremdrift, Status, Kontroller) ──
    fl_rng = f"${FL}${first}:${FL}${last}"

    def col_rng(c: str) -> str:
        return f"${c}${first}:${c}${last}"

    def per_lev(fn) -> str:
        return "+".join(
            fn(_lev_name_ref(layout, i), col_rng(score_cols[i]), col_rng(note_cols[i]))
            for i in range(n)
        )

    named = 'COUNTIF(LevNavn,"<>")'
    lens = "+".join(
        [f"LEN({col_rng(c)})" for c in ("B", "C", *score_cols, *note_cols, SA)]
    )
    helpers = {
        layout.HJ_TOTAL: f"=COUNTIF({fl_rng},{FLAG_SUB_AKTIV})*{named}",
        layout.HJ_POENG: "="
        + per_lev(
            lambda nm, s, _n: f'({nm}<>"")*COUNTIFS({fl_rng},{FLAG_SUB_AKTIV},{s},"<>")'
        ),
        layout.HJ_BEGR: "="
        + per_lev(
            lambda nm, _s, nt: (
                f'({nm}<>"")*COUNTIFS({fl_rng},{FLAG_SUB_AKTIV},{nt},"?*")'
            )
        ),
        layout.HJ_VURD_TOTAL: f"=COUNTIF({fl_rng},{FLAG_KRIT_VURDERES})*{named}",
        layout.HJ_VURD: "="
        + per_lev(
            lambda nm, _s, nt: (
                f'({nm}<>"")*COUNTIFS({fl_rng},{FLAG_KRIT_VURDERES},{nt},"?*")'
            )
        ),
        layout.HJ_TEKST: "="
        + per_lev(
            lambda _nm, s, _n: (
                f"SUMPRODUCT(--({fl_rng}={FLAG_SUB_AKTIV}),--ISTEXT({s}))"
            )
        ),
        layout.HJ_UTEN_NAVN: "="
        + per_lev(
            lambda nm, s, _n: f'({nm}="")*COUNTIFS({fl_rng},{FLAG_SUB_AKTIV},{s},"<>")'
        ),
        layout.HJ_UBRUKT: f"=SUMPRODUCT((({fl_rng}={FLAG_SUB_INAKTIV})"
        f"+({fl_rng}={FLAG_KRIT_UBRUKT}))*(({lens})>0))",
    }
    for row, formula in helpers.items():
        ws.cell(row, hc, formula)

    def hj(row: int) -> str:
        return f"${HL}${row}"

    ws.cell(
        layout.HJ_FREMDRIFT,
        hc,
        f'=IF({hj(layout.HJ_TOTAL)}=0,"{INGEN_RADER}",'
        f'{hj(layout.HJ_POENG)}&" av "&{hj(layout.HJ_TOTAL)}&" poeng · "'
        f'&{hj(layout.HJ_BEGR)}&" av "&{hj(layout.HJ_TOTAL)}&" begrunnelser"'
        f'&IF({hj(layout.HJ_VURD_TOTAL)}=0,""," · "&{hj(layout.HJ_VURD)}&" av "'
        f'&{hj(layout.HJ_VURD_TOTAL)}&" kriterievurderinger"))',
    )
    # Tekst i A flyter over de tomme cellene til høyre (Nr-kolonnen er smal)
    progress = ws.cell(
        layout.EVAL_STATUS, 1, f'="Fremdrift: "&{hj(layout.HJ_FREMDRIFT)}'
    )
    progress.font = _font(bold=True, color=VEKT)

    # ── Validering ──
    _number_validation(ws, f"C{first}:C{last}", 0, 100, "Vekt må være mellom 0 og 100.")
    score_rng = " ".join(f"{c}{first}:{c}{last}" for c in score_cols)
    note_rng = " ".join(f"{c}{first}:{c}{last}" for c in note_cols)
    _number_validation(
        ws,
        score_rng,
        0,
        10,
        "Poeng må være mellom 0 og 10.",
        prompt="0–10 etter poengskalaen i Oppsett. Begrunn i kolonnen til høyre.",
    )

    # ── Formatering. Rekkefølgen er prioritet: tidligere regel vinner. ──
    table = f"A{first}:{SA}{last}"
    unused = f"OR(${FL}{first}={FLAG_SUB_INAKTIV},${FL}{first}={FLAG_KRIT_UBRUKT})"
    # Innhold i rader som ikke er i bruk regnes ikke med – marker det
    _warn_rule(ws, table, f"AND({unused},LEN(A{first})>0)")
    # Rader som ikke er i bruk dempes
    ws.conditional_formatting.add(
        table,
        FormulaRule(
            formula=[unused],
            font=Font(color=INK_GHOST),
            fill=_fill(CANVAS),
            stopIfTrue=True,
        ),
    )
    s0, n0 = f"{score_cols[0]}{first}", f"{note_cols[0]}{first}"
    active = f"${FL}{first}={FLAG_SUB_AKTIV}"
    # Poeng og begrunnelse hører sammen: marker den som mangler
    _warn_rule(ws, score_rng, f"AND({active},ISTEXT({s0}))")
    _warn_rule(ws, score_rng, f'AND({active},{s0}="",LEN(TRIM({n0}))>0)')
    _warn_rule(ws, note_rng, f"AND({active},ISNUMBER({s0}),LEN(TRIM({n0}))=0)")
    row_cells = ",".join(f"${c}{first}" for c in score_cols)
    _score_rules(ws, score_rng, s0, row_cells)
    _weight_bars(ws, " ".join(f"D{g}" for g in group_rows))
    _weight_bars(ws, " ".join(f"D{rr.replace(':', ':D')}" for rr in sub_ranges))

    for letter, width in zip("ABCD", (6, 34, 9, 10)):
        ws.column_dimensions[letter].width = width
    ws.freeze_panes = ws.cell(first, layout.EVAL_FIRST_SCORE_COL)
    ws.sheet_view.zoomScale = 90
    _sheet_defaults(ws)
    # Én leverandør per side, med kriteriekolonnene gjentatt
    _print_setup(
        ws,
        title_rows=f"1:{sh}",
        title_cols="A:D",
        col_breaks=tuple(layout.eval_note_col(i) for i in range(n)),
        scale=90,
    )
    _protect(ws)
    return ws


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
    n = layout.leverandorer

    h = layout.RES_HEADER
    for c, label in enumerate(("Kriterium", "Type", "Vekt (%)"), start=1):
        _style_header(ws.cell(h, c, label), align="right" if c == 3 else "left")
    lev_cols = [layout.res_lev_col(i) for i in range(n)]
    for i, c in enumerate(lev_cols):
        cell = ws.cell(h, c, _lev_header_formula(layout, i))
        _style_header(cell, align="right")
        _ghost_unnamed(ws, cell.coordinate, i)
        ws.column_dimensions[_col(c)].width = 14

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
            src = _ref(eval_sheet, layout.eval_score_col(i), layout.eval_group_row(j))
            _style_calc(
                ws.cell(r, c, f'=IF(OR($A{r}="",{src}=""),"",{src})'),
                data=True,
                number_format=FMT_SCORE,
            )

    t, rk = layout.res_total_row, layout.res_rank_row
    lc_first, lc_last = _col(lev_cols[0]), _col(lev_cols[-1])
    totals = f"${lc_first}${t}:${lc_last}${t}"
    for c in range(1, 4):
        _style_calc(ws.cell(t, c), border=B_TOTAL, fill=FELT_ACTIVE)
        _style_calc(ws.cell(rk, c))
    ws.cell(t, 1).value = "Totalscore"
    ws.cell(t, 1).font = _font(bold=True)
    ws.cell(rk, 1).value = "Rangering"
    ws.cell(rk, 1).font = _font(bold=True)
    for i, c in enumerate(lev_cols):
        L = _col(c)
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

    # Skjult: indeks for høyest rangerte og sum kriterievekter (brukes av sensitivitet)
    xc = layout.res_hidden_col
    XL = _col(xc)
    ws.cell(t, xc, f'=IF(COUNT({totals})=0,"",MATCH(MAX({totals}),{totals},0))')
    ws.cell(rk, xc, f"=SUM($C${first}:$C${last})")
    ws.column_dimensions[XL].hidden = True
    IDX, SW = f"${XL}${t}", f"${XL}${rk}"

    # ── Konklusjon øverst: det man kommer til arket for – ærlig om tilstanden ──
    row_of = layout.res_summary_row
    kontroll_cell = f"$B${row_of('kontroll')}"
    status_cell = f"$B${row_of('status')}"
    margin_cell = f"$B${row_of('margin')}"
    krit_kontroll = _rng(ARK_KRITERIER, 6, layout.krit_row(0), layout.krit_last)
    krit_sum = _ref(ARK_KRITERIER, 6, layout.krit_sum_row)

    def hj(row: int) -> str:
        return _ref(eval_sheet, layout.eval_helper_col, row)

    mangler = (
        f"(({hj(layout.HJ_TOTAL)}-{hj(layout.HJ_POENG)})"
        f"+({hj(layout.HJ_TOTAL)}-{hj(layout.HJ_BEGR)})"
        f"+({hj(layout.HJ_VURD_TOTAL)}-{hj(layout.HJ_VURD)}))"
    )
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
    robusthet = (
        f'=IF({margin_cell}="","",IF({margin_cell}>={ROBUST[0]},"{ROBUST[1]}",'
        f'IF({margin_cell}>={MODERAT[0]},"{MODERAT[1]}","{SAARBART}")))'
    )
    status = (
        f'=IF(OR(COUNTA(KritNavn)=0,COUNTIF(LevNavn,"<>")=0),"{STATUS_IKKE_STARTET}",'
        f'IF({kontroll_cell}<>"OK","{STATUS_AVVIK}",'
        f'IF({mangler}>0,"Foreløpig – "&{mangler}&" felt mangler (se Fremdrift)",'
        f'"{STATUS_KOMPLETT}")))'
    )
    kontroller = (
        f'=IF(COUNTA(KritNavn)=0,"{LEGG_INN_KRITERIER}",'
        f"IF(NOT({krit_ok}),{_link(ARK_KRITERIER, 'A1', KONTROLL_KRITERIER)},"
        f"IF({pris_mangler}>0,{_link(ARK_OPPSETT, f'A{layout.LEV_HEADER}', KONTROLL_PRIS)},"
        f"IF({hj(layout.HJ_TEKST)}>0,{_link(eval_sheet, 'A1', KONTROLL_TEKST)},"
        f"IF({hj(layout.HJ_UTEN_NAVN)}>0,{_link(eval_sheet, 'A1', KONTROLL_UTEN_NAVN)},"
        f"IF({hj(layout.HJ_UBRUKT)}>0,{_link(eval_sheet, 'A1', KONTROLL_UBRUKT)},"
        f'"OK"))))))'
    )
    summary = {
        "leder": ("Høyest rangert", leder, {"size": 16, "color": VEKT}),
        "margin": (
            "Margin til nr. 2",
            f'=IFERROR(LARGE({totals},1)-LARGE({totals},2),"")',
            {"data": True},
        ),
        "robusthet": ("Robusthet", robusthet, {}),
        "status": ("Status", status, {}),
        "kontroll": ("Kontroller", kontroller, {}),
        "fremdrift": (
            "Fremdrift",
            f"={_ref(eval_sheet, layout.eval_helper_col, layout.HJ_FREMDRIFT)}",
            {},
        ),
    }
    for key in layout.RES_SUMMARY_KEYS:
        label, formula, style = summary[key]
        row = row_of(key)
        _label(ws, row, 1, label, color=INK_SECONDARY)
        cell = ws.cell(row, 2, formula)
        cell.font = _font(bold=True, **style)
        cell.alignment = Alignment(horizontal="left", vertical="center")
        if key == "margin":
            cell.number_format = FMT_TOTAL
    ws.row_dimensions[row_of("leder")].height = 24

    kc, stc, rbc = (f"B{row_of(k)}" for k in ("kontroll", "status", "robusthet"))
    _warn_rule(ws, kc, f'AND({kc}<>"",{kc}<>"OK",{kc}<>"{LEGG_INN_KRITERIER}")')
    _warn_rule(ws, stc, f'{stc}="{STATUS_AVVIK}"')
    _font_rule(ws, stc, f'{stc}="{STATUS_KOMPLETT}"', SCORE_HIGH)
    _font_rule(ws, stc, f'{stc}<>"{STATUS_KOMPLETT}"', INK_MUTED)
    _font_rule(ws, rbc, f'{rbc}="{ROBUST[1]}"', SCORE_HIGH)
    _font_rule(ws, rbc, f'{rbc}="{MODERAT[1]}"', SCORE_MID)
    _font_rule(ws, rbc, f'{rbc}="{SAARBART}"', SCORE_LOW)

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

    _build_sensitivitet(ws, layout, lev_cols, totals, IDX, SW)

    ws.column_dimensions["A"].width = 32
    ws.column_dimensions["B"].width = 12
    ws.column_dimensions["C"].width = 14
    ws.freeze_panes = ws.cell(h + 1, layout.RES_FIRST_LEV_COL)
    _sheet_defaults(ws, tab=VEKT)
    # Bare tittel og kontekst gjentas; sensitiviteten starter på ny side
    _print_setup(ws, title_rows="1:3")
    ws.row_breaks.append(Break(id=layout.sens_title_row - 1))
    _protect(ws)


def _build_sensitivitet(
    ws: Worksheet,
    layout: Layout,
    lev_cols: list[int],
    totals: str,
    IDX: str,
    SW: str,
) -> None:
    """Vippepunkter mellom høyest rangerte og hver utfordrer (som sensitivity.svelte.ts)."""
    lc_first, lc_last = _col(lev_cols[0]), _col(lev_cols[-1])
    t = layout.res_total_row

    ws.cell(layout.sens_title_row, 1, "Sensitivitet").font = _font(bold=True, size=13)
    _hint(
        ws,
        layout.sens_title_row + 1,
        "Hvor stabil er rangeringen? Tallene sammenligner hver leverandør med den høyest rangerte.",
    )

    tables = (
        (
            layout.sens_poeng_header,
            layout.sens_poeng_row,
            "Poeng som må til",
            "Økning i kriteriescore som gir likt med høyest rangerte",
            FMT_DELTA,
        ),
        (
            layout.sens_vekt_header,
            layout.sens_vekt_row,
            "Vekt som snur",
            "Kriterievekt (%) der rekkefølgen snur, når de andre vektene holdes fast",
            "0",
        ),
    )
    for header_row, row_fn, title, hint, fmt in tables:
        _hint(ws, header_row - 1, hint)
        _style_header(ws.cell(header_row, 1, title))
        _style_header(ws.cell(header_row, 2))
        _style_header(ws.cell(header_row, 3, "Vekt (%)"), align="right")
        for i, c in enumerate(lev_cols):
            cell = ws.cell(header_row, c, _lev_header_formula(layout, i))
            _style_header(cell, align="right")
            _ghost_unnamed(ws, cell.coordinate, i)

        for j in range(layout.kriterier):
            r = row_fn(j)
            rr = layout.res_row(j)
            _style_calc(ws.cell(r, 1, f'=IF($A${rr}="","",$A${rr})'), border=B_SPINE)
            _style_calc(ws.cell(r, 2, f'=IF($A${rr}="","",$B${rr})'), color=INK_MUTED)
            _style_calc(
                ws.cell(r, 3, f'=IF($A${rr}="","",$C${rr})'),
                data=True,
                number_format="0.0",
            )
            w = f"N($C${rr})"
            s_lead = f"N(INDEX(${lc_first}${rr}:${lc_last}${rr},{IDX}))"
            t_lead = f"INDEX({totals},{IDX})"
            for i, c in enumerate(lev_cols):
                L = _col(c)
                s_i, t_i = f"N({L}${rr})", f"{L}${t}"
                guard = f'OR($A${rr}="",{t_i}="",{IDX}="",{w}=0)'
                if fmt == FMT_DELTA:
                    # Δ = margin · Σvekt / vekt; pris kan ikke endres med poeng
                    delta = f"({t_lead}-{t_i})*{SW}/{w}"
                    formula = (
                        f'=IF(OR({guard},$B${rr}="{TYPE_PRIS}"),"",IF({IDX}={i + 1},"–",'
                        f'IF({s_i}+{delta}>10,"{IKKE_MULIG}",{delta})))'
                    )
                else:
                    # Som appen: w = (andre_i − andre_leder) / (s_leder − s_i)
                    other_i = f"({t_i}*{SW}-{w}*{s_i})"
                    other_l = f"({t_lead}*{SW}-{w}*{s_lead})"
                    flip = f"({other_i}-{other_l})/({s_lead}-{s_i})"
                    formula = (
                        f'=IF({guard},"",IF({IDX}={i + 1},"–",'
                        f'IF(ABS({s_lead}-{s_i})<0.0001,"",'
                        f'IF(AND({flip}>=0,{flip}<=100),{flip},""))))'
                    )
                _style_calc(
                    ws.cell(r, c, formula), data=True, number_format=fmt, align="right"
                )

        first, last = row_fn(0), row_fn(layout.kriterier - 1)
        rng = f"{lc_first}{first}:{lc_last}{last}"
        a = f"{lc_first}{first}"
        if fmt == FMT_DELTA:
            # Under ett poeng: sårbart
            _font_rule(ws, rng, f"AND(ISNUMBER({a}),{a}<1)", SCORE_LOW, bold=True)
        else:
            # Innen 10 prosentpoeng fra dagens vekt: sårbart
            _font_rule(
                ws,
                rng,
                f"AND(ISNUMBER({a}),ABS({a}-$C{first})<10)",
                SCORE_LOW,
                bold=True,
            )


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
        (
            f"2. Kriterier: legg inn tildelingskriteriene med type ({TYPE_KVALITET}/{TYPE_PRIS}), vekt og antall underkriterier. "
            "Vektene skal summere til 100. Antall 0 betyr at kriteriet vurderes samlet på én rad."
        ),
        ARK_KRITERIER,
    ),
    (
        "p",
        (
            "3. Evaluering: hvert kriterium har sin blokk. Skriv navn og vekt på underkriteriene, gi poeng 0–10 og begrunnelse per leverandør. "
            "På kriterieraden skriver du begrunnelse for hele kriteriet per leverandør, og samlet vurdering på tvers."
        ),
        ARK_EVALUERING,
    ),
    (
        "p",
        "4. Resultat: beregnes automatisk. Resultatet er foreløpig til Status viser Komplett og Kontroller viser OK.",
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
        "Kriteriescore = vektet snitt av underkriteriene. Undervektene normaliseres. Er ingen undervekter oppgitt, vektes underkriteriene likt.",
        None,
    ),
    ("p", "Totalscore = Σ(kriteriescore · kriterievekt) / Σ kriterievekter.", None),
    (
        "p",
        "Tomme poengceller teller som 0. Derfor står resultatet som foreløpig til alle poeng og begrunnelser er fylt inn.",
        None,
    ),
    ("p", "Ved lik totalscore får leverandørene samme rangering.", None),
    (
        "p",
        "Andel viser hvor mye hvert kriterium og underkriterium utgjør av totalscoren.",
        None,
    ),
    ("h", "Sensitivitet", None),
    (
        "p",
        f"Robusthet etter margin til nr. 2: {ROBUST[1].lower()} ≥ {ROBUST[0]}, {MODERAT[1].lower()} ≥ {MODERAT[0]}, ellers {SAARBART.lower()}.",
        None,
    ),
    (
        "p",
        (
            "Poeng som må til: hvor mye en leverandør må øke kriteriescoren på ett kriterium for å ta igjen høyest rangerte. "
            f"«{IKKE_MULIG}» betyr at det krever mer enn 10 poeng. Under 1 poeng er markert."
        ),
        None,
    ),
    (
        "p",
        "Vekt som snur: kriterievekten der rekkefølgen snur når de andre vektene holdes fast. Innen 10 prosentpoeng fra dagens vekt er markert.",
        None,
    ),
    ("h", "Lesehjelp", None),
    (
        "p",
        "Hvite celler fylles inn. Grå celler beregnes og er låst. Tonede rader er kriterier.",
        None,
    ),
    (
        "p",
        "Teal kant markerer kriteriene, og teal stolper viser vekt. Rader som ikke er i bruk er dempet og regnes ikke med.",
        None,
    ),
    (
        "p",
        "Poengtall farges grønt (≥ 7), oliven (4–7) eller brunt (< 4). Høyeste poeng i hver rad har tonet bakgrunn.",
        None,
    ),
    (
        "p",
        "Gul markering betyr at noe må rettes, f.eks. poeng uten begrunnelse, begrunnelse uten poeng, pris som mangler, eller innhold i en rad som ikke er i bruk.",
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
        "Flere underkriterier enn malen har plass til: lag en ny mal med flere (--underkriterier).",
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
            "Utskrift: Evaluering skrives med én leverandør per side, med kriteriene gjentatt. "
            "Kriterier, Evaluering og Resultat viser anskaffelse, referanse og evaluator øverst; alle sider har arknavn og sidetall nederst."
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
    _build_resultat(wb, layout, ARK_EVALUERING)
    _build_metode(wb)
    _define_names(wb, layout)
    wb.active = 0
    return wb
