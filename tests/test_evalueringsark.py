"""Tester for blank evalueringsmal (poengmodell).

Omberegningstestene fyller malen, lar LibreOffice regne formlene og sammenligner
med en referanseberegning som speiler `evaluation-computations.ts` og
`sensitivity.svelte.ts`.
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
    DELT_FORSTEPLASS,
    FLAG_SUB_AKTIV,
    FLAG_SUB_INAKTIV,
    FORELOPIG,
    IKKE_MULIG,
    INGEN_RADER,
    INPUT_BG,
    KONTROLL_KRITERIER,
    KONTROLL_PRIS,
    KONTROLL_TEKST,
    KONTROLL_UBRUKT,
    KONTROLL_UTEN_NAVN,
    LEGG_INN_KRITERIER,
    MODERAT,
    ROBUST,
    SAARBART,
    STATUS_AVVIK,
    STATUS_IKKE_STARTET,
    STATUS_KOMPLETT,
)

# ── Testdata ──

LEVERANDORER = [("Alfa AS", 1_000_000), ("Beta AS", 1_200_000), ("Gamma AS", 900_000)]

# (navn, type, vekt, antall underkriterier)
KRITERIER = [
    ("Kvalitet", "Kvalitet", 40, 2),
    ("Kompetanse", "Kvalitet", 20, 0),
    ("Gjennomføring", "Kvalitet", 10, 3),
    ("Pris", "Pris", 30, 0),
]

# kriterieindeks → [(underkriterium, vekt, poeng per leverandør; None = ikke utfylt)]
UNDER = {
    0: [("Løsning", 60, [8, 6, 5]), ("Miljø", 40, [7, 9, 4])],
    1: [(None, None, [6, 8, 7])],
    2: [
        ("Plan", 50, [9, 5, None]),
        ("Risiko", 30, [6, 7, 8]),
        ("Organisering", 20, [5, 5, 10]),
    ],
}


# ── Referanse (speiler evaluation-computations.ts) ──


def _ref_prispoeng(lev=LEVERANDORER) -> list[float]:
    pb = min(p for _, p in lev if p and p > 0)
    return [max(0, min(10, 10 - 10 * (p - pb) / pb)) for _, p in lev]


def _ref_group(rows, i: int) -> float:
    weights = [w or 0 for _, w, _ in rows]
    if sum(weights) == 0:
        weights = [1] * len(rows)  # lik vekt når ingen undervekter er oppgitt
    return sum((p[i] or 0) * w for (_, _, p), w in zip(rows, weights)) / sum(weights)


def _ref_scores() -> tuple[dict[str, list[float]], list[float]]:
    prispoeng = _ref_prispoeng()
    groups = {
        navn: [
            prispoeng[i] if typ == "Pris" else _ref_group(UNDER[j], i)
            for i in range(len(LEVERANDORER))
        ]
        for j, (navn, typ, _, _) in enumerate(KRITERIER)
    }
    tw = sum(k[2] for k in KRITERIER)
    totals = [
        sum(groups[k[0]][i] * k[2] for k in KRITERIER) / tw
        for i in range(len(LEVERANDORER))
    ]
    return groups, totals


# ── Hjelpere ──


def _setup(
    wb, layout: Layout, leverandorer, kriterier, under, *, kriteriebegrunnelse=True
) -> None:
    """Fyll malen.

    under: kriterieindeks → [(navn, vekt, poeng-liste[, begrunnelser])].
    Uten begrunnelser skrives «Begrunnelse» der det er poeng.
    """
    op, kr, ev = wb[ARK_OPPSETT], wb[ARK_KRITERIER], wb[ARK_EVALUERING]
    for i, (navn, pris) in enumerate(leverandorer):
        op.cell(layout.lev_row(i), 1, navn)
        op.cell(layout.lev_row(i), 2, pris)
    for j, (navn, typ, vekt, antall) in enumerate(kriterier):
        r = layout.krit_row(j)
        kr.cell(r, 1, navn)
        kr.cell(r, 2, typ)
        kr.cell(r, 3, vekt)
        kr.cell(r, 4, antall)
        if kriteriebegrunnelse and antall:
            for i in range(len(leverandorer)):
                ev.cell(layout.eval_group_row(j), layout.eval_note_col(i), "Samlet")
    for j, rows in under.items():
        for k, row in enumerate(rows):
            navn, vekt, poeng = row[:3]
            begr = row[3] if len(row) > 3 else None
            r = layout.eval_sub_row(j, k)
            ev.cell(r, 2, navn)
            ev.cell(r, 3, vekt)
            for i, p in enumerate(poeng):
                ev.cell(r, layout.eval_score_col(i), p)
                note = "Begrunnelse" if begr is None else begr[i]
                if p is not None and note:
                    ev.cell(r, layout.eval_note_col(i), note)


def _fill(path: Path, layout: Layout) -> None:
    wb = build_workbook(layout)
    _setup(wb, layout, LEVERANDORER, KRITERIER, UNDER)
    wb.save(path)


def _summary(wb, key: str):
    """Verdi i konklusjonsblokken øverst i Resultat."""
    return wb[ARK_RESULTAT].cell(Layout().res_summary_row(key), 2).value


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


def _run(tmp_path: Path, wb, name: str = "mal.xlsx"):
    src = tmp_path / "in" / name
    src.parent.mkdir(exist_ok=True)
    wb.save(src)
    return openpyxl.load_workbook(_recalc(src, tmp_path), data_only=True)


# ── Struktur ──


def test_ark_og_navn():
    wb = build_workbook()
    assert wb.sheetnames == ["Oppsett", "Kriterier", "Evaluering", "Resultat", "Metode"]
    for name in (
        "LevNavn",
        "LevGyldigPris",
        "LavestePris",
        "KritNavn",
        "KritType",
        "KritVekt",
    ):
        assert name in wb.defined_names
    assert all(ws.protection.sheet for ws in wb.worksheets)
    assert all(not ws.sheet_view.showGridLines for ws in wb.worksheets)


def test_layout_dimensjoner():
    layout = Layout(leverandorer=3, kriterier=4, underkriterier=3)
    ev = build_workbook(layout)[ARK_EVALUERING]
    assert layout.eval_group_row(1) == layout.eval_sub_row(0, 2) + 1
    assert ev.max_row == layout.eval_last
    assert ev.max_column == layout.eval_helper_col
    for c in (layout.eval_flag_col, layout.eval_weight_col, layout.eval_helper_col):
        assert ev.column_dimensions[openpyxl.utils.get_column_letter(c)].hidden
    # Kriterieraden henter navn fra Kriterier; underkriterienavn er inndata
    assert ev.cell(layout.eval_group_row(0), 2).value.startswith("=IF(")
    assert ev.cell(layout.eval_sub_row(0, 0), 2).protection.locked is False
    # Begrunnelse for hele kriteriet er inndata på kriterieraden
    group_note = ev.cell(layout.eval_group_row(0), layout.eval_note_col(0))
    assert group_note.protection.locked is False
    # Ingen fast radhøyde: raden skal vokse med teksten
    assert ev.row_dimensions[layout.eval_first].height is None


@pytest.mark.parametrize("size", [(1, 1, 1), (5, 6, 5), (20, 30, 15)])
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
    assert any(dv.type == "whole" for dv in dvs)  # antall underkriterier


@pytest.mark.parametrize(
    "kwargs", [{"leverandorer": 0}, {"kriterier": 31}, {"underkriterier": 16}]
)
def test_ugyldig_layout(kwargs):
    with pytest.raises(ValueError):
        Layout(**kwargs)


def test_cli(tmp_path):
    out = tmp_path / "mal.xlsx"
    assert main(["-o", str(out), "--leverandorer", "3", "--underkriterier", "4"]) == 0
    ev = openpyxl.load_workbook(out)[ARK_EVALUERING]
    layout = Layout(leverandorer=3, underkriterier=4)
    assert ev.max_column == layout.eval_helper_col
    assert ev.max_row == layout.eval_last


# ── Omberegning ──


@pytest.fixture(scope="module")
def beregnet(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("evalueringsark")
    # Tomme leverandør-, kriterie- og underkriterieplasser med vilje
    layout = Layout(leverandorer=4, kriterier=6, underkriterier=4)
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
    res, ev = wb[ARK_RESULTAT], wb[ARK_EVALUERING]
    groups, totals = _ref_scores()
    for j, (navn, *_rest) in enumerate(KRITERIER):
        r, g = layout.res_row(j), layout.eval_group_row(j)
        assert res.cell(r, 1).value == navn
        assert ev.cell(g, 2).value == navn
        for i in range(len(LEVERANDORER)):
            expected = pytest.approx(groups[navn][i])
            assert res.cell(r, layout.res_lev_col(i)).value == expected
            assert ev.cell(g, layout.eval_score_col(i)).value == expected
    for i, expected in enumerate(totals):
        total = res.cell(layout.res_total_row, layout.res_lev_col(i)).value
        assert total == pytest.approx(expected)
    # Leverandør uten navn gir tom kolonne
    assert res.cell(layout.res_total_row, layout.res_lev_col(3)).value in (None, "")


def test_rader_etter_antall(beregnet):
    layout, wb = beregnet
    ev = wb[ARK_EVALUERING]

    def flag(j, k):
        return ev.cell(layout.eval_sub_row(j, k), layout.eval_flag_col).value

    assert [flag(0, k) for k in range(4)] == [1, 1, 0, 0]  # antall 2
    assert [flag(1, k) for k in range(4)] == [1, 0, 0, 0]  # antall 0: én rad
    assert [flag(3, k) for k in range(4)] == [0, 0, 0, 0]  # pris
    assert [flag(4, k) for k in range(4)] == [0, 0, 0, 0]  # tom plass
    assert ev.cell(layout.eval_sub_row(0, 1), 1).value == "1.2"
    assert ev.cell(layout.eval_sub_row(1, 0), 1).value == "–"
    assert ev.cell(layout.eval_sub_row(0, 2), 1).value in (None, "")


def test_rangering_og_oppsummering(beregnet):
    layout, wb = beregnet
    res = wb[ARK_RESULTAT]
    _, totals = _ref_scores()
    order = sorted(range(len(totals)), key=lambda i: -totals[i])
    for rank, i in enumerate(order, start=1):
        assert res.cell(layout.res_rank_row, layout.res_lev_col(i)).value == rank
    margin = totals[order[0]] - totals[order[1]]
    # Ett poeng og én begrunnelse mangler: resultatet er foreløpig
    assert _summary(wb, "leder") == LEVERANDORER[order[0]][0] + FORELOPIG
    assert _summary(wb, "margin") == pytest.approx(margin)
    if margin >= ROBUST[0]:
        expected_rob = ROBUST[1]
    elif margin >= MODERAT[0]:
        expected_rob = MODERAT[1]
    else:
        expected_rob = SAARBART
    assert _summary(wb, "robusthet") == expected_rob
    assert _summary(wb, "status") == "Foreløpig – 2 felt mangler (se Fremdrift)"
    assert _summary(wb, "kontroll") == "OK"
    assert _summary(wb, "fremdrift") == (
        "17 av 18 poeng · 17 av 18 begrunnelser · 6 av 6 kriterievurderinger"
    )


def test_andel_av_total(beregnet):
    layout, wb = beregnet
    ev = wb[ARK_EVALUERING]
    grupper = [
        ev.cell(layout.eval_group_row(j), 4).value for j in range(len(KRITERIER))
    ]
    assert grupper == pytest.approx([40, 20, 10, 30])
    under = [
        ev.cell(layout.eval_sub_row(j, k), 4).value
        for j, rows in UNDER.items()
        for k in range(len(rows))
    ]
    assert sum(under) == pytest.approx(70)  # kvalitet = 100 − prisvekt
    assert under[0] == pytest.approx(40 * 0.6)


def test_sensitivitet(beregnet):
    layout, wb = beregnet
    res = wb[ARK_RESULTAT]
    groups, totals = _ref_scores()
    lead = max(range(len(totals)), key=lambda i: totals[i])
    sw = sum(k[2] for k in KRITERIER)
    for j, (navn, typ, w, _) in enumerate(KRITERIER):
        s_l = groups[navn][lead]
        for i in range(len(LEVERANDORER)):
            poeng = res.cell(layout.sens_poeng_row(j), layout.res_lev_col(i)).value
            vekt = res.cell(layout.sens_vekt_row(j), layout.res_lev_col(i)).value
            if i == lead:
                assert poeng in ("–", None, "") and vekt == "–"
                continue
            s_i = groups[navn][i]
            # Poeng som må til
            if typ == "Pris":
                assert poeng in (None, "")
            else:
                delta = (totals[lead] - totals[i]) * sw / w
                if s_i + delta > 10:
                    assert poeng == IKKE_MULIG
                else:
                    assert poeng == pytest.approx(delta)
            # Vekt som snur (som sensitivity.svelte.ts)
            other_i = totals[i] * sw - w * s_i
            other_l = totals[lead] * sw - w * s_l
            if abs(s_l - s_i) < 1e-4:
                assert vekt in (None, "")
                continue
            flip = (other_i - other_l) / (s_l - s_i)
            if 0 <= flip <= 100:
                assert vekt == pytest.approx(flip)
            else:
                assert vekt in (None, "")
    # Ubrukt leverandørkolonne er tom
    assert res.cell(layout.sens_poeng_row(0), layout.res_lev_col(3)).value in (None, "")


def test_lik_vekt_uten_undervekter(tmp_path):
    layout = Layout(leverandorer=2, kriterier=1, underkriterier=3)
    wb = build_workbook(layout)
    _setup(
        wb,
        layout,
        [("A", None), ("B", None)],
        [("Kvalitet", "Kvalitet", 100, 3)],
        {0: [("a", None, [9, 3]), ("b", None, [6, 3]), ("c", None, [3, 9])]},
    )
    out = _run(tmp_path, wb)
    ev, g = out[ARK_EVALUERING], layout.eval_group_row(0)
    assert ev.cell(g, layout.eval_score_col(0)).value == pytest.approx(6)
    assert ev.cell(g, layout.eval_score_col(1)).value == pytest.approx(5)
    assert (
        out[ARK_KRITERIER].cell(layout.krit_row(0), 6).value
        == "OK – lik vekt på underkriteriene"
    )
    assert _summary(out, "status") == STATUS_KOMPLETT


def test_kontroll_i_kriterier(tmp_path):
    layout = Layout(leverandorer=1, kriterier=4, underkriterier=3)
    wb = build_workbook(layout)
    _setup(
        wb,
        layout,
        [],
        [
            ("Kvalitet", "Kvalitet", 50, 2),
            ("Pris", "Pris", 30, 0),
            ("Service", "Kvalitet", 10, 0),
            ("Ett", "Kvalitet", 5, 1),
        ],
        {0: [("a", 50, []), ("b", 20, [])], 3: [("x", 40, [])]},
    )
    out = _run(tmp_path, wb)
    kontroll = [out[ARK_KRITERIER].cell(layout.krit_row(j), 6).value for j in range(4)]
    assert kontroll == [
        "Undervekter summerer til 70 (skal være 100)",
        "OK – prispoeng fra Oppsett",
        "OK – vurderes samlet",
        "OK",  # ett underkriterium trenger ingen undervekt
    ]
    assert (
        out[ARK_KRITERIER]
        .cell(layout.krit_sum_row, 6)
        .value.startswith("Kriterievektene summerer til 95")
    )
    assert _summary(out, "kontroll") == KONTROLL_KRITERIER


def test_kontroll_grener_i_kriterier(tmp_path):
    layout = Layout(leverandorer=1, kriterier=5, underkriterier=1)
    wb = build_workbook(layout)
    _setup(
        wb,
        layout,
        [],
        [
            (None, "Kvalitet", 10, 0),
            ("Dobbel", "Kvalitet", 10, 0),
            ("Dobbel", "Kvalitet", 10, 0),
            ("Utype", None, 10, 0),
            ("Uvekt", "Kvalitet", None, 0),
        ],
        {},
    )
    out = _run(tmp_path, wb)
    kontroll = [out[ARK_KRITERIER].cell(layout.krit_row(j), 6).value for j in range(5)]
    assert kontroll == [
        "Mangler navn",
        "Navnet er brukt flere ganger",
        "Navnet er brukt flere ganger",
        "Velg type",
        "Mangler vekt",
    ]


def test_kanttilfeller(tmp_path):
    """Pris uten navn, delt førsteplass og manglende type."""
    layout = Layout(leverandorer=3, kriterier=3, underkriterier=2)
    wb = build_workbook(layout)
    _setup(
        wb,
        layout,
        [("A", 100), ("B", 100), (None, 50)],
        [
            ("Kvalitet?", "Kvalitet", 50, 0),
            ("Kvalitet1", None, 20, 0),
            ("Pris", "Pris", 30, 0),
        ],
        {0: [(None, None, [8, 8])], 1: [(None, None, [2, 2])]},
    )
    out = _run(tmp_path, wb)
    res, okr = out[ARK_RESULTAT], out[ARK_KRITERIER]

    # Pris uten leverandørnavn påvirker ikke Pb
    assert out[ARK_OPPSETT].cell(layout.pb_row, 2).value == 100
    assert out[ARK_OPPSETT].cell(layout.lev_row(0), 3).value == pytest.approx(10)
    assert res.cell(layout.res_row(0), layout.res_lev_col(0)).value == pytest.approx(8)
    assert okr.cell(layout.krit_row(0), 6).value == "OK – vurderes samlet"
    # Manglende type vises tomt, ikke 0
    assert res.cell(layout.res_row(1), 2).value in (None, "")
    # Delt førsteplass, foreløpig fordi Kriterier har avvik (Velg type)
    assert _summary(out, "leder") == DELT_FORSTEPLASS + FORELOPIG


def test_tom_mal_er_noytral(tmp_path):
    layout = Layout(leverandorer=2, kriterier=2, underkriterier=2)
    out = _run(tmp_path, build_workbook(layout))
    assert out[ARK_KRITERIER].cell(layout.krit_sum_row, 6).value == LEGG_INN_KRITERIER
    assert _summary(out, "leder") in (None, "")
    assert _summary(out, "robusthet") in (None, "")
    assert _summary(out, "status") == STATUS_IKKE_STARTET
    assert _summary(out, "kontroll") == LEGG_INN_KRITERIER
    assert _summary(out, "fremdrift") == INGEN_RADER
    flags = {
        out[ARK_EVALUERING].cell(layout.eval_sub_row(j, k), layout.eval_flag_col).value
        for j in range(2)
        for k in range(2)
    }
    assert flags == {FLAG_SUB_INAKTIV}


def test_leder_tom_uten_poeng(tmp_path):
    layout = Layout(leverandorer=2, kriterier=1, underkriterier=1)
    wb = build_workbook(layout)
    _setup(wb, layout, [("A", None), ("B", None)], [], {})
    assert _summary(_run(tmp_path, wb), "leder") in (None, "")


def test_kun_pris_er_komplett(tmp_path):
    layout = Layout(leverandorer=2, kriterier=1, underkriterier=1)
    wb = build_workbook(layout)
    _setup(wb, layout, [("A", 100), ("B", 150)], [("Pris", "Pris", 100, 0)], {})
    out = _run(tmp_path, wb)
    assert _summary(out, "status") == STATUS_KOMPLETT
    assert _summary(out, "leder") == "A"
    assert _summary(out, "margin") == pytest.approx(5)
    assert _summary(out, "robusthet") == ROBUST[1]


def test_en_leverandor(tmp_path):
    layout = Layout(leverandorer=1, kriterier=1, underkriterier=1)
    wb = build_workbook(layout)
    _setup(
        wb,
        layout,
        [("A", None)],
        [("Kvalitet", "Kvalitet", 100, 0)],
        {0: [(None, None, [8])]},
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
        ("poeng_uten_navn", KONTROLL_UTEN_NAVN),
        ("innhold_i_ubrukt_rad", KONTROLL_UBRUKT),
    ],
)
def test_kontroller_fanger_inndatafeil(tmp_path, scenario, expected):
    layout = Layout(leverandorer=3, kriterier=2, underkriterier=2)
    wb = build_workbook(layout)
    lev = [("A", 100), ("B", 120)]
    under = {0: [(None, None, [5, 9])]}
    if scenario == "pris_mangler":
        lev[1] = ("B", None)
    elif scenario == "pris_som_tekst":
        lev[1] = ("B", "1 000 000")
    elif scenario == "poeng_som_tekst":
        under = {0: [(None, None, [5, "9"])]}
    elif scenario == "poeng_uten_navn":
        under = {0: [(None, None, [5, 9, 7])]}
    elif scenario == "innhold_i_ubrukt_rad":
        # Antall 0 gir én rad; rad 2 er ikke i bruk
        under = {0: [(None, None, [5, 9]), ("Glemt", None, [7, 7])]}
    _setup(
        wb,
        layout,
        lev,
        [("Kvalitet", "Kvalitet", 50, 0), ("Pris", "Pris", 50, 0)],
        under,
    )
    out = _run(tmp_path, wb)
    assert _summary(out, "kontroll") == expected
    assert _summary(out, "status") == STATUS_AVVIK
    assert _summary(out, "leder").endswith(FORELOPIG)
    if scenario == "innhold_i_ubrukt_rad":
        ev = out[ARK_EVALUERING]
        flags = [
            ev.cell(layout.eval_sub_row(0, k), layout.eval_flag_col).value
            for k in range(2)
        ]
        assert flags == [FLAG_SUB_AKTIV, FLAG_SUB_INAKTIV]
