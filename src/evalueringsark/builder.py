"""Bygger en blank Excel-mal for tilbudsevaluering (poengmodell).

Malen følger de samme reglene som evalueringsarbeidsflaten i appen
(`src/frontend/src/lib/stores/evaluation-computations.ts`):

- Prispoeng: 10 − 10·(Pe − Pb)/Pb, begrenset til [0, 10]. Pb er laveste pris > 0.
- Kriteriescore: vektet snitt av underkriteriene. Undervektene normaliseres.
  Er ingen undervekter oppgitt, vektes underkriteriene likt.
- Totalscore: Σ(kriteriescore · kriterievekt) / Σ kriterievekter.
- Tomme poeng teller som 0.

Avvik fra appen: ved lik totalscore får leverandørene samme rangering (RANK),
mens appen gir fortløpende rangering etter sortering. Kriteriescore, totalscore
og margin rundes til 9 desimaler, slik at matematisk like totaler faktisk blir
like i Excel og ikke skilles av flyttallsstøy.

Evalueringsarket er bygget i blokker, én per kriterium, som matrisen i appen:
en kriterierad (navn og vekt hentet fra Kriterier, kriteriescore og begrunnelse
for hele kriteriet per leverandør) og et valgt antall underkriterierader.
Antall velges per kriterium i Kriterier; rader utover antallet dempes og
regnes ikke med. Hver vurdering har ett sted å skrive begrunnelsen:
- 0 underkriterier: kriteriet vurderes samlet på én rad.
- 1 underkriterium: begrunnelsen på underkriteriet er kriteriets begrunnelse.
- 2 eller flere: begrunnelse per underkriterium og for hele kriteriet.
Samlet vurdering på tvers av leverandørene skrives i Resultat, ved siden av
alle kriteriescorene den bygger på.

Sensitiviteten i Resultat følger `sensitivity.svelte.ts`: robusthet etter
margin, og vekt som snur rangeringen mellom høyest rangerte og hver utfordrer.
I tillegg vises hvor mange poeng utfordreren må hente på hvert kriterium, og
det nærmeste vippepunktet løftes opp i konklusjonen.

Alle resultater er formler, slik at arket regner selv når evaluator fyller inn.
Fordi tomme poeng teller som 0, sier Resultat «foreløpig» til alt er utfylt, og
Kontroller fanger feil som ellers ville gitt stille feil rangering.

Flere evaluatorer er forberedt, ikke bygget: `build_evaluering_sheet`,
Kriterier og Resultat tar arknavn, men aggregering på tvers av evaluatorark
må legges til.

Visuelt følger malen strukturen i «Analysebordet» (`.interface-design/system.md`):
kun kantlinjer for dybde, én aksentfarge, og vektlinjen (venstrekant på kriterier
+ vektstolper) som signatur. Paletten er inspirert av Punkt, Oslo kommunes
designsystem: mørk blå tekst, lyse grå flater, Oslo-blå vektstolper og blekblå
kriterierader.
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
INGEN_RADER = "Legg inn kriterier i Kriterier først"
BARE_PRIS = "Bare pris – ingen poeng å gi"
DELT_FORSTEPLASS = "Delt førsteplass – se rangering"
FORELOPIG = " (foreløpig)"
IKKE_MULIG = "ikke mulig"
INGEN_VIPP = "ingen"
INGEN_KAN_TA_IGJEN = "Ingen kan ta igjen med poeng på ett kriterium"
STABIL = "Stabil – én leverandør"
KONTROLL_KRITERIER = "Avvik i Kriterier →"
KONTROLL_PRIS = "Leverandør mangler gyldig pris →"
KONTROLL_TEKST = "Poeng lagt inn som tekst →"
KONTROLL_UTEN_NAVN = "Innhold hos leverandør uten navn →"
KONTROLL_UBRUKT = "Innhold i felt som ikke er i bruk →"
SAMLET_RAD = "–"  # Nr på raden når kriteriet vurderes samlet

# Robusthet etter margin, som i appen (sensitivity.svelte.ts)
ROBUST = (0.5, "Robust")
MODERAT = (0.2, "Moderat robust")
SAARBART = "Sårbart"

# Radtyper i skjult flaggkolonne i Evaluering
FLAG_SUB_INAKTIV = 0
FLAG_SUB_AKTIV = 1
FLAG_KRIT_VURDERES = (
    2  # kvalitetskriterium med ≥ 2 underkriterier: krever kriterievurdering
)
FLAG_KRIT_ENKEL = (
    3  # pris, eller 0–1 underkriterier: kriterieraden har ingen egen tekst
)
FLAG_KRIT_UBRUKT = 4

ROUND_DIGITS = 9

# Forslag til poengskala; kan endres i Oppsett.
POENGSKALA = (
    (10, "Fullt ut oppfylt – svært godt beskrevet og dokumentert"),
    (7, "Godt oppfylt – mindre svakheter"),
    (4, "Delvis oppfylt – vesentlige svakheter"),
    (0, "Ikke oppfylt eller ikke dokumentert"),
)

# ── Tokens: fargetema inspirert av Punkt, Oslo kommunes designsystem ──
# Kilde: @oslokommune/punkt-css (dist/css/pkt-tokens.css). Struktur og bruk følger
# fortsatt Analysebordet (.interface-design/system.md); bare paletten er byttet.
# Alle tekst/bakgrunn-par holder WCAG AA (≥ 4,5:1) – se test_kontrast.

INK = "2A2859"  # text-body-default (Oslo mørk blå)
INK_SECONDARY = "4D4D4D"  # brand-neutrals-800
INK_MUTED = "666666"  # text-placeholder
INK_GHOST = "6A698B"  # brand-dark-blue-700: felt som ikke er i bruk
CANVAS = "F2F2F2"  # surface-default-gray: beregnede celler og felt som ikke er i bruk
FELT_ACTIVE = "E6E6E6"  # surface-strong-gray: summerader
INPUT_BG = "FFFFFF"  # inndata: hvit, Excel-konvensjon
WIRE = "CCCCCC"  # border-gray
WIRE_STRONG = "9A9A9A"  # brand-neutrals-500: blokkskiller og summerader
LINE_DARK = "2A2859"  # border-default: overskrifter, kriterierader og vektlinjen
VEKT = "1F42AA"  # text-action (varm blå): aksenttekst
VEKT_BG = "D1F9FF"  # surface-default-pale-blue: kriterierader
VEKT_BAR = "6FE9FF"  # brand-blue-1000 (Oslo-blå): vektstolper og svak vektlinje
SCORE_HIGH = "034B45"  # brand-dark-green-1000
SCORE_HIGH_BG = "C7FDE9"  # brand-green-400: høyeste poeng i raden
SCORE_MID = INK  # nøytral, som .score-mid i appen
SCORE_LOW = "A4281C"  # mørkere variant av brand-red-1000 (rød er for lys som tekst)
WARN = (INK, "FFE7BC")  # brand-yellow-500 med mørk blå tekst
TAB_INPUT = "B3F5FF"  # brand-blue-500
TAB_RESULT = "2A2859"

# Calibri/Consolas følger med Office på både Windows og Mac.
FONT_UI = "Calibri"
FONT_DATA = "Consolas"

_WIRE = Side(style="thin", color=WIRE)
_WIRE_STRONG = Side(style="thin", color=WIRE_STRONG)
_LINE_DARK = Side(style="thin", color=LINE_DARK)
_GROUP_TOP = _LINE_DARK
_SPINE = Side(style="medium", color=LINE_DARK)
_SPINE_SOFT = Side(style="thin", color=VEKT_BAR)

B_ROW = Border(bottom=_WIRE)  # rad i tabell: kun skillelinje under
B_BOX = Border(left=_WIRE, right=_WIRE, top=_WIRE, bottom=_WIRE)  # frittstående felt
B_SPINE = Border(left=_SPINE, bottom=_WIRE)  # vektlinjen (kriterier)
B_SPINE_GROUP = Border(left=_SPINE, top=_GROUP_TOP, bottom=_WIRE)
B_SPINE_SUB = Border(left=_SPINE_SOFT, bottom=_WIRE)
B_GROUP = Border(top=_GROUP_TOP, bottom=_WIRE)
B_BLOCK = Border(left=_WIRE_STRONG, bottom=_WIRE)  # start på leverandørblokk
B_BLOCK_GROUP = Border(left=_WIRE_STRONG, top=_GROUP_TOP, bottom=_WIRE)
B_SEP = Border(left=_WIRE, bottom=_WIRE)  # tekst etter tall
B_HEAD = Border(bottom=_LINE_DARK)
B_HEAD_BLOCK = Border(left=_WIRE_STRONG, bottom=_LINE_DARK)
B_TOTAL = Border(top=_WIRE_STRONG, bottom=_WIRE_STRONG)

_UNLOCKED = Protection(locked=False)

FMT_SCORE = "0.0"
FMT_TOTAL = "0.00"
FMT_PCT = "0.0"
FMT_NOK = "#,##0"
FMT_DATE = "dd.mm.yyyy"
FMT_DELTA = "+0.0;-0.0;0.0"
FMT_FLIP = '"→ "0'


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
    underkriterier: int = 4  # maks per kriterium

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
    BLOCKS_PER_PAGE: ClassVar[int] = 3  # sideskift ved blokkgrenser
    # Hjelpetall i skjult kolonne i Evaluering (rad)
    HJ_TOTAL: ClassVar[int] = 1
    HJ_POENG: ClassVar[int] = 2
    HJ_BEGR: ClassVar[int] = 3
    HJ_VURD_TOTAL: ClassVar[int] = 4
    HJ_VURD: ClassVar[int] = 5
    HJ_TEKST: ClassVar[int] = 6
    HJ_UTEN_NAVN: ClassVar[int] = 7
    HJ_UBRUKT: ClassVar[int] = 8
    HJ_SAMLET_TOTAL: ClassVar[int] = 9
    HJ_SAMLET: ClassVar[int] = 10
    HJ_FREMDRIFT: ClassVar[int] = 11  # fremdriftstekst (vises i Evaluering og Resultat)
    HJ_PROBLEM_RAD: ClassVar[int] = 12  # første rad med feil (for lenken i Kontroller)
    # Resultat: konklusjon øverst, så tabellen, så sensitivitet
    RES_SUMMARY_FIRST: ClassVar[int] = 5
    RES_SUMMARY_KEYS: ClassVar[tuple[str, ...]] = (
        "leder",
        "nr2",
        "margin",
        "robusthet",
        "vippepunkt",
        "status",
        "kontroll",
        "fremdrift",
    )
    RES_FIRST_LEV_COL: ClassVar[int] = 4  # D
    MAX_LEV_FIT_WIDTH: ClassVar[int] = (
        8  # flere leverandører: utskrift over flere sider
    )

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
    def eval_flag_col(self) -> int:
        return self.eval_note_col(self.leverandorer - 1) + 1

    @property
    def eval_weight_col(self) -> int:
        return self.eval_flag_col + 1

    @property
    def eval_problem_col(self) -> int:
        return self.eval_flag_col + 2

    @property
    def eval_helper_col(self) -> int:
        return self.eval_flag_col + 3

    # ── Resultat ──
    @property
    def res_header(self) -> int:
        return self.RES_SUMMARY_FIRST + len(self.RES_SUMMARY_KEYS) + 1

    def res_summary_row(self, key: str) -> int:
        return self.RES_SUMMARY_FIRST + self.RES_SUMMARY_KEYS.index(key)

    def res_row(self, j: int) -> int:
        return self.res_header + 1 + j

    def res_lev_col(self, i: int) -> int:
        return self.RES_FIRST_LEV_COL + i

    @property
    def res_samlet_col(self) -> int:
        return self.res_lev_col(self.leverandorer)

    @property
    def res_hidden_col(self) -> int:
        """Skjulte hjelpeceller: lederindeks, Σvekt, og min/indeks per sensitivitetsrad."""
        return self.res_samlet_col + 1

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


def _round(expr: str) -> str:
    return f"ROUND({expr},{ROUND_DIGITS})"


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


def _link_row(sheet: str, row_expr: str, text: str) -> str:
    """Lenke til kolonne A i en beregnet rad (der feilen er)."""
    return f'HYPERLINK("#\'{sheet}\'!A"&{row_expr},"{text}")'


def _context_formula(layout: Layout) -> str:
    """Anskaffelse · referanse · evaluator. Gir sporbarhet på hver utskrevne side."""
    a, r, e = (_info_ref(layout, k) for k in range(3))
    return (
        f'=IF({a}="","Fyll inn anskaffelse i Oppsett",{a})'
        f'&IF({r}="",""," · "&{r})'
        f'&IF({e}="",""," · Evaluator: "&{e})'
    )


def _filled(rng: str) -> str:
    """Utfylt tekstfelt: samme regel overalt (tall teller, bare mellomrom gjør ikke)."""
    return f"(LEN(TRIM({rng}))>0)"


def _style_header(
    cell,
    *,
    align: str = "left",
    border: Border = B_HEAD,
    upper: bool = True,
    name: bool = False,
) -> None:
    """Dempet tabelloverskrift: små versaler, sekundær blekk, sterkere linje under.

    `name=True`: leverandørnavn – ikke versaler, kan bryte over to linjer.
    `upper=False`: større, fet blekk (leverandørnavn over en blokk i Evaluering).
    """
    wrap = False
    if name:
        cell.font = _font(bold=True, color=INK, size=10)
        wrap = True
    elif upper:
        value = cell.value
        if isinstance(value, str):
            cell.value = (
                f"=UPPER({value[1:]})" if value.startswith("=") else value.upper()
            )
        cell.font = _font(bold=True, color=INK_SECONDARY, size=9)
    else:
        cell.font = _font(bold=True, color=INK, size=11)
    cell.alignment = Alignment(horizontal=align, vertical="bottom", wrap_text=wrap)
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


def _sheet_defaults(ws: Worksheet, tab: str | None = TAB_INPUT) -> None:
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
    row_breaks: tuple[int, ...] = (),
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
    for row in row_breaks:
        ws.row_breaks.append(Break(id=row))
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
    """Poengfarge på teksten (≥7 grønn, ≥4 nøytral, <4 brun), som i appen.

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


def _dim_rule(ws: Worksheet, rng: str, expr: str) -> None:
    """Felt som ikke er i bruk: samme flate som beregnede celler, dempet tekst."""
    ws.conditional_formatting.add(
        rng,
        FormulaRule(
            formula=[expr],
            font=Font(color=INK_GHOST),
            fill=_fill(CANVAS),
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
    """Vektstolper i blå – vektlinjen gjort målbar."""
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
    prompt_title: str | None = None,
) -> None:
    """Felles for alle valideringer: feilmeldingen vises og håndheves alltid."""
    dv.allow_blank = True
    dv.error = error
    dv.errorTitle = title
    dv.showErrorMessage = True
    if prompt:
        dv.prompt = prompt
        dv.promptTitle = prompt_title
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
    samlet = (layout.res_row(0), layout.res_last)
    names = {
        "LevNavn": _rng(ARK_OPPSETT, 1, *lev),
        "LevGyldigPris": _rng(ARK_OPPSETT, 4, *lev),
        "LavestePris": _ref(ARK_OPPSETT, 2, layout.pb_row),
        "KritNavn": _rng(ARK_KRITERIER, 1, *krit),
        "KritType": _rng(ARK_KRITERIER, 2, *krit),
        "KritVekt": _rng(ARK_KRITERIER, 3, *krit),
        "SamletVurdering": _rng(ARK_RESULTAT, layout.res_samlet_col, *samlet),
    }
    for name, ref in names.items():
        wb.defined_names[name] = DefinedName(name, attr_text=ref)


# Prisvekting gjelder bare når et navngitt kriterium har type Pris
HAS_PRIS = f'SUMPRODUCT((KritNavn<>"")*(KritType="{TYPE_PRIS}"))>0'
# Ingen kriterier lagt inn ennå: tomt, eller bare den forhåndsutfylte Pris-raden uten vekt
KRIT_TOM = (
    f"OR(COUNTA(KritNavn)=0,AND(SUM(KritVekt)=0,"
    f'COUNTIFS(KritNavn,"?*",KritType,"<>{TYPE_PRIS}")=0))'
)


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
        f'OR(ISTEXT(B{first}),AND($A{first}<>"",N(B{first})<=0,{HAS_PRIS}))',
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
    wb: Workbook,
    layout: Layout,
    eval_sheet: str = ARK_EVALUERING,
    *,
    pris: bool = True,
) -> None:
    ws = wb.create_sheet(ARK_KRITERIER)
    m = layout.underkriterier
    _title(
        ws,
        "Tildelingskriterier",
        layout,
        f"Kriterievektene skal summere til 100. Velg antall underkriterier (0–{m}); "
        "0 betyr at kriteriet vurderes samlet."
        + (
            " Pris er lagt inn – tøm raden hvis pris ikke er et kriterium."
            if pris
            else ""
        ),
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
            border=Border(left=_WIRE, bottom=_LINE_DARK) if c == 6 else B_HEAD,
        )
    ws.cell(layout.KRIT_HEADER, 6).alignment = Alignment(vertical="bottom", indent=1)

    first, last = layout.krit_row(0), layout.krit_last
    fl = layout.eval_flag_col

    for j in range(layout.kriterier):
        r = layout.krit_row(j)
        _style_input(ws.cell(r, 1), border=B_SPINE, bold=True)
        _style_input(ws.cell(r, 2))
        _style_input(ws.cell(r, 3), data=True, number_format="0.0")
        _style_input(ws.cell(r, 4), data=True, number_format="0")
        name, typ, vekt, ant, subsum = f"A{r}", f"B{r}", f"C{r}", f"D{r}", f"E{r}"
        # Sum av oppgitte undervekter, hentet fra kriterieraden i Evaluering
        g = layout.eval_group_row(j)
        s1, sm = layout.eval_sub_row(j, 0), layout.eval_sub_row(j, m - 1)
        wsum = _ref(eval_sheet, layout.eval_weight_col, g)
        fl_sub = _rng(eval_sheet, fl, s1, sm)
        c_sub = _rng(eval_sheet, 3, s1, sm)
        uten_vekt = f"SUMPRODUCT(({fl_sub}={FLAG_SUB_AKTIV})*(LEN({c_sub})=0))"
        ugyldig_antall = (
            f"OR(ISTEXT({ant}),N({ant})<0,N({ant})>{m},N({ant})<>INT(N({ant})))"
        )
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
            f'IF(AND({typ}="{TYPE_PRIS}",N({vekt})<=0,{KRIT_TOM}),"",'
            f'IF(SUMPRODUCT(--(KritNavn={name}))>1,"Navnet er brukt flere ganger",'
            f'IF({typ}="","Velg type",'
            f'IF(N({vekt})<=0,"Mangler vekt",'
            f'IF({typ}="{TYPE_PRIS}","OK – prispoeng fra Oppsett",'
            f'IF({ugyldig_antall},"Antall må være et heltall 0–{m}",'
            f'IF(N({ant})<1,"OK – vurderes samlet",'
            f'IF(N({ant})=1,"OK",'
            f'IF(N({subsum})=0,"OK – lik vekt på underkriteriene",'
            f'IF({uten_vekt}>0,"Underkriterium uten vekt",'
            f'IF(ROUND({subsum},6)=100,"OK",'
            f'"Undervekter summerer til "&ROUND({subsum},2)&" (skal være 100)"))))))))))))'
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
            f'=IF({KRIT_TOM},"{LEGG_INN_KRITERIER}",'
            f'IF(ROUND(C{s},6)=100,"OK","Kriterievektene summerer til "&ROUND(C{s},2)&" (skal være 100)"))',
        ),
        bold=True,
        border=B_TOTAL,
        fill=FELT_ACTIVE,
    )
    ws.cell(s, 6).alignment = Alignment(indent=1)
    for c in (2, 4, 5):
        _style_calc(ws.cell(s, c), border=B_TOTAL, fill=FELT_ACTIVE)
    if pris:
        ws.cell(first, 1, TYPE_PRIS)
        ws.cell(first, 2, TYPE_PRIS)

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
    fc, wc = layout.eval_flag_col, layout.eval_weight_col
    pc, hc = layout.eval_problem_col, layout.eval_helper_col
    FL, WL, PL, HL = _col(fc), _col(wc), _col(pc), _col(hc)
    score_cols = [_col(layout.eval_score_col(i)) for i in range(n)]
    note_cols = [_col(layout.eval_note_col(i)) for i in range(n)]
    last_col = note_cols[-1]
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

    group_rows: list[int] = []
    sub_ranges: list[tuple[int, int]] = []
    for j in range(layout.kriterier):
        kr = layout.krit_row(j)
        NAME, TYPE = _ref(ARK_KRITERIER, 1, kr), _ref(ARK_KRITERIER, 2, kr)
        KVEKT, ANT = _ref(ARK_KRITERIER, 3, kr), _ref(ARK_KRITERIER, 4, kr)
        g = layout.eval_group_row(j)
        s1, sm = layout.eval_sub_row(j, 0), layout.eval_sub_row(j, m - 1)
        group_rows.append(g)
        sub_ranges.append((s1, sm))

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
            avg = _round(f"SUMPRODUCT({sub(WL)},{sub(s)})/SUM({sub(WL)})")
            score = (
                f'=IF(OR({NAME}="",{lev}=""),"",IF({TYPE}="{TYPE_PRIS}",{pris},'
                f'IF(COUNTIFS({sub(FL)},{FLAG_SUB_AKTIV},{sub(s)},"<>")=0,"",'
                f'IFERROR({avg},""))))'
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
            # Begrunnelse for hele kriteriet (kun ved 2+ underkriterier; ellers dempet)
            _style_input(ws.cell(g, layout.eval_note_col(i)), wrap=True, border=B_GROUP)
        ws.cell(
            g,
            fc,
            f'=IF({NAME}="",{FLAG_KRIT_UBRUKT},IF(OR({TYPE}="{TYPE_PRIS}",N({ANT})<2),'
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
                f"IF({k + 1}<=MAX(1,MIN(INT(N({ANT})),{m})),{FLAG_SUB_AKTIV},{FLAG_SUB_INAKTIV}))",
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
                    f'=IF(${FL}{r}<>{FLAG_SUB_AKTIV},"",'
                    f'IF(N({ANT})<1,"{SAMLET_RAD}","{j + 1}.{k + 1}"))',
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

    # ── Skjult problemkolonne: 1 = raden har noe Kontroller melder ──
    for r in range(first, last + 1):
        texts = ",".join(f"ISTEXT({s}{r})" for s in score_cols)
        all_cells = "&".join(
            [f"B{r}", f"C{r}", *(f"{c}{r}" for c in score_cols + note_cols)]
        )
        notes = "&".join(f"{c}{r}" for c in note_cols)
        unnamed = ",".join(
            f'AND({_lev_name_ref(layout, i)}="",LEN({score_cols[i]}{r}&{note_cols[i]}{r})>0)'
            for i in range(n)
        )
        fl = f"${FL}{r}"
        ws.cell(
            r,
            pc,
            f"=IF(OR(AND({fl}={FLAG_SUB_AKTIV},OR({texts})),"
            f"AND(OR({fl}={FLAG_SUB_INAKTIV},{fl}={FLAG_KRIT_UBRUKT}),LEN({all_cells})>0),"
            f"AND({fl}={FLAG_KRIT_ENKEL},LEN({notes})>0),"
            f'AND($A{r}="{SAMLET_RAD}",LEN(B{r}&C{r})>0),'
            f"AND({fl}<>{FLAG_SUB_INAKTIV},{fl}<>{FLAG_KRIT_UBRUKT},OR({unnamed}))),1,0)",
        )

    for col in (FL, WL, PL, HL):
        ws.column_dimensions[col].hidden = True

    # ── Skjulte hjelpetall (Fremdrift, Status, Kontroller) ──
    fl_rng = f"${FL}${first}:${FL}${last}"
    a_rng = f"$A${first}:$A${last}"

    def col_rng(c: str) -> str:
        return f"${c}${first}:${c}${last}"

    def per_lev(fn) -> str:
        return "+".join(
            fn(_lev_name_ref(layout, i), col_rng(score_cols[i]), col_rng(note_cols[i]))
            for i in range(n)
        )

    def is_fl(*flags: int) -> str:
        return "(" + "+".join(f"({fl_rng}={f})" for f in flags) + ")"

    named = 'COUNTIF(LevNavn,"<>")'
    lens_all = "+".join(
        [f"LEN({col_rng(c)})" for c in ("B", "C", *score_cols, *note_cols)]
    )
    lens_notes = "+".join(f"LEN({col_rng(c)})" for c in note_cols)
    lens_bc = f"(LEN({col_rng('B')})+LEN({col_rng('C')}))"
    kval = f'(KritNavn<>"")*(KritType<>"{TYPE_PRIS}")'
    in_use = is_fl(FLAG_SUB_AKTIV, FLAG_KRIT_VURDERES, FLAG_KRIT_ENKEL)
    helpers = {
        layout.HJ_TOTAL: f"=COUNTIF({fl_rng},{FLAG_SUB_AKTIV})*{named}",
        layout.HJ_POENG: "="
        + per_lev(
            lambda nm, s, _n: f'({nm}<>"")*COUNTIFS({fl_rng},{FLAG_SUB_AKTIV},{s},"<>")'
        ),
        layout.HJ_BEGR: "="
        + per_lev(
            lambda nm, _s, nt: (
                f'({nm}<>"")*SUMPRODUCT(({fl_rng}={FLAG_SUB_AKTIV})*{_filled(nt)})'
            )
        ),
        layout.HJ_VURD_TOTAL: f"=COUNTIF({fl_rng},{FLAG_KRIT_VURDERES})*{named}",
        layout.HJ_VURD: "="
        + per_lev(
            lambda nm, _s, nt: (
                f'({nm}<>"")*SUMPRODUCT(({fl_rng}={FLAG_KRIT_VURDERES})*{_filled(nt)})'
            )
        ),
        layout.HJ_TEKST: "="
        + per_lev(
            lambda _nm, s, _n: f"SUMPRODUCT(({fl_rng}={FLAG_SUB_AKTIV})*ISTEXT({s}))"
        ),
        layout.HJ_UTEN_NAVN: "="
        + per_lev(
            lambda nm, s, nt: f'({nm}="")*SUMPRODUCT({in_use}*((LEN({s})+LEN({nt}))>0))'
        ),
        layout.HJ_UBRUKT: (
            f"=SUMPRODUCT({is_fl(FLAG_SUB_INAKTIV, FLAG_KRIT_UBRUKT)}*(({lens_all})>0))"
            f"+SUMPRODUCT(({fl_rng}={FLAG_KRIT_ENKEL})*(({lens_notes})>0))"
            f'+SUMPRODUCT(({a_rng}="{SAMLET_RAD}")*({lens_bc}>0))'
        ),
        layout.HJ_SAMLET_TOTAL: f"=IF({named}=0,0,SUMPRODUCT({kval}))",
        layout.HJ_SAMLET: f"=IF({named}=0,0,SUMPRODUCT({kval}*{_filled('SamletVurdering')}))",
        layout.HJ_PROBLEM_RAD: f'=IFERROR(MATCH(1,${PL}${first}:${PL}${last},0)+{first - 1},"")',
    }
    for row, formula in helpers.items():
        ws.cell(row, hc, formula)

    def hj(row: int) -> str:
        return f"${HL}${row}"

    ws.cell(
        layout.HJ_FREMDRIFT,
        hc,
        f"=IF({hj(layout.HJ_TOTAL)}=0,IF(AND({HAS_PRIS},NOT({KRIT_TOM})),"
        f'"{BARE_PRIS}","{INGEN_RADER}"),'
        f'"Poeng "&{hj(layout.HJ_POENG)}&"/"&{hj(layout.HJ_TOTAL)}'
        f'&" · Begrunnelser "&{hj(layout.HJ_BEGR)}&"/"&{hj(layout.HJ_TOTAL)})'
        f'&IF({hj(layout.HJ_VURD_TOTAL)}=0,""," · Kriterievurderinger "'
        f'&{hj(layout.HJ_VURD)}&"/"&{hj(layout.HJ_VURD_TOTAL)})'
        f'&IF({hj(layout.HJ_SAMLET_TOTAL)}=0,""," · Samlede vurderinger "'
        f'&{hj(layout.HJ_SAMLET)}&"/"&{hj(layout.HJ_SAMLET_TOTAL)})',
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
    _number_validation(ws, score_rng, 0, 10, "Poeng må være mellom 0 og 10.")
    # Inndatamelding bare der det er lett å skrive feil sted: begrunnelse for hele kriteriet
    group_notes = " ".join(f"{c}{g}" for g in group_rows for c in note_cols)
    _validation(
        ws,
        group_notes,
        DataValidation(type="textLength", operator="greaterThanOrEqual", formula1="0"),
        "Ugyldig tekst.",
        prompt="Begrunnelse for hele kriteriet: vurder underkriteriene samlet. "
        "Brukes bare når kriteriet har 2 eller flere underkriterier.",
        prompt_title="Kriterievurdering",
    )

    # ── Formatering. Rekkefølgen er prioritet: tidligere regel vinner. ──
    table = f"A{first}:{last_col}{last}"
    unused = f"OR(${FL}{first}={FLAG_SUB_INAKTIV},${FL}{first}={FLAG_KRIT_UBRUKT})"
    # Innhold i felt som ikke er i bruk regnes ikke med – marker det, ellers demp
    _warn_rule(ws, table, f"AND({unused},LEN(A{first})>0)")
    _dim_rule(ws, table, unused)
    enkel = f"${FL}{first}={FLAG_KRIT_ENKEL}"
    n0 = f"{note_cols[0]}{first}"
    _warn_rule(ws, note_rng, f"AND({enkel},LEN({n0})>0)")
    _dim_rule(ws, note_rng, enkel)
    samlet_rad = f'$A{first}="{SAMLET_RAD}"'
    _warn_rule(ws, f"B{first}:C{last}", f"AND({samlet_rad},LEN(B{first})>0)")
    _dim_rule(ws, f"B{first}:C{last}", samlet_rad)
    s0 = f"{score_cols[0]}{first}"
    active = f"${FL}{first}={FLAG_SUB_AKTIV}"
    # Poeng og begrunnelse hører sammen: marker den som mangler
    _warn_rule(ws, score_rng, f"AND({active},ISTEXT({s0}))")
    _warn_rule(ws, score_rng, f'AND({active},{s0}="",{_filled(n0)})')
    _warn_rule(ws, note_rng, f"AND({active},ISNUMBER({s0}),NOT({_filled(n0)}))")
    # Kriterievurdering mangler når alle aktive underkriterier har poeng
    block_fl = f"OFFSET(${FL}{first},1,0,{m},1)"
    block_s = f"OFFSET({s0},1,0,{m},1)"
    _warn_rule(
        ws,
        note_rng,
        f"AND(${FL}{first}={FLAG_KRIT_VURDERES},ISNUMBER({s0}),NOT({_filled(n0)}),"
        f'COUNTIFS({block_fl},{FLAG_SUB_AKTIV},{block_s},"<>")=COUNTIF({block_fl},{FLAG_SUB_AKTIV}))',
    )
    row_cells = ",".join(f"${c}{first}" for c in score_cols)
    _score_rules(ws, score_rng, s0, row_cells)
    _weight_bars(ws, " ".join(f"D{g}" for g in group_rows))
    _weight_bars(ws, " ".join(f"D{a}:D{b}" for a, b in sub_ranges))

    for letter, width in zip("ABCD", (6, 34, 9, 10)):
        ws.column_dimensions[letter].width = width
    ws.freeze_panes = ws.cell(first, layout.EVAL_FIRST_SCORE_COL)
    ws.sheet_view.zoomScale = 90
    _sheet_defaults(ws)
    # Én leverandør per side, kriteriekolonnene gjentatt, sideskift ved blokkgrenser
    _print_setup(
        ws,
        title_rows=f"1:{sh}",
        title_cols="A:D",
        col_breaks=tuple(layout.eval_note_col(i) for i in range(n - 1)),
        row_breaks=tuple(
            group_rows[j] - 1
            for j in range(
                layout.BLOCKS_PER_PAGE, layout.kriterier, layout.BLOCKS_PER_PAGE
            )
        ),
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

    h = layout.res_header
    for c, label in enumerate(("Kriterium", "Type", "Vekt (%)"), start=1):
        _style_header(ws.cell(h, c, label), align="right" if c == 3 else "left")
    lev_cols = [layout.res_lev_col(i) for i in range(n)]
    for i, c in enumerate(lev_cols):
        cell = ws.cell(h, c, _lev_header_formula(layout, i))
        _style_header(cell, align="right", name=True)
        _ghost_unnamed(ws, cell.coordinate, i)
        ws.column_dimensions[_col(c)].width = 16
    sv = layout.res_samlet_col
    SV = _col(sv)
    _style_header(ws.cell(h, sv, "Samlet vurdering"), border=B_HEAD_BLOCK)
    ws.column_dimensions[SV].width = 60
    ws.row_dimensions[h].height = 30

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
        # Samlet vurdering på tvers – skrives der alle kriteriescorene står
        _style_input(ws.cell(r, sv), wrap=True, border=B_BLOCK)
        ws.cell(r, sv).alignment = Alignment(vertical="top", wrap_text=True, indent=1)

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
        total = _round(
            f"SUMPRODUCT($C${first}:$C${last},{L}${first}:{L}${last})/SUM($C${first}:$C${last})"
        )
        _style_calc(
            ws.cell(t, c, f'=IF({name}="","",IFERROR({total},""))'),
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
    ws.column_dimensions[_col(xc + 1)].hidden = True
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
        f"+({hj(layout.HJ_VURD_TOTAL)}-{hj(layout.HJ_VURD)})"
        f"+({hj(layout.HJ_SAMLET_TOTAL)}-{hj(layout.HJ_SAMLET)}))"
    )
    pris_mangler = f'IF({HAS_PRIS},SUMPRODUCT((LevNavn<>"")*(LevGyldigPris="")),0)'
    pris_rad = (
        f'(MATCH(1,INDEX((LevNavn<>"")*(LevGyldigPris=""),0),0)+{layout.LEV_HEADER})'
    )
    problem_rad = hj(layout.HJ_PROBLEM_RAD)
    krit_ok = (
        f'AND(COUNTIF({krit_kontroll},"?*")=COUNTIF({krit_kontroll},"OK*"),'
        f'LEFT({krit_sum},2)="OK")'
    )
    ingen_input = f"AND(MAX({totals})<=0,{hj(layout.HJ_POENG)}=0,NOT({HAS_PRIS}))"
    leder = (
        f'=IF(OR(COUNT({totals})=0,{ingen_input}),"",'
        f'IF(COUNTIF({totals},MAX({totals}))>1,"{DELT_FORSTEPLASS}",'
        f"INDEX(LevNavn,MATCH(MAX({totals}),{totals},0)))"
        f'&IF({status_cell}="{STATUS_KOMPLETT}","","{FORELOPIG}"))'
    )
    nr2 = (
        f'=IF(OR(COUNT({totals})<2,{ingen_input},COUNTIF({totals},MAX({totals}))>1),"",'
        f"INDEX(LevNavn,MATCH(LARGE({totals},2),{totals},0)))"
    )
    robusthet = (
        f'=IF(COUNT({totals})=1,"{STABIL}",IF({margin_cell}="","",'
        f'IF({margin_cell}>={ROBUST[0]},"{ROBUST[1]}",'
        f'IF({margin_cell}>={MODERAT[0]},"{MODERAT[1]}","{SAARBART}"))))'
    )
    # Nærmeste vippepunkt fra «Poeng som må til» (skjulte min/indeks per rad)
    p_first = layout.sens_poeng_row(0)
    p_last = layout.sens_poeng_row(layout.kriterier - 1)
    pmin = _rng(ARK_RESULTAT, xc, p_first, p_last)
    pidx = _rng(ARK_RESULTAT, xc + 1, p_first, p_last)
    pkrit = _rng(ARK_RESULTAT, 1, p_first, p_last)
    rad = f"MATCH(MIN({pmin}),{pmin},0)"
    vippepunkt = (
        f'=IF(OR(COUNT({totals})<2,{ingen_input}),"",'
        f'IF(COUNT({pmin})=0,"{INGEN_KAN_TA_IGJEN}",'
        f"INDEX(LevNavn,INDEX({pidx},{rad}))"
        f'&" trenger +"&ROUND(MIN({pmin}),1)&" på "&INDEX({pkrit},{rad})))'
    )
    status = (
        f'=IF(OR({KRIT_TOM},COUNTIF(LevNavn,"<>")=0),"{STATUS_IKKE_STARTET}",'
        f'IF({kontroll_cell}<>"OK","{STATUS_AVVIK}",'
        f'IF({mangler}>0,"Foreløpig – "&{mangler}&" felt mangler (se Fremdrift)",'
        f'"{STATUS_KOMPLETT}")))'
    )
    kontroller = (
        f'=IF({KRIT_TOM},"{LEGG_INN_KRITERIER}",'
        f"IF(NOT({krit_ok}),{_link(ARK_KRITERIER, 'A1', KONTROLL_KRITERIER)},"
        f"IF({pris_mangler}>0,{_link_row(ARK_OPPSETT, pris_rad, KONTROLL_PRIS)},"
        f"IF({hj(layout.HJ_TEKST)}>0,{_link_row(eval_sheet, problem_rad, KONTROLL_TEKST)},"
        f"IF({hj(layout.HJ_UTEN_NAVN)}>0,{_link_row(eval_sheet, problem_rad, KONTROLL_UTEN_NAVN)},"
        f"IF({hj(layout.HJ_UBRUKT)}>0,{_link_row(eval_sheet, problem_rad, KONTROLL_UBRUKT)},"
        f'"OK"))))))'
    )
    margin = (
        f'=IF(OR(COUNT({totals})<2,{ingen_input}),"",'
        f"{_round(f'LARGE({totals},1)-LARGE({totals},2)')})"
    )
    summary = {
        "leder": ("Høyest rangert", leder, {"size": 16, "color": VEKT}),
        "nr2": ("Nr. 2", nr2, {}),
        "margin": ("Margin til nr. 2", margin, {"data": True}),
        "robusthet": ("Robusthet", robusthet, {}),
        "vippepunkt": ("Nærmeste vippepunkt", vippepunkt, {}),
        "status": ("Status", status, {}),
        "kontroll": ("Kontroller", kontroller, {}),
        "fremdrift": ("Fremdrift", f"={hj(layout.HJ_FREMDRIFT)}", {}),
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
    _font_rule(ws, rbc, f'{rbc}="{SAARBART}"', SCORE_LOW)

    # Samlet vurdering: dempet for pris og tomme plasser; mangler når alle har score
    sv_rng = f"{SV}{first}:{SV}{last}"
    _dim_rule(ws, sv_rng, f'OR($A{first}="",$B{first}="{TYPE_PRIS}")')
    _warn_rule(
        ws,
        sv_rng,
        f'AND(COUNTIF(LevNavn,"<>")>0,COUNT(${lc_first}{first}:${lc_last}{first})'
        f'=COUNTIF(LevNavn,"<>"),NOT({_filled(f"{SV}{first}")}))',
    )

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
    # Bare kolonnene fryses; konklusjonen skal ikke spise høyden på en laptop
    ws.freeze_panes = ws.cell(1, layout.RES_FIRST_LEV_COL)
    _sheet_defaults(ws, tab=TAB_RESULT)
    wide = n > layout.MAX_LEV_FIT_WIDTH
    _print_setup(
        ws,
        title_rows="1:2",
        title_cols="A:C" if wide else None,
        row_breaks=(layout.sens_title_row - 1,),
        scale=70 if wide else None,
    )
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
    xc = layout.res_hidden_col
    XL = _col(xc)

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
            (
                "Økning i kriteriescore (0–10) som gir likt med høyest rangerte. "
                "Pris endres ikke med poeng og vises ikke."
            ),
            FMT_DELTA,
        ),
        (
            layout.sens_vekt_header,
            layout.sens_vekt_row,
            "Vekt som snur",
            (
                "Kriterievekt der rekkefølgen snur når de andre kriterienes vekter holdes fast "
                f"(summen blir da ikke 100). «{INGEN_VIPP}» = ingen vekt mellom 0 og 100 snur."
            ),
            FMT_FLIP,
        ),
    )
    for header_row, row_fn, title, hint, fmt in tables:
        _hint(ws, header_row - 1, hint)
        _style_header(ws.cell(header_row, 1, title))
        _style_header(ws.cell(header_row, 2))
        _style_header(ws.cell(header_row, 3, "Vekt (%)"), align="right")
        for i, c in enumerate(lev_cols):
            cell = ws.cell(header_row, c, _lev_header_formula(layout, i))
            _style_header(cell, align="right", name=True)
            _ghost_unnamed(ws, cell.coordinate, i)
        ws.row_dimensions[header_row].height = 30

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
                        f'IF({s_i}+{delta}>10,"{IKKE_MULIG}",{_round(delta)})))'
                    )
                else:
                    # Som appen: w = (andre_i − andre_leder) / (s_leder − s_i)
                    other_i = f"({t_i}*{SW}-{w}*{s_i})"
                    other_l = f"({t_lead}*{SW}-{w}*{s_lead})"
                    flip = f"({other_i}-{other_l})/({s_lead}-{s_i})"
                    formula = (
                        f'=IF({guard},"",IF({IDX}={i + 1},"–",'
                        f'IF(ABS({s_lead}-{s_i})<0.0001,"{INGEN_VIPP}",'
                        f'IF(AND({flip}>=0,{flip}<=100),ROUND({flip},6),"{INGEN_VIPP}"))))'
                    )
                _style_calc(
                    ws.cell(r, c, formula), data=True, number_format=fmt, align="right"
                )
            if fmt == FMT_DELTA:
                # Skjult: minste tall i raden og hvilken leverandør (for konklusjonen)
                row_rng = f"${lc_first}{r}:${lc_last}{r}"
                ws.cell(r, xc, f'=IF(COUNT({row_rng})=0,"",MIN({row_rng}))')
                ws.cell(
                    r,
                    xc + 1,
                    f'=IF(${XL}{r}="","",MATCH(${XL}{r},{row_rng},0))',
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
            "Vektene skal summere til 100. Pris er lagt inn som første kriterium; tøm raden hvis pris ikke skal være med."
        ),
        ARK_KRITERIER,
    ),
    (
        "p",
        (
            "3. Evaluering: hvert kriterium har sin blokk. Skriv navn og vekt på underkriteriene, og gi poeng 0–10 med begrunnelse per leverandør. "
            "Hvite felt fylles inn; grå felt er ikke i bruk."
        ),
        ARK_EVALUERING,
    ),
    (
        "p",
        (
            f"   Hvor begrunnelsen skrives: 0 underkriterier = kriteriet vurderes samlet på raden under kriterienavnet (merket «{SAMLET_RAD}»). "
            "1 underkriterium = begrunnelsen på underkriteriet gjelder hele kriteriet. "
            "2 eller flere = begrunnelse per underkriterium, og i tillegg for hele kriteriet på kriterieraden."
        ),
        None,
    ),
    (
        "p",
        (
            "4. Resultat: beregnes automatisk. Skriv samlet vurdering på tvers av leverandørene for hvert kvalitetskriterium. "
            "Resultatet er foreløpig til Status viser Komplett og Kontroller viser OK."
        ),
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
        "Andel viser hvor stor del av den totale vekten hvert kriterium og underkriterium har.",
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
            "Poeng som må til: hvor mye en leverandør må øke kriteriescoren (0–10) på ett kriterium for å ta igjen høyest rangerte. "
            f"«{IKKE_MULIG}» betyr at det krever mer enn 10 poeng. Under 1 poeng er markert. "
            "Det minste tallet vises som nærmeste vippepunkt øverst."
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
        "Hvite celler fylles inn. Grå celler beregnes eller er ikke i bruk. Tonede rader er kriterier.",
        None,
    ),
    ("p", "Blå kant markerer kriteriene, og blå stolper viser vekt.", None),
    (
        "p",
        "Poengtall er grønne (≥ 7), nøytrale (4–7) eller brune (< 4). Høyeste poeng i hver rad har tonet bakgrunn.",
        None,
    ),
    (
        "p",
        (
            "Gul markering betyr at noe må rettes: poeng uten begrunnelse, begrunnelse uten poeng, manglende kriterievurdering eller samlet vurdering, "
            "pris som mangler, eller innhold i et felt som ikke er i bruk. Lenkene i Kontroller går til første rad med feil."
        ),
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
            "Utskrift: Evaluering skrives med én leverandør per side og sideskift mellom kriterieblokkene, med kriteriene gjentatt. "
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


def build_workbook(layout: Layout | None = None, *, pris: bool = True) -> Workbook:
    """Lag en blank evalueringsmal (poengmodell).

    pris: legg inn Pris som første kriterium (vekt fylles inn av brukeren).
    """
    layout = layout or Layout()
    wb = Workbook()
    wb.remove(wb.active)
    _build_oppsett(wb, layout)
    _build_kriterier(wb, layout, ARK_EVALUERING, pris=pris)
    build_evaluering_sheet(wb, layout, ARK_EVALUERING)
    _build_resultat(wb, layout, ARK_EVALUERING)
    _build_metode(wb)
    _define_names(wb, layout)
    wb.active = 0
    return wb
