"""The brief's illustrative economics are reproducible from the stated assumptions."""

from scripts.cost_model import Assumptions, model


def test_brief_table_reproduces():
    m = model(Assumptions())
    assert (m["orders"], m["carrier_min"], m["connected_min"]) == (18, 190, 180)
    assert round(m["ai_total"], 2) == 234.00 and round(m["human_total"], 2) == 839.00
    assert round(m["ai_per_order"], 2) == 13.00 and round(m["human_per_order"], 2) == 46.61
