from pathlib import Path

from app.adapters.eschool_client import enrich_school_from_detail, parse_search_results
from app.schemas import SchoolRecord

FIXTURES_DIR = Path(__file__).parent / "fixtures"

SEARCH_HTML = (FIXTURES_DIR / "search_mbogo.html").read_text(encoding="utf-8")
DETAIL_EBENEZER_HTML = (FIXTURES_DIR / "detail_ebenezer.html").read_text(encoding="utf-8")
DETAIL_FAHAD_HTML = (FIXTURES_DIR / "detail_fahad.html").read_text(encoding="utf-8")

DETAIL_UNPUBLISHED_WITH_META_QUIRK = """
<html>
  <head>
    <meta name="description" content="Started on 23rd January 1967 by the Little Sisters of St. Francis.">
  </head>
  <body>
    <h1>Mbogo High School</h1>
    <p>Religion: Muslim</p>
    <p>Gender: girls</p>
    <p>Contact School for Fees</p>
    <table>
      <tr><th>Item</th><th>Amount</th></tr>
      <tr><td>Admission Fee</td><td>50,000</td></tr>
    </table>
  </body>
</html>
"""


def test_parse_search_results_and_unpublished_fees():
    total, records = parse_search_results(
        SEARCH_HTML,
        base_url="https://eschool.ug",
        source_url="https://eschool.ug/find-schools/search?q=mbogo",
    )
    assert total == 6
    assert len(records) == 2

    first = records[0]
    assert first.name == "Mbogo High School"
    assert first.fees_unpublished is True
    assert first.max_tuition_ugx is None

    second = records[1]
    assert second.fees_unpublished is False
    assert second.min_tuition_ugx == 750_000
    assert second.max_tuition_ugx == 1_200_000
    assert second.email_obfuscated is True


def test_enrich_detail_avoids_meta_quirk_and_parses_tables():
    mbogo = SchoolRecord(
        name="Mbogo High School",
        detail_url="https://eschool.ug/schools/mbogo-high-school",
        verified_source_url="https://eschool.ug/schools/mbogo-high-school",
    )
    enrich_school_from_detail(mbogo, DETAIL_UNPUBLISHED_WITH_META_QUIRK, mbogo.detail_url)
    assert mbogo.religion == "Muslim"
    assert mbogo.gender == "girls"
    assert mbogo.fees_unpublished is True
    assert any(item.amount_ugx == 50_000 for item in mbogo.fee_breakdown)

    fahad = SchoolRecord(
        name="King Fahad Islamic Secondary School",
        detail_url="https://eschool.ug/schools/king-fahad-islamic-ss",
        verified_source_url="https://eschool.ug/schools/king-fahad-islamic-ss",
    )
    enrich_school_from_detail(fahad, DETAIL_FAHAD_HTML, fahad.detail_url)
    assert fahad.max_tuition_ugx == 1_200_000
    assert fahad.min_tuition_ugx == 750_000
    assert fahad.email_obfuscated is True
    assert len(fahad.fee_breakdown) == 2


def test_ebenezer_fee_boundary_985k_vs_990k():
    ebenezer = SchoolRecord(
        name="Ebenezer Secondary School, Kisugu",
        detail_url="https://eschool.ug/schools/ebenezer-secondary-school-kisugu",
        verified_source_url="https://eschool.ug/schools/ebenezer-secondary-school-kisugu",
    )
    enrich_school_from_detail(ebenezer, DETAIL_EBENEZER_HTML, ebenezer.detail_url)

    assert ebenezer.max_tuition_ugx == 990_000
    # 985,000 is below the 990,000 tier; 990,000 meets it
    assert 985_000 < ebenezer.max_tuition_ugx
    assert 990_000 <= ebenezer.max_tuition_ugx
