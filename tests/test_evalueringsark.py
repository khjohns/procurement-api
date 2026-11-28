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
        "LevPris",
        "LevPrispoeng",
        "LavestePris",
        "KritNavn",
        "KritVekt",
    ):
        assert name in wb.defined_names
    assert all(ws.protection.sheet for ws in wb.worksheets)


def test_layout_dimensjoner():
    layout = Layout(leverandorer=3, kriterier=4, rader=10)
    wb = build_workbook(layout)
    ev = wb[ARK_EVALUERING]
    assert ev.cell(layout.EVAL_HEADER, layout.eval_score_col(2)).value.startswith(
        "=IF("
    )
    assert ev.max_column == layout.eval_note_col(2)
    assert ev.max_row == layout.eval_last
    assert wb[ARK_VURDERING].cell(layout.VURD_HEADER, layout.vurd_samlet_col).value == (
        "SAMLET VURDERING"
    )


def test_inndataceller_er_ulaast_og_formler_laast():
    layout = Layout(leverandorer=2, kriterier=2, rader=2)
    ev = build_workbook(layout)[ARK_EVALUERING]
    row = layout.eval_first
    assert ev.cell(row, layout.eval_score_col(0)).protection.locked is False
    assert ev.cell(row, 4).protection.locked is True  # Andel av total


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
    assert ev.max_column == Layout(leverandorer=3).eval_note_col(2)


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


def test_rangering_og_oppsummering(beregnet):
    layout, wb = beregnet
    res = wb[ARK_RESULTAT]
    _, totals = _ref_scores()
    order = sorted(range(len(totals)), key=lambda i: -totals[i])
    for rank, i in enumerate(order, start=1):
        assert res.cell(layout.res_rank_row, layout.res_lev_col(i)).value == rank
    s = layout.res_summary_first
    assert res.cell(s, 2).value == LEVERANDORER[order[0]][0]
    assert res.cell(s + 1, 2).value == pytest.approx(
        totals[order[0]] - totals[order[1]]
    )
    assert res.cell(s + 2, 2).value == "17 av 18 poeng · 17 av 18 begrunnelser"
    assert res.cell(s + 3, 2).value == "OK"


def test_andel_av_total_summerer_til_kvalitetsandel(beregnet):
    layout, wb = beregnet
    ev = wb[ARK_EVALUERING]
    andeler = [ev.cell(layout.eval_row(k), 4).value for k in range(len(RADER))]
    assert sum(andeler) == pytest.approx(70)  # kvalitet = 100 − prisvekt
    assert andeler[0] == pytest.approx(40 * 0.6)


def test_kontroll_fanger_feil(tmp_path):
    layout = Layout(leverandorer=2, kriterier=3, rader=4)
    wb = build_workbook(layout)
    kr, ev = wb[ARK_KRITERIER], wb[ARK_EVALUERING]
    for j, (navn, typ, vekt) in enumerate(
        [
            ("Kvalitet", "Kvalitet", 50),
            ("Pris", "Pris", 30),
            ("Service", "Kvalitet", 10),
        ]
    ):
        kr.cell(layout.krit_row(j), 1, navn)
        kr.cell(layout.krit_row(j), 2, typ)
        kr.cell(layout.krit_row(j), 3, vekt)
    ev.cell(layout.eval_row(0), 1, "Kvalitet")
    ev.cell(layout.eval_row(0), 3, 70)
    ev.cell(layout.eval_row(1), 1, "Pris")
    ev.cell(layout.eval_row(1), 3, 100)
    src = tmp_path / "in" / "feil.xlsx"
    src.parent.mkdir()
    wb.save(src)
    out = openpyxl.load_workbook(_recalc(src, tmp_path), data_only=True)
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
    assert (
        out[ARK_RESULTAT].cell(layout.res_summary_first + 3, 2).value
        == "Se arket Kriterier"
    )


def test_kanttilfeller(tmp_path):
    """Jokertegn i navn, pris uten navn, delt førsteplass og manglende type."""
    layout = Layout(leverandorer=3, kriterier=3, rader=4)
    wb = build_workbook(layout)
    op, kr, ev = wb[ARK_OPPSETT], wb[ARK_KRITERIER], wb[ARK_EVALUERING]
    for i, (navn, pris) in enumerate([("A", 100), ("B", 100), (None, 50)]):
        op.cell(layout.lev_row(i), 1, navn)
        op.cell(layout.lev_row(i), 2, pris)
    for j, (navn, typ, vekt) in enumerate(
        [("Kvalitet?", "Kvalitet", 50), ("Kvalitet1", None, 20), ("Pris", "Pris", 30)]
    ):
        kr.cell(layout.krit_row(j), 1, navn)
        kr.cell(layout.krit_row(j), 2, typ)
        kr.cell(layout.krit_row(j), 3, vekt)
    for k, (krit, vekt, poeng) in enumerate(
        [("Kvalitet?", 100, (8, 8)), ("Kvalitet1", 100, (2, 2))]
    ):
        ev.cell(layout.eval_row(k), 1, krit)
        ev.cell(layout.eval_row(k), 3, vekt)
        for i, p in enumerate(poeng):
            ev.cell(layout.eval_row(k), layout.eval_score_col(i), p)
    src = tmp_path / "in" / "kant.xlsx"
    src.parent.mkdir()
    wb.save(src)
    out = openpyxl.load_workbook(_recalc(src, tmp_path), data_only=True)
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
    # Delt førsteplass
    assert (
        res.cell(layout.res_summary_first, 2).value == "Delt førsteplass – se rangering"
    )


def test_vinner_tom_uten_poeng(tmp_path):
    layout = Layout(leverandorer=2, kriterier=1, rader=1)
    wb = build_workbook(layout)
    wb[ARK_OPPSETT].cell(layout.lev_row(0), 1, "A")
    wb[ARK_OPPSETT].cell(layout.lev_row(1), 1, "B")
    src = tmp_path / "in" / "tom.xlsx"
    src.parent.mkdir()
    wb.save(src)
    out = openpyxl.load_workbook(_recalc(src, tmp_path), data_only=True)
    assert out[ARK_RESULTAT].cell(layout.res_summary_first, 2).value in (None, "")
