"""Tester for blank evalueringsmal (poengmodell).

Omberegningstestene fyller malen, lar LibreOffice regne formlene og sammenligner
med en referanseberegning som speiler `evaluation-computations.ts` og
`sensitivity.svelte.ts`. Merk: LibreOffice sammenligner likhet litt annerledes
enn Excel, derfor rundes totalene i malen (se test_nesten_likhet).
"""

from __future__ import annotations

import random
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
    BARE_PRIS,
    DELT_FORSTEPLASS,
    FLAG_KRIT_ENKEL,
    FLAG_KRIT_UBRUKT,
    FLAG_KRIT_VURDERES,
    FLAG_SUB_AKTIV,
    FLAG_SUB_INAKTIV,
    FORELOPIG,
    IKKE_MULIG,
    INGEN_RADER,
    INGEN_VIPP,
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
    STABIL,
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


def _ref_scores(kriterier=KRITERIER, under=UNDER, lev=LEVERANDORER):
    prispoeng = _ref_prispoeng(lev) if any(k[1] == "Pris" for k in kriterier) else None
    groups = {
        navn: [
            prispoeng[i] if typ == "Pris" else _ref_group(under[j], i)
            for i in range(len(lev))
        ]
        for j, (navn, typ, _, _) in enumerate(kriterier)
    }
    tw = sum(k[2] for k in kriterier)
    totals = [
        sum(groups[k[0]][i] * k[2] for k in kriterier) / tw for i in range(len(lev))
    ]
    return groups, totals


# ── Hjelpere ──


def _setup(
    wb,
    layout: Layout,
    leverandorer,
    kriterier,
    under,
    *,
    kriteriebegrunnelse=True,
    samlet=True,
) -> None:
    """Fyll malen.

    under: kriterieindeks → [(navn, vekt, poeng-liste[, begrunnelser])].
    Uten begrunnelser skrives «Begrunnelse» der det er poeng. Kriterievurdering
    (2+ underkriterier) og samlet vurdering (kvalitet) fylles som standard.
    """
    op, kr, ev = wb[ARK_OPPSETT], wb[ARK_KRITERIER], wb[ARK_EVALUERING]
    res = wb[ARK_RESULTAT]
    # Fjern forhåndsutfylt Pris; testene legger inn egne kriterier
    kr.cell(layout.krit_row(0), 1).value = None
    kr.cell(layout.krit_row(0), 2).value = None
    for i, (navn, pris) in enumerate(leverandorer):
        op.cell(layout.lev_row(i), 1, navn)
        op.cell(layout.lev_row(i), 2, pris)
    for j, (navn, typ, vekt, antall) in enumerate(kriterier):
        r = layout.krit_row(j)
        kr.cell(r, 1, navn)
        kr.cell(r, 2, typ)
        kr.cell(r, 3, vekt)
        kr.cell(r, 4, antall)
        if kriteriebegrunnelse and isinstance(antall, int) and antall >= 2:
            for i in range(len(leverandorer)):
                ev.cell(layout.eval_group_row(j), layout.eval_note_col(i), "Samlet")
        if samlet and navn and typ != "Pris":
            res.cell(layout.res_row(j), layout.res_samlet_col, "Sammenligning")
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
                if p is not None and note is not None and note != "":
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
        timeout=300,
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
        "SamletVurdering",
    ):
        assert name in wb.defined_names
    assert all(ws.protection.sheet for ws in wb.worksheets)
    assert all(not ws.sheet_view.showGridLines for ws in wb.worksheets)


def test_layout_dimensjoner():
    layout = Layout(leverandorer=3, kriterier=4, underkriterier=3)
    wb = build_workbook(layout)
    ev = wb[ARK_EVALUERING]
    assert layout.eval_group_row(1) == layout.eval_sub_row(0, 2) + 1
    assert ev.max_row == layout.eval_last
    assert ev.max_column == layout.eval_helper_col
    for c in (
        layout.eval_flag_col,
        layout.eval_weight_col,
        layout.eval_problem_col,
        layout.eval_helper_col,
    ):
        assert ev.column_dimensions[openpyxl.utils.get_column_letter(c)].hidden
    # Kriterieraden henter navn fra Kriterier; underkriterienavn er inndata
    assert ev.cell(layout.eval_group_row(0), 2).value.startswith("=IF(")
    assert ev.cell(layout.eval_sub_row(0, 0), 2).protection.locked is False
    # Begrunnelse for hele kriteriet er inndata på kriterieraden
    group_note = ev.cell(layout.eval_group_row(0), layout.eval_note_col(0))
    assert group_note.protection.locked is False
    # Samlet vurdering er inndata i Resultat
    res = wb[ARK_RESULTAT]
    assert res.cell(layout.res_row(0), layout.res_samlet_col).protection.locked is False
    # Ingen fast radhøyde: raden skal vokse med teksten
    assert ev.row_dimensions[layout.eval_first].height is None


@pytest.mark.parametrize("size", [(1, 1, 1), (5, 6, 4), (20, 30, 15)])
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


def test_formler_innenfor_excel_grenser():
    wb = build_workbook(Layout(20, 30, 15))
    longest = max(
        len(c.value)
        for ws in wb.worksheets
        for row in ws.iter_rows()
        for c in row
        if isinstance(c.value, str) and c.value.startswith("=")
    )
    assert longest < 8192


def test_valideringer_haandheves():
    wb = build_workbook()
    dvs = [dv for ws in wb.worksheets for dv in ws.data_validations.dataValidation]
    assert len(dvs) >= 8
    assert all(dv.showErrorMessage for dv in dvs)
    assert any(dv.type == "whole" for dv in dvs)  # antall underkriterier
    assert any(dv.promptTitle == "Kriterievurdering" for dv in dvs)


@pytest.mark.parametrize(
    "kwargs", [{"leverandorer": 0}, {"kriterier": 31}, {"underkriterier": 16}]
)
def test_ugyldig_layout(kwargs):
    with pytest.raises(ValueError):
        Layout(**kwargs)


def test_cli(tmp_path):
    out = tmp_path / "mal.xlsx"
    assert main(["-o", str(out), "--leverandorer", "3", "--underkriterier", "5"]) == 0
    ev = openpyxl.load_workbook(out)[ARK_EVALUERING]
    layout = Layout(leverandorer=3, underkriterier=5)
    assert ev.max_column == layout.eval_helper_col
    assert ev.max_row == layout.eval_last
    kr = openpyxl.load_workbook(out)[ARK_KRITERIER]
    assert kr.cell(layout.krit_row(0), 1).value == "Pris"

    main(["-o", str(out), "--uten-pris"])
    kr = openpyxl.load_workbook(out)[ARK_KRITERIER]
    assert kr.cell(Layout().krit_row(0), 1).value is None


def test_cli_ugyldig(capsys):
    with pytest.raises(SystemExit):
        main(["--leverandorer", "0"])
    assert "leverandorer" in capsys.readouterr().err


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


def test_flagg(beregnet):
    layout, wb = beregnet
    ev = wb[ARK_EVALUERING]

    def flag(row):
        return ev.cell(row, layout.eval_flag_col).value

    def sub(j):
        return [flag(layout.eval_sub_row(j, k)) for k in range(4)]

    assert sub(0) == [1, 1, 0, 0]  # antall 2
    assert sub(1) == [1, 0, 0, 0]  # antall 0: én rad
    assert sub(3) == [0, 0, 0, 0]  # pris
    assert sub(4) == [0, 0, 0, 0]  # tom plass
    groups = [flag(layout.eval_group_row(j)) for j in range(5)]
    assert groups == [
        FLAG_KRIT_VURDERES,  # 2 underkriterier
        FLAG_KRIT_ENKEL,  # vurderes samlet
        FLAG_KRIT_VURDERES,  # 3 underkriterier
        FLAG_KRIT_ENKEL,  # pris
        FLAG_KRIT_UBRUKT,
    ]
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
    assert _summary(wb, "nr2") == LEVERANDORER[order[1]][0]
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
        "Poeng 17/18 · Begrunnelser 17/18 · Kriterievurderinger 6/6"
        " · Samlede vurderinger 3/3"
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
    """Uavhengig sjekk: vekt som snur regnes som i sensitivity.svelte.ts."""
    layout, wb = beregnet
    res = wb[ARK_RESULTAT]
    groups, totals = _ref_scores()
    lead = max(range(len(totals)), key=lambda i: totals[i])
    sw = sum(k[2] for k in KRITERIER)
    best = None
    for j, (navn, typ, w, _) in enumerate(KRITERIER):
        for i in range(len(LEVERANDORER)):
            poeng = res.cell(layout.sens_poeng_row(j), layout.res_lev_col(i)).value
            vekt = res.cell(layout.sens_vekt_row(j), layout.res_lev_col(i)).value
            if i == lead:
                assert poeng in ("–", None, "") and vekt == "–"
                continue
            # Poeng som må til
            if typ == "Pris":
                assert poeng in (None, "")
            else:
                delta = (totals[lead] - totals[i]) * sw / w
                if groups[navn][i] + delta > 10:
                    assert poeng == IKKE_MULIG
                else:
                    assert poeng == pytest.approx(delta)
                    if best is None or delta < best[0]:
                        best = (delta, LEVERANDORER[i][0], navn)
            # Vekt som snur – appens algoritme: summer de andre kriteriene direkte
            w_other = sum(groups[k[0]][lead] * k[2] for k in KRITERIER if k[0] != navn)
            c_other = sum(groups[k[0]][i] * k[2] for k in KRITERIER if k[0] != navn)
            den = groups[navn][lead] - groups[navn][i]
            if abs(den) <= 1e-4:
                assert vekt == INGEN_VIPP
                continue
            flip = (c_other - w_other) / den
            if 0 <= flip <= 100:
                assert vekt == pytest.approx(flip)
            else:
                assert vekt == INGEN_VIPP
    # Ubrukt leverandørkolonne er tom
    assert res.cell(layout.sens_poeng_row(0), layout.res_lev_col(3)).value in (None, "")
    # Nærmeste vippepunkt løftes opp i konklusjonen
    vipp = _summary(wb, "vippepunkt")
    assert vipp.startswith(f"{best[1]} trenger +") and vipp.endswith(f" på {best[2]}")


def test_maks_storrelse(tmp_path):
    """20 leverandører, 30 kriterier, 15 underkriterier: riktige totaler, ingen feil."""
    layout = Layout(20, 30, 15)
    rnd = random.Random(118)
    lev = [(f"L{i}", rnd.randint(500, 1500) * 1000) for i in range(20)]
    # Vekter som summerer til 100, så Kontroller er OK
    kriterier = [(f"K{j}", "Kvalitet", 3, 15) for j in range(29)]
    kriterier.append(("Pris", "Pris", 13, 0))
    undervekter = [7] * 14 + [2]
    under = {
        j: [
            (f"U{k}", undervekter[k], [rnd.randint(0, 10) for _ in range(20)])
            for k in range(15)
        ]
        for j in range(29)
    }
    wb = build_workbook(layout)
    _setup(wb, layout, lev, kriterier, under)
    out = _run(tmp_path, wb)
    _, totals = _ref_scores(kriterier, under, lev)
    res = out[ARK_RESULTAT]
    for i, expected in enumerate(totals):
        total = res.cell(layout.res_total_row, layout.res_lev_col(i)).value
        assert total == pytest.approx(expected, abs=1e-8)
    errors = [
        f"{ws.title}!{c.coordinate}"
        for ws in out.worksheets
        for row in ws.iter_rows()
        for c in row
        if isinstance(c.value, str) and c.value.startswith("#")
    ]
    assert errors == []
    assert _summary(out, "status") == STATUS_KOMPLETT


def test_nesten_likhet(tmp_path):
    """Matematisk like totaler skal gi delt førsteplass, ikke flyttallsvinner."""
    layout = Layout(leverandorer=2, kriterier=2, underkriterier=3)
    wb = build_workbook(layout)
    _setup(
        wb,
        layout,
        [("A", None), ("B", None)],
        [("K1", "Kvalitet", 30, 3), ("K2", "Kvalitet", 70, 3)],
        {
            0: [("a", None, [10, 10]), ("b", None, [2, 9]), ("c", None, [0, 0])],
            1: [("a", None, [10, 10]), ("b", None, [10, 10]), ("c", None, [5, 2])],
        },
    )
    out = _run(tmp_path, wb)
    res = out[ARK_RESULTAT]
    ranks = [
        res.cell(layout.res_rank_row, layout.res_lev_col(i)).value for i in range(2)
    ]
    assert ranks == [1, 1]
    assert _summary(out, "leder") == DELT_FORSTEPLASS
    assert _summary(out, "margin") == 0
    assert _summary(out, "robusthet") == SAARBART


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
    layout = Layout(leverandorer=1, kriterier=8, underkriterier=3)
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
            ("Uvektet", "Kvalitet", 1, 3),
            ("Tekst", "Kvalitet", 1, "3"),
            ("Brøk", "Kvalitet", 1, 2.5),
            ("For mange", "Kvalitet", 1, 8),
        ],
        {
            0: [("a", 50, []), ("b", 20, [])],
            3: [("x", 40, [])],
            4: [("a", 60, []), ("b", 40, []), ("c", None, [])],
        },
    )
    out = _run(tmp_path, wb)
    kontroll = [out[ARK_KRITERIER].cell(layout.krit_row(j), 6).value for j in range(8)]
    assert kontroll == [
        "Undervekter summerer til 70 (skal være 100)",
        "OK – prispoeng fra Oppsett",
        "OK – vurderes samlet",
        "OK",  # ett underkriterium trenger ingen undervekt
        "Underkriterium uten vekt",
        "Antall må være et heltall 0–3",
        "Antall må være et heltall 0–3",
        "Antall må være et heltall 0–3",
    ]
    assert (
        out[ARK_KRITERIER]
        .cell(layout.krit_sum_row, 6)
        .value.startswith("Kriterievektene summerer til 99")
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
    assert _summary(out, "nr2") in (None, "")


@pytest.mark.parametrize("pris", [True, False])
def test_tom_mal_er_noytral(tmp_path, pris):
    layout = Layout(leverandorer=2, kriterier=2, underkriterier=2)
    out = _run(tmp_path, build_workbook(layout, pris=pris))
    kr = out[ARK_KRITERIER]
    assert kr.cell(layout.krit_row(0), 1).value == ("Pris" if pris else None)
    # Forhåndsutfylt Pris uten vekt gir ingen advarsel før noe er lagt inn
    assert kr.cell(layout.krit_row(0), 6).value in (None, "")
    assert out[ARK_KRITERIER].cell(layout.krit_sum_row, 6).value == LEGG_INN_KRITERIER
    for key in ("leder", "nr2", "margin", "robusthet", "vippepunkt"):
        assert _summary(out, key) in (None, ""), key
    assert _summary(out, "status") == STATUS_IKKE_STARTET
    assert _summary(out, "kontroll") == LEGG_INN_KRITERIER
    assert _summary(out, "fremdrift") == INGEN_RADER
    flags = {
        out[ARK_EVALUERING].cell(layout.eval_sub_row(j, k), layout.eval_flag_col).value
        for j in range(2)
        for k in range(2)
    }
    assert flags == {FLAG_SUB_INAKTIV}


def test_forhandsutfylt_pris_i_bruk(tmp_path):
    """Pris-raden blir et vanlig kriterium så snart noe annet legges inn."""
    layout = Layout(leverandorer=2, kriterier=2, underkriterier=1)
    wb = build_workbook(layout)
    kr = wb[ARK_KRITERIER]
    kr.cell(layout.krit_row(1), 1, "Kvalitet")
    kr.cell(layout.krit_row(1), 2, "Kvalitet")
    kr.cell(layout.krit_row(1), 3, 60)
    out = _run(tmp_path, wb)
    assert out[ARK_KRITERIER].cell(layout.krit_row(0), 6).value == "Mangler vekt"
    assert _summary(out, "kontroll") == KONTROLL_KRITERIER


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
    assert _summary(out, "nr2") == "B"
    assert _summary(out, "margin") == pytest.approx(5)
    assert _summary(out, "robusthet") == ROBUST[1]
    assert _summary(out, "fremdrift") == BARE_PRIS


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
    assert _summary(out, "robusthet") == STABIL
    assert _summary(out, "leder") == "A"
    assert _summary(out, "status") == STATUS_KOMPLETT


def test_samlet_vurdering_kreves(tmp_path):
    layout = Layout(leverandorer=2, kriterier=1, underkriterier=1)
    wb = build_workbook(layout)
    _setup(
        wb,
        layout,
        [("A", None), ("B", None)],
        [("Kvalitet", "Kvalitet", 100, 0)],
        {0: [(None, None, [8, 6])]},
        samlet=False,
    )
    out = _run(tmp_path, wb)
    assert _summary(out, "status") == "Foreløpig – 1 felt mangler (se Fremdrift)"
    assert _summary(out, "leder") == "A" + FORELOPIG
    assert _summary(out, "fremdrift").endswith("Samlede vurderinger 0/1")


def test_begrunnelse_tall_teller_mellomrom_ikke(tmp_path):
    layout = Layout(leverandorer=2, kriterier=1, underkriterier=1)
    wb = build_workbook(layout)
    _setup(
        wb,
        layout,
        [("A", None), ("B", None)],
        [("Kvalitet", "Kvalitet", 100, 0)],
        {0: [(None, None, [8, 6], [7, "   "])]},
    )
    out = _run(tmp_path, wb)
    assert _summary(out, "fremdrift").startswith("Poeng 2/2 · Begrunnelser 1/2")


def test_pris_paa_tom_plass_krever_ikke_pris(tmp_path):
    layout = Layout(leverandorer=2, kriterier=2, underkriterier=1)
    wb = build_workbook(layout)
    _setup(
        wb,
        layout,
        [("A", None), ("B", None)],
        [("Kvalitet", "Kvalitet", 100, 0), (None, "Pris", None, None)],
        {0: [(None, None, [8, 6])]},
    )
    out = _run(tmp_path, wb)
    assert _summary(out, "kontroll") == "OK"
    assert _summary(out, "status") == STATUS_KOMPLETT


@pytest.mark.parametrize(
    ("scenario", "expected"),
    [
        ("pris_mangler", KONTROLL_PRIS),
        ("pris_som_tekst", KONTROLL_PRIS),
        ("poeng_som_tekst", KONTROLL_TEKST),
        ("poeng_uten_navn", KONTROLL_UTEN_NAVN),
        ("begrunnelse_uten_navn", KONTROLL_UTEN_NAVN),
        ("innhold_i_ubrukt_rad", KONTROLL_UBRUKT),
        ("tekst_paa_kriterierad_ved_samlet", KONTROLL_UBRUKT),
        ("navn_paa_samlet_rad", KONTROLL_UBRUKT),
        ("type_endret_til_pris", KONTROLL_UBRUKT),
    ],
)
def test_kontroller_fanger_inndatafeil(tmp_path, scenario, expected):
    layout = Layout(leverandorer=3, kriterier=2, underkriterier=2)
    wb = build_workbook(layout)
    lev = [("A", 100), ("B", 120)]
    under = {0: [(None, None, [5, 9])]}
    kriterier = [("Kvalitet", "Kvalitet", 50, 0), ("Pris", "Pris", 50, 0)]
    if scenario == "pris_mangler":
        lev[1] = ("B", None)
    elif scenario == "pris_som_tekst":
        lev[1] = ("B", "1 000 000")
    elif scenario == "poeng_som_tekst":
        under = {0: [(None, None, [5, "9"])]}
    elif scenario == "poeng_uten_navn":
        under = {0: [(None, None, [5, 9, 7])]}
    elif scenario == "begrunnelse_uten_navn":
        under = {0: [(None, None, [5, 9, None])]}
    elif scenario == "innhold_i_ubrukt_rad":
        # Antall 0 gir én rad; rad 2 er ikke i bruk
        under = {0: [(None, None, [5, 9]), ("Glemt", None, [7, 7])]}
    elif scenario == "navn_paa_samlet_rad":
        under = {0: [("Navn", None, [5, 9])]}
    elif scenario == "type_endret_til_pris":
        kriterier[0] = ("Kvalitet", "Pris", 50, 0)
    _setup(wb, layout, lev, kriterier, under)
    ev = wb[ARK_EVALUERING]
    if scenario == "begrunnelse_uten_navn":
        ev.cell(layout.eval_sub_row(0, 0), layout.eval_note_col(2), "Tekst")
    elif scenario == "tekst_paa_kriterierad_ved_samlet":
        ev.cell(layout.eval_group_row(0), layout.eval_note_col(0), "Feil sted")
    out = _run(tmp_path, wb)
    assert _summary(out, "kontroll") == expected
    assert _summary(out, "status") == STATUS_AVVIK
    assert _summary(out, "leder").endswith(FORELOPIG)
    if scenario == "innhold_i_ubrukt_rad":
        evo = out[ARK_EVALUERING]
        flags = [
            evo.cell(layout.eval_sub_row(0, k), layout.eval_flag_col).value
            for k in range(2)
        ]
        assert flags == [FLAG_SUB_AKTIV, FLAG_SUB_INAKTIV]
        # Lenken peker på raden med feilen
        assert evo.cell(layout.HJ_PROBLEM_RAD, layout.eval_helper_col).value == (
            layout.eval_sub_row(0, 1)
        )


# ── Kontrast (WCAG 2.1 AA) ──


def _rgb(color) -> str | None:
    if color is None or color.rgb is None or not isinstance(color.rgb, str):
        return None
    rgb = color.rgb[-6:].upper()
    return None if color.rgb in ("00000000",) else rgb


def _luminance(hex6: str) -> float:
    def channel(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (int(hex6[i : i + 2], 16) / 255 for i in (0, 2, 4))
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def contrast(fg: str, bg: str) -> float:
    hi, lo = sorted((_luminance(fg), _luminance(bg)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def color_pairs(wb):
    """Alle (tekst, bakgrunn, størrelse, fet, sted) malen kan vise.

    Tar med statiske cellestiler, hver betinget formatering lagt oppå cellene den
    gjelder, og tekst over vektstolper (stolpefarge som bakgrunn).
    """
    for ws in wb.worksheets:
        cells = {}
        for row in ws.iter_rows():
            for c in row:
                fill = _rgb(c.fill.fgColor) if c.fill.fill_type == "solid" else None
                cells[c.coordinate] = (
                    _rgb(c.font.color) or "000000",
                    fill or "FFFFFF",
                    c.font.sz or 11,
                    bool(c.font.b),
                    c.value is not None,
                )
                fg, bg, sz, b, has_value = cells[c.coordinate]
                if has_value:
                    yield fg, bg, sz, b, f"{ws.title}!{c.coordinate}"
        for cf in ws.conditional_formatting:
            # Første celle i hvert delområde er representativ (samme stil i området)
            coords = [str(r).split(":")[0] for r in cf.sqref.ranges]
            for rule in cf.rules:
                for coord in coords:
                    fg, bg, sz, b, _ = cells.get(
                        coord, ("000000", "FFFFFF", 11, False, 0)
                    )
                    where = f"{ws.title}!{coord} ({rule.type})"
                    if rule.type == "dataBar":
                        yield fg, _rgb(rule.dataBar.color), sz, b, where
                        continue
                    dxf = rule.dxf
                    if dxf is None:
                        continue
                    if dxf.font is not None and _rgb(dxf.font.color):
                        fg = _rgb(dxf.font.color)
                    if dxf.font is not None and dxf.font.b is not None:
                        b = bool(dxf.font.b)
                    if dxf.fill is not None:
                        bg = _rgb(dxf.fill.fgColor) or _rgb(dxf.fill.bgColor) or bg
                    yield fg, bg, sz, b, where


def test_kontrast():
    """Alle farge-par holder WCAG AA: 4,5:1, eller 3:1 for stor tekst."""
    failures = []
    for fg, bg, size, bold, where in color_pairs(build_workbook(Layout(3, 3, 2))):
        large = size >= 18 or (bold and size >= 14)
        need = 3.0 if large else 4.5
        ratio = contrast(fg, bg)
        if ratio < need:
            failures.append(f"{where}: {fg} på {bg} = {ratio:.2f} (krav {need})")
    assert failures == []
