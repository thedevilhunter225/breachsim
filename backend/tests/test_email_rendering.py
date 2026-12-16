from types import SimpleNamespace

from app.services.email_rendering import render_campaign_email


def _render(cta_text, body="Hi {{first_name}}"):
    employee = SimpleNamespace(full_name="Quinn Tester", department=SimpleNamespace(name="Finance"))
    organization = SimpleNamespace(name="Northwind")
    return render_campaign_email(
        employee=employee,
        organization=organization,
        branding_snapshot={},
        scenario_snapshot={"subject": "Review", "body_copy": body, "cta_text": cta_text},
        landing_url="https://training.example.com/l/token",
        qr_image_url=None,
    )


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
