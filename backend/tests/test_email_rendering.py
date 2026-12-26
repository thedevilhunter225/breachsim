from html.parser import HTMLParser
from types import SimpleNamespace

from app.services.email_rendering import render_campaign_email


def _render(
    cta_text, body="Hi {{first_name}}", *,
    landing_url="https://training.example.com/l/token", qr_image_url=None,
):
    employee = SimpleNamespace(full_name="Quinn Tester", department=SimpleNamespace(name="Finance"))
    organization = SimpleNamespace(name="Northwind")
    return render_campaign_email(
        employee=employee,
        organization=organization,
        branding_snapshot={},
        scenario_snapshot={"subject": "Review", "body_copy": body, "cta_text": cta_text},
        landing_url=landing_url,
        qr_image_url=qr_image_url,
    )


class _EmailHTML(HTMLParser):
    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.anchors = []
        self.images = []
        self.text = []
        self.tags = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        if tag == "a":
            self.anchors.append(dict(attrs))
        elif tag == "img":
            self.images.append(dict(attrs))

    def handle_data(self, data):
        self.text.append(data)


def test_internal_cta_marker_is_never_shown_to_recipients():
    rendered = _render("clickhere")
    assert "clickhere" not in rendered.html_body.lower()
    assert "clickhere" not in rendered.text_body.lower()
    assert "Review securely" in rendered.html_body


def test_custom_cta_text_is_kept():
    assert "Open the reconciliation" in _render("Open the reconciliation").html_body


def test_copy_with_its_own_greeting_is_not_prefixed_twice():
    rendered = _render("Review invoice", body="Hi {{first_name}},\n\nInvoice INV-2291 is waiting.")
    assert rendered.text_body.startswith("Hi Quinn,")
    assert rendered.text_body.count("Quinn") == 1
    assert rendered.html_body.count("Dear Quinn,") == 0


def test_copy_without_a_greeting_still_gets_one():
    rendered = _render("Review invoice", body="Invoice INV-2291 is waiting for approval.")
    assert rendered.text_body.startswith("Dear Quinn,")


def test_default_email_has_no_simulation_wording_or_footer():
    rendered = _render("Review invoice")
    assert "simulation" not in rendered.html_body.casefold()
    assert "simulation" not in rendered.text_body.casefold()
    assert "security-awareness" not in rendered.html_body.casefold()


def test_configured_legal_footer_is_only_rendered_when_present():
    employee = SimpleNamespace(full_name="Quinn Tester", department=SimpleNamespace(name="Finance"))
    organization = SimpleNamespace(name="Northwind")
    rendered = render_campaign_email(
        employee=employee, organization=organization,
        branding_snapshot={"legal_footer": "Finance Systems"},
        scenario_snapshot={"subject": "Review", "body_copy": "Hi {{first_name}}", "cta_text": "Open"},
        landing_url="https://training.example.com/l/token", qr_image_url=None,
    )
    assert "Finance Systems" in rendered.html_body
    assert rendered.text_body.endswith("Finance Systems")


def test_email_html_has_only_the_cta_anchor_without_visible_fallback_url():
    landing_url = "https://training.example.test/l/existing-token?source=mail&view=update"
    rendered = _render("Review update", body="Hi {{first_name}},\n\nYour update is ready.", landing_url=landing_url)
    parsed = _EmailHTML(rendered.html_body)
    visible_text = "".join(parsed.text)

    assert [anchor["href"] for anchor in parsed.anchors] == [landing_url]
    assert "Review update" in visible_text
    assert landing_url not in visible_text and "https://" not in visible_text
    assert "If images or buttons are blocked" not in visible_text
    assert "Fallback link:" not in visible_text


def test_email_cta_is_escaped_without_changing_its_href_or_plain_text_link():
    landing_url = "https://training.example.test/l/existing-token?source=mail&view=update"
    cta_text = 'Review <update> & confirm "now"'
    rendered = _render(cta_text, landing_url=landing_url)
    parsed = _EmailHTML(rendered.html_body)

    assert [anchor["href"] for anchor in parsed.anchors] == [landing_url]
    assert cta_text in "".join(parsed.text)
    assert "update" not in parsed.tags
    assert "Review &lt;update&gt; &amp; confirm &quot;now&quot;" in rendered.html_body
    assert f"{cta_text}: {landing_url}" in rendered.text_body
    assert f"Fallback link: {landing_url}" in rendered.text_body


def test_qr_html_keeps_its_image_and_existing_fallback_link():
    landing_url = "https://training.example.test/q/existing-token?source=mail&view=qr"
    qr_image_url = "https://training.example.test/qr-assets/existing-asset.png"
    rendered = _render("Review update", landing_url=landing_url, qr_image_url=qr_image_url)
    parsed = _EmailHTML(rendered.html_body)
    visible_text = "".join(parsed.text)

    assert [image["src"] for image in parsed.images] == [qr_image_url]
    assert [anchor["href"] for anchor in parsed.anchors] == [landing_url]
    assert landing_url in visible_text
    assert "If images or buttons are blocked, use this link:" in visible_text
    assert "Scan the QR code below with your phone camera to continue." in visible_text
    assert "Scan the QR code displayed in the HTML version of this message." in rendered.text_body
    assert f"Fallback link: {landing_url}" in rendered.text_body
