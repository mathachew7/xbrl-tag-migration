"""Unit test for the FASB deprecation linkbase readers on a tiny synthetic file."""
from __future__ import annotations

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from parse_fasb import read_def_arcs, read_pre_locs, read_xsd  # noqa: E402

DEF = """<?xml version='1.0'?>
<link:linkbase xmlns:link='http://www.xbrl.org/2003/linkbase' xmlns:xlink='http://www.w3.org/1999/xlink'>
 <link:definitionLink xlink:role='http://fasb.org/us-gaap/role/deprecated/deprecated' xlink:type='extended'>
  <link:loc xlink:href='us-gaap-2025.xsd#us-gaap_Old' xlink:label='loc_Old' xlink:type='locator'/>
  <link:loc xlink:href='us-gaap-2025.xsd#us-gaap_New' xlink:label='loc_New' xlink:type='locator'/>
  <link:definitionArc xlink:arcrole='http://www.xbrl.org/2009/arcrole/dep-concept-deprecatedConcept'
     xlink:from='loc_New' xlink:to='loc_Old' xlink:type='arc'/>
 </link:definitionLink>
</link:linkbase>"""

XSD = """<xs:schema xmlns:xs='http://www.w3.org/2001/XMLSchema'>
<xs:element id='us-gaap_Old' name='Old' type='xbrli:monetaryItemType' xbrli:periodType='duration' abstract='false'/>
<xs:element name="Axis" type="xbrldt:dimensionItem" abstract="true"/>
</xs:schema>"""


def test_def_arc_direction(tmp_path):
    p = tmp_path / "d.xml"
    p.write_text(DEF)
    assert read_def_arcs(str(p)) == [("New", "Old", "dep-concept-deprecatedConcept")]
    assert read_pre_locs(str(p)) == {"Old", "New"}


def test_xsd_reader(tmp_path):
    p = tmp_path / "s.xsd"
    p.write_text(XSD)
    x = read_xsd(str(p)).set_index("element")
    assert x.loc["Old", "type"] == "xbrli:monetaryItemType"
    assert x.loc["Old", "period_type"] == "duration"
    assert bool(x.loc["Axis", "abstract"])
