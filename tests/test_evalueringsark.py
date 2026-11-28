"""Tester for blank evalueringsmal (poengmodell).

Omberegningstesten fyller malen, lar LibreOffice regne formlene og sammenligner
med en referanseberegning som speiler `evaluation-computations.ts`.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

openpyxl = pytest.importorskip("openpyxl")

from evalueringsark import Layout, build_workbook
from evalueringsark.__main__ import main
from evalueringsark.builder import (
    ARK_EVALUERING,
    ARK_KRITERIER,
    ARK_OPPSETT,
    ARK_RESULTAT,
    ARK_VURDERING,
    DELT_FORSTEPLASS,
    FORELOPIG,
    INGEN_RADER,
    INPUT_BG,
    KONTROLL_KRITERIER,
    KONTROLL_PRIS,
    KONTROLL_TEKST,
    KONTROLL_UKJENT,
    KONTROLL_UTEN_NAVN,
    LEGG_INN_KRITERIER,
    STATUS_IKKE_STARTET,
    STATUS_KOMPLETT,
)

# ── Testdata ──

LEVERANDORER = [("Alfa AS", 1_000_000), ("Beta AS", 1_200_000), ("Gamma AS", 900_000)]

KRITERIER = [
    ("Kvalitet", "Kvalitet", 40),
    ("Kompetanse", "Kvalitet", 20),
    ("Gjennomføring", "Kvalitet", 10),
    ("Pris", "Pris", 30),
]

# (kriterium, underkriterium, vekt, poeng per leverandør; None = ikke utfylt)
RADER = [
    ("Kvalitet", "Løsning", 60, [8, 6, 5]),
    ("Kvalitet", "Miljø", 40, [7, 9, 4]),
    ("Kompetanse", "", 100, [6, 8, 7]),
    ("Gjennomføring", "Plan", 50, [9, 5, None]),
    ("Gjennomføring", "Risiko", 30, [6, 7, 8]),
    ("Gjennomføring", "Organisering", 20, [5, 5, 10]),
]


# ── Referanse (speiler evaluation-computations.ts) ──


def _ref_prispoeng() -> list[float]:
    pb = min(p for _, p in LEVERANDORER if p > 0)
    return [max(0, min(10, 10 - 10 * (p - pb) / pb)) for _, p in LEVERANDORER]


def _ref_group(krit: str, i: int) -> float:
    rows = [r for r in RADER if r[0] == krit]
    tw = sum(r[2] for r in rows)
    return sum((r[3][i] or 0) * r[2] for r in rows) / tw if tw else 0


def _ref_scores() -> tuple[dict[str, list[float]], list[float]]:
    prispoeng = _ref_prispoeng()
    groups = {
        navn: [
            prispoeng[i] if typ == "Pris" else _ref_group(navn, i)
            for i in range(len(LEVERANDORER))
        ]
        for navn, typ, _ in KRITERIER
    }
    tw = sum(v for *_, v in KRITERIER)
    totals = [
        sum(groups[navn][i] * v for navn, _, v in KRITERIER) / tw
        for i in range(len(LEVERANDORER))
    ]
    return groups, totals


# ── Hjelpere ──


def _fill(path: Path, layout: Layout) -> None:
    wb = build_workbook(layout)
    op, kr, ev = wb[ARK_OPPSETT], wb[ARK_KRITERIER], wb[ARK_EVALUERING]
    for i, (navn, pris) in enumerate(LEVERANDORER):
        op.cell(layout.lev_row(i), 1, navn)
        op.cell(layout.lev_row(i), 2, pris)
    for j, (navn, typ, vekt) in enumerate(KRITERIER):
        r = layout.krit_row(j)
        kr.cell(r, 1, navn)
        kr.cell(r, 2, typ)
        kr.cell(r, 3, vekt)
    for k, (krit, sub, vekt, poeng) in enumerate(RADER):
        r = layout.eval_row(k)
        ev.cell(r, 1, krit)
        ev.cell(r, 2, sub or None)
        ev.cell(r, 3, vekt)
        for i, p in enumerate(poeng):
            if p is not None:
                ev.cell(r, layout.eval_score_col(i), p)
                ev.cell(r, layout.eval_note_col(i), "Begrunnelse")
    wb.save(path)


def _summary(wb, key: str):
    """Verdi i konklusjonsblokken øverst i Resultat."""
    offset = ["leder", "margin", "status", "kontroll", "fremdrift"].index(key)
    return wb[ARK_RESULTAT].cell(Layout.RES_SUMMARY_FIRST + offset, 2).value


def _setup(wb, layout: Layout, leverandorer, kriterier, rader) -> None:
    """Fyll malen. rader: (kriterium, vekt, poeng-tuple, begrunnelse-tuple|None)."""
    op, kr, ev = wb[ARK_OPPSETT], wb[ARK_KRITERIER], wb[ARK_EVALUERING]
    for i, (navn, pris) in enumerate(leverandorer):
        op.cell(layout.lev_row(i), 1, navn)
        op.cell(layout.lev_row(i), 2, pris)
    for j, (navn, typ, vekt) in enumerate(kriterier):
        kr.cell(layout.krit_row(j), 1, navn)
        kr.cell(layout.krit_row(j), 2, typ)
        kr.cell(layout.krit_row(j), 3, vekt)
    for k, (krit, vekt, poeng, begr) in enumerate(rader):
        r = layout.eval_row(k)
        ev.cell(r, 1, krit)
        ev.cell(r, 3, vekt)
        for i, p in enumerate(poeng):
            ev.cell(r, layout.eval_score_col(i), p)
            note = "Begrunnelse" if begr is None else begr[i]
            if p is not None and note:
                ev.cell(r, layout.eval_note_col(i), note)


def _run(tmp_path: Path, wb, name: str = "mal.xlsx"):
    src = tmp_path / "in" / name
    src.parent.mkdir(exist_ok=True)
    wb.save(src)
    return openpyxl.load_workbook(_recalc(src, tmp_path), data_only=True)


def _recalc(src: Path, out_dir: Path) -> Path:
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        pytest.skip("LibreOffice er ikke installert")
    profile = out_dir / "lo-profile"
    subprocess.run(
        [
            soffice,
            f"-env:UserInstallation=file://{profile}",
            "--headless",
            "--calc",
            "--convert-to",
            "xlsx",
            "--outdir",
            str(out_dir),
            str(src),
        ],
        check=True,
        capture_output=True,
        timeout=180,
    )
    return out_dir / src.name


# ── Struktur ──


def test_ark_og_navn():
    wb = build_workbook()
    assert wb.sheetnames == [
        "Oppsett",
        "Kriterier",
        "Evaluering",
        "Vurdering",
        "Resultat",
        "Metode",
    ]
    for name in (
        "LevNavn",
        "LevGyldigPris",
        "LavestePris",
        "KritNavn",
        "KritType",
        "KritVekt",
        "KvalListe",
    ):
        assert name in wb.defined_names
    assert all(ws.protection.sheet for ws in wb.worksheets)
    assert all(not ws.sheet_view.showGridLines for ws in wb.worksheets)


def test_layout_dimensjoner():
    layout = Layout(leverandorer=3, kriterier=4, rader=10)
    wb = build_workbook(layout)
    ev = wb[ARK_EVALUERING]
    assert ev.cell(layout.EVAL_HEADER, layout.eval_score_col(2)).value.startswith(
        "=IF("
    )
    assert ev.max_column == layout.eval_helper_col
    assert ev.column_dimensions[
        openpyxl.utils.get_column_letter(layout.eval_helper_col)
    ].hidden
    assert ev.max_row == layout.eval_last
    assert wb[ARK_VURDERING].cell(layout.VURD_HEADER, layout.vurd_samlet_col).value == (
        "SAMLET VURDERING"
    )
    # Ingen fast radhøyde på evalueringsrader: raden skal vokse med teksten
    assert ev.row_dimensions[layout.eval_first].height is None


@pytest.mark.parametrize("size", [(1, 1, 1), (5, 8, 40), (20, 30, 300)])
def test_beskyttelse_alle_ark(size):
    """Alle formler låst, alle hvite inndataceller ulåst, på alle ark."""
    wb = build_workbook(Layout(*size))
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                is_formula = isinstance(cell.value, str) and cell.value.startswith("=")
                is_input = cell.fill.fgColor.rgb in (INPUT_BG, f"00{INPUT_BG}")
                if is_formula:
                    assert cell.protection.locked, f"{ws.title}!{cell.coordinate}"
                if is_input:
                    assert not is_formula, f"{ws.title}!{cell.coordinate}"
                    assert not cell.protection.locked, f"{ws.title}!{cell.coordinate}"


def test_valideringer_haandheves():
    wb = build_workbook()
    dvs = [dv for ws in wb.worksheets for dv in ws.data_validations.dataValidation]
    assert len(dvs) >= 7
    assert all(dv.showErrorMessage for dv in dvs)
    lists = [dv.formula1 for dv in dvs if dv.type == "list"]
    assert "KvalListe" in lists  # uten ledende '='


@pytest.mark.parametrize(
    "kwargs", [{"leverandorer": 0}, {"kriterier": 31}, {"rader": 0}]
)
def test_ugyldig_layout(kwargs):
    with pytest.raises(ValueError):
        Layout(**kwargs)


def test_cli(tmp_path):
    out = tmp_path / "mal.xlsx"
    assert main(["-o", str(out), "--leverandorer", "3"]) == 0
    ev = openpyxl.load_workbook(out)[ARK_EVALUERING]
    assert ev.max_column == Layout(leverandorer=3).eval_helper_col


# ── Omberegning ──


@pytest.fixture(scope="module")
def beregnet(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("evalueringsark")
    layout = Layout(
        leverandorer=4, kriterier=6, rader=12
    )  # tomme rader/kolonner med vilje
    src = tmp / "in" / "mal.xlsx"
    src.parent.mkdir()
    _fill(src, layout)
    out = _recalc(src, tmp)
    return layout, openpyxl.load_workbook(out, data_only=True)


def test_prispoeng(beregnet):
    layout, wb = beregnet
    op = wb[ARK_OPPSETT]
    assert op.cell(layout.pb_row, 2).value == 900_000
    for i, expected in enumerate(_ref_prispoeng()):
        assert op.cell(layout.lev_row(i), 3).value == pytest.approx(expected)
    assert op.cell(layout.lev_row(3), 3).value in (None, "")


def test_gruppescore_og_total(beregnet):
    layout, wb = beregnet
    res = wb[ARK_RESULTAT]
    groups, totals = _ref_scores()
    for j, (navn, *_rest) in enumerate(KRITERIER):
        r = layout.res_row(j)
        assert res.cell(r, 1).value == navn
        for i in range(len(LEVERANDORER)):
            assert res.cell(r, layout.res_lev_col(i)).value == pytest.approx(
                groups[navn][i]
            )
    for i, expected in enumerate(totals):
        assert res.cell(
            layout.res_total_row, layout.res_lev_col(i)
        ).value == pytest.approx(expected)
    # Leverandør uten navn gir tom kolonne
    assert res.cell(layout.res_total_row, layout.res_lev_col(3)).value in (None, "")


def test_vurdering_viser_kriteriescore(beregnet):
    layout, wb = beregnet
    vu = wb[ARK_VURDERING]
    groups, _ = _ref_scores()
    for j, (navn, *_rest) in enumerate(KRITERIER):
        assert vu.cell(layout.vurd_row(j), 1).value == navn
        for i in range(len(LEVERANDORER)):
            assert vu.cell(
                layout.vurd_row(j), layout.vurd_score_col(i)
            ).value == pytest.approx(groups[navn][i])


def test_rangering_og_oppsummering(beregnet):
    layout, wb = beregnet
    res = wb[ARK_RESULTAT]
    _, totals = _ref_scores()
    order = sorted(range(len(totals)), key=lambda i: -totals[i])
    for rank, i in enumerate(order, start=1):
        assert res.cell(layout.res_rank_row, layout.res_lev_col(i)).value == rank
    # Ett poeng mangler: resultatet er foreløpig
    assert _summary(wb, "leder") == LEVERANDORER[order[0]][0] + FORELOPIG
    assert _summary(wb, "margin") == pytest.approx(totals[order[0]] - totals[order[1]])
    assert _summary(wb, "status") == "Foreløpig – 1 poeng og 1 begrunnelser mangler"
    assert _summary(wb, "kontroll") == "OK"
    assert _summary(wb, "fremdrift") == "17 av 18 poeng · 17 av 18 begrunnelser"


def test_andel_av_total_summerer_til_kvalitetsandel(beregnet):
    layout, wb = beregnet
    ev = wb[ARK_EVALUERING]
    andeler = [ev.cell(layout.eval_row(k), 4).value for k in range(len(RADER))]
    assert sum(andeler) == pytest.approx(70)  # kvalitet = 100 − prisvekt
    assert andeler[0] == pytest.approx(40 * 0.6)


def test_kvalitetsliste_uten_pris_og_hull(beregnet):
    layout, wb = beregnet
    kr = wb[ARK_KRITERIER]
    liste = [
        kr.cell(layout.krit_row(j), layout.KRIT_KVAL_COL).value
        for j in range(layout.kriterier)
    ]
    assert [v for v in liste if v] == ["Kvalitet", "Kompetanse", "Gjennomføring"]


def test_kontroll_fanger_feil(tmp_path):
    layout = Layout(leverandorer=2, kriterier=3, rader=4)
    wb = build_workbook(layout)
    _setup(
        wb,
        layout,
        [],
        [
            ("Kvalitet", "Kvalitet", 50),
            ("Pris", "Pris", 30),
            ("Service", "Kvalitet", 10),
        ],
        [("Kvalitet", 70, (), None), ("Pris", 100, (), None)],
    )
    out = _run(tmp_path, wb)
    kontroll = [out[ARK_KRITERIER].cell(layout.krit_row(j), 5).value for j in range(3)]
    assert kontroll == [
        "Undervekter summerer til 70 (skal være 100)",
        "Pris skal ikke ha rader i Evaluering",
        "Mangler rader i Evaluering",
    ]
    assert (
        out[ARK_KRITERIER]
        .cell(layout.krit_sum_row, 5)
        .value.startswith("Kriterievektene summerer til 90")
    )
    assert _summary(out, "kontroll") == KONTROLL_KRITERIER


def test_kontroll_grener_i_kriterier(tmp_path):
    layout = Layout(leverandorer=1, kriterier=5, rader=1)
    wb = build_workbook(layout)
    _setup(
        wb,
        layout,
        [],
        [
            (None, "Kvalitet", 10),
            ("Dobbel", "Kvalitet", 10),
            ("Dobbel", "Kvalitet", 10),
            ("Utype", None, 10),
            ("Uvekt", "Kvalitet", None),
        ],
        [],
    )
    out = _run(tmp_path, wb)
    kontroll = [out[ARK_KRITERIER].cell(layout.krit_row(j), 5).value for j in range(5)]
    assert kontroll == [
        "Mangler navn",
        "Navnet er brukt flere ganger",
        "Navnet er brukt flere ganger",
        "Velg type",
        "Mangler vekt",
    ]


def test_kanttilfeller(tmp_path):
    """Jokertegn i navn, pris uten navn, delt førsteplass og manglende type."""
    layout = Layout(leverandorer=3, kriterier=3, rader=4)
    wb = build_workbook(layout)
    _setup(
        wb,
        layout,
        [("A", 100), ("B", 100), (None, 50)],
        [("Kvalitet?", "Kvalitet", 50), ("Kvalitet1", None, 20), ("Pris", "Pris", 30)],
        [("Kvalitet?", 100, (8, 8), None), ("Kvalitet1", 100, (2, 2), None)],
    )
    out = _run(tmp_path, wb)
    res, okr = out[ARK_RESULTAT], out[ARK_KRITERIER]

    # Pris uten leverandørnavn påvirker ikke Pb
    assert out[ARK_OPPSETT].cell(layout.pb_row, 2).value == 100
    assert out[ARK_OPPSETT].cell(layout.lev_row(0), 3).value == pytest.approx(10)
    # "Kvalitet?" matcher ikke "Kvalitet1" som jokertegn
    assert res.cell(layout.res_row(0), layout.res_lev_col(0)).value == pytest.approx(8)
    assert okr.cell(layout.krit_row(0), 4).value == pytest.approx(100)
    assert okr.cell(layout.krit_row(0), 5).value == "OK"
    # Manglende type vises tomt, ikke 0
    assert res.cell(layout.res_row(1), 2).value in (None, "")
    # Delt førsteplass, foreløpig fordi Kriterier har avvik (Velg type)
    assert _summary(out, "leder") == DELT_FORSTEPLASS + FORELOPIG


def test_tom_mal_er_noytral(tmp_path):
    layout = Layout(leverandorer=2, kriterier=2, rader=2)
    out = _run(tmp_path, build_workbook(layout))
    assert out[ARK_KRITERIER].cell(layout.krit_sum_row, 5).value == LEGG_INN_KRITERIER
    assert _summary(out, "leder") in (None, "")
    assert _summary(out, "status") == STATUS_IKKE_STARTET
    assert _summary(out, "kontroll") == LEGG_INN_KRITERIER
    assert _summary(out, "fremdrift") == INGEN_RADER


def test_leder_tom_uten_poeng(tmp_path):
    layout = Layout(leverandorer=2, kriterier=1, rader=1)
    wb = build_workbook(layout)
    _setup(wb, layout, [("A", None), ("B", None)], [], [])
    assert _summary(_run(tmp_path, wb), "leder") in (None, "")


def test_kun_pris_er_komplett(tmp_path):
    layout = Layout(leverandorer=2, kriterier=1, rader=1)
    wb = build_workbook(layout)
    _setup(wb, layout, [("A", 100), ("B", 150)], [("Pris", "Pris", 100)], [])
    out = _run(tmp_path, wb)
    assert _summary(out, "status") == STATUS_KOMPLETT
    assert _summary(out, "leder") == "A"
    assert _summary(out, "margin") == pytest.approx(5)


def test_en_leverandor(tmp_path):
    layout = Layout(leverandorer=1, kriterier=1, rader=1)
    wb = build_workbook(layout)
    _setup(
        wb,
        layout,
        [("A", None)],
        [("Kvalitet", "Kvalitet", 100)],
        [("Kvalitet", 100, (8,), None)],
    )
    out = _run(tmp_path, wb)
    assert out[ARK_RESULTAT].cell(layout.res_rank_row, layout.res_lev_col(0)).value == 1
    assert _summary(out, "margin") in (None, "")
    assert _summary(out, "leder") == "A"
    assert _summary(out, "status") == STATUS_KOMPLETT


@pytest.mark.parametrize(
    ("scenario", "expected"),
    [
        ("pris_mangler", KONTROLL_PRIS),
        ("pris_som_tekst", KONTROLL_PRIS),
        ("poeng_som_tekst", KONTROLL_TEKST),
        ("ukjent_kriterium", KONTROLL_UKJENT),
        ("poeng_uten_navn", KONTROLL_UTEN_NAVN),
    ],
)
def test_kontroller_fanger_inndatafeil(tmp_path, scenario, expected):
    layout = Layout(leverandorer=3, kriterier=2, rader=3)
    wb = build_workbook(layout)
    lev = [("A", 100), ("B", 120)]
    rader = [("Kvalitet", 100, (5, 9), None)]
    if scenario == "pris_mangler":
        lev[1] = ("B", None)
    elif scenario == "pris_som_tekst":
        lev[1] = ("B", "1 000 000")
    elif scenario == "poeng_som_tekst":
        rader = [("Kvalitet", 100, (5, "9"), None)]
    elif scenario == "ukjent_kriterium":
        rader.append(("Kvalitet ", 100, (5, 5), None))
    elif scenario == "poeng_uten_navn":
        rader = [("Kvalitet", 100, (5, 9, 7), None)]
    _setup(wb, layout, lev, [("Kvalitet", "Kvalitet", 50), ("Pris", "Pris", 50)], rader)
    out = _run(tmp_path, wb)
    assert _summary(out, "kontroll") == expected
    assert _summary(out, "status") == "Avvik – se Kontroller"
    assert _summary(out, "leder").endswith(FORELOPIG)
