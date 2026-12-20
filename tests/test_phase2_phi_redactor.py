"""PHI/PII redaction audit verifying zero raw personal identifier leakage and valid XML roundtrip."""

from __future__ import annotations

import xml.etree.ElementTree as ET

from rocky_builder.explorer.redactor import LocalPhiRedactor


def test_phi_redactor_scrubs_all_identifiers_and_preserves_valid_xml_and_shapes() -> None:
    redactor = LocalPhiRedactor(known_names=["Brad Ree", "Brad", "Joan Novacek"])

    raw_xml = (
        '<hierarchy rotation="0">'
        '<node package="org.dignityhealth.healthelife.chw_ca.play" class="android.widget.TextView" '
        'resource-id="org.dignityhealth.healthelife.chw_ca.play:id/header" text="Medications" '
        'content-desc="" hint="" clickable="false" focusable="false" focused="false" enabled="true" '
        'selected="false" password="false" scrollable="false" bounds="[20,80][780,130]" />'
        '<node package="org.dignityhealth.healthelife.chw_ca.play" class="android.widget.EditText" '
        'resource-id="org.dignityhealth.healthelife.chw_ca.play:id/password" text="MyUltraSecret99!" '
        'content-desc="" hint="Password" clickable="true" focusable="true" focused="false" enabled="true" '
        'selected="false" password="true" scrollable="false" bounds="[20,140][780,200]" />'
        '<node package="org.dignityhealth.healthelife.chw_ca.play" class="android.widget.TextView" '
        'resource-id="org.dignityhealth.healthelife.chw_ca.play:id/patient_info" '
        'text="Brad Ree | bradree13@gmail.com | (650) 499-6915" '
        'content-desc="DOB: 04/12/1978 SSN 123-45-6789" hint="" clickable="false" focusable="false" '
        'focused="false" enabled="true" selected="false" password="false" scrollable="false" bounds="[20,210][780,260]" />'
        '<node package="org.dignityhealth.healthelife.chw_ca.play" class="android.widget.TextView" '
        'resource-id="org.dignityhealth.healthelife.chw_ca.play:id/rx_meta" '
        'text="Rx #RX987654321 | Dr. Joan Novacek | 742 Evergreen Ave" '
        'content-desc="" hint="" clickable="false" focusable="false" focused="false" enabled="true" '
        'selected="false" password="false" scrollable="false" bounds="[20,270][780,320]" />'
        '<node package="org.dignityhealth.healthelife.chw_ca.play" class="android.widget.TextView" '
        'resource-id="org.dignityhealth.healthelife.chw_ca.play:id/price_and_time" '
        'text="$12.34 | 14:05 | 12/19/2026" '
        'content-desc="" hint="" clickable="false" focusable="false" focused="false" enabled="true" '
        'selected="false" password="false" scrollable="false" bounds="[20,330][780,380]" />'
        '<node package="org.dignityhealth.healthelife.chw_ca.play" class="android.widget.TextView" '
        'resource-id="org.dignityhealth.healthelife.chw_ca.play:id/clinical_note" '
        'text="Patient reports intermittent knee discomfort after hiking in Calaveras County last weekend and discussed adjusting ibuprofen dosage." '
        'content-desc="" hint="" clickable="false" focusable="false" focused="false" enabled="true" '
        'selected="false" password="false" scrollable="false" bounds="[20,390][780,480]" />'
        "</hierarchy>"
    )

    redacted_xml = redactor.redact_xml(raw_xml)

    # 1. Valid XML round-trip & structural attributes preserved
    root = ET.fromstring(redacted_xml)
    nodes = list(root.iter("node"))
    assert len(nodes) == 6
    assert nodes[0].attrib["text"] == "Medications"
    assert nodes[1].attrib["resource-id"].endswith(":id/password")
    assert nodes[1].attrib["text"] == "[PASSWORD]"

    # 2. ZERO raw personal/PHI strings leaked anywhere in redacted XML
    forbidden_raw = [
        "MyUltraSecret99!",
        "Brad Ree",
        "Brad",
        "bradree13@gmail.com",
        "499-6915",
        "04/12/1978",
        "123-45-6789",
        "RX987654321",
        "Joan Novacek",
        "742 Evergreen Ave",
        "knee discomfort",
        "ibuprofen",
    ]
    for secret in forbidden_raw:
        assert secret not in redacted_xml, f"Raw PHI/PII leaked into redacted XML: {secret!r}"

    # 3. Format-preserving shapes retained for downstream parser generation
    assert "user1@example.test" in redacted_xml
    assert "(555) 010-0001" in redacted_xml
    assert "01/15/1980" in redacted_xml
    assert "$12.34 | 14:05 | 12/19/2026" in redacted_xml
    assert "[REDACTED_NOTE_1]" in redacted_xml
