from datetime import date, timedelta
from tests.conftest import register, auth, make_user

def create(client, token, resource, payload):
    r = client.post(f"/api/resources/{resource}", headers=auth(token), json=payload)
    assert r.status_code == 201, r.text
    return r.json()

def flow_to_invoice(client, token, total_items=None):
    """lead -> deal -> quotation(accepted) -> invoice; returns dict of ids."""
    lead = create(client, token, "leads",
                  {"name": "Acme Lead", "company_name": "Acme LLC",
                   "email": "lead@acme.example", "amount": "1000"})
    r = client.post(f"/api/leads/{lead['id']}/convert", headers=auth(token), json={})
    assert r.status_code == 201, r.text
    deal = r.json()
    items = total_items or [{"name": "Service", "quantity": "2", "unit_price": "500"}]
    quotation = create(client, token, "quotations",
                       {"name": "Q for Acme", "customer_id": deal["customer_id"],
                        "deal_id": deal["id"], "items": items,
                        "discount_percent": "10", "tax_percent": "5"})
    r = client.patch(f"/api/resources/quotations/{quotation['id']}",
                     headers=auth(token), json={"status": "accepted"})
    assert r.status_code == 200, r.text
    r = client.post(f"/api/quotations/{quotation['id']}/convert-invoice",
                    headers=auth(token), json={})
    assert r.status_code == 201, r.text
    return {"lead": lead, "deal": deal, "quotation": quotation, "invoice": r.json()}

# ---- auth / config / seeding ----
def test_register_login_me_config_and_seeding(client):
    reg = register(client)
    assert reg["token"] and reg["user"]["role"] == "company_manager"
    assert reg["company"]["hosting_mode"] == "cloud"
    token = reg["token"]
    me = client.get("/api/auth/me", headers=auth(token))
    assert me.status_code == 200 and me.json()["user"]["email"] == reg["user"]["email"]
    cfg = client.get("/api/config")
    assert cfg.status_code == 200
    assert cfg.json()["product"] == "nova-crm"
    assert cfg.json()["identity"]["client_id"] == "nova-crm"
    assert cfg.json()["identity"]["enabled"] is False
    stages = client.get("/api/resources/pipeline_stages", headers=auth(token)).json()
    assert [s["name"] for s in stages["items"]] == \
        ["New", "Contacted", "Qualified", "Proposal", "Won", "Lost"]
    features = client.get("/api/features", headers=auth(token)).json()["features"]
    assert {f["key"] for f in features} == {
        "whatsapp", "email", "ai_assistant", "forecasting", "mobile",
        "e_signature", "integrations", "customer_portal", "automation"}
    assert all(f["enabled"] is False for f in features)
    bad = client.post("/api/auth/login",
                      json={"email": reg["user"]["email"], "password": "wrong-password"})
    assert bad.status_code == 401
    dup = client.post("/api/auth/register", json={
        "company_name": "Dup", "email": reg["user"]["email"],
        "password": "password123", "full_name": "Dup", "hosting_mode": "cloud"})
    assert dup.status_code == 409

def test_self_hosted_register(client):
    reg = register(client, hosting="self_hosted")
    assert reg["company"]["hosting_mode"] == "self_hosted"

# ---- tenant isolation / IDOR ----
def test_tenant_isolation_idor(client):
    a = register(client); b = register(client)
    lead = create(client, a["token"], "leads", {"name": "Secret Lead", "amount": "10"})
    for method, url in [("get", f"/api/resources/leads/{lead['id']}"),
                        ("patch", f"/api/resources/leads/{lead['id']}"),
                        ("delete", f"/api/resources/leads/{lead['id']}")]:
        r = getattr(client, method)(url, headers=auth(b["token"]),
                                    **({"json": {"name": "x"}} if method == "patch" else {}))
        assert r.status_code == 404, (method, r.text)
    r = client.post(f"/api/leads/{lead['id']}/convert", headers=auth(b["token"]), json={})
    assert r.status_code == 404
    listed = client.get("/api/resources/leads", headers=auth(b["token"])).json()
    assert listed["total"] == 0
    # cross-tenant FK reference is also a 404
    r = client.post("/api/resources/deals", headers=auth(b["token"]),
                    json={"name": "x", "customer_id": 999999})
    assert r.status_code == 404

def test_generic_crud_search_status_pagination(client):
    reg = register(client); token = reg["token"]
    for i in range(3):
        create(client, token, "customers", {"name": f"Cust {i}", "status": "active"})
    create(client, token, "customers", {"name": "Other", "status": "inactive"})
    rows = client.get("/api/resources/customers?q=cust&status=active&limit=2&offset=0",
                      headers=auth(token)).json()
    assert rows["total"] == 3 and len(rows["items"]) == 2
    cid = rows["items"][0]["id"]
    r = client.patch(f"/api/resources/customers/{cid}", headers=auth(token),
                     json={"phone": "123"})
    assert r.status_code == 200 and r.json()["phone"] == "123"
    r = client.delete(f"/api/resources/customers/{cid}", headers=auth(token))
    assert r.status_code == 200 and r.json()["deleted"] is True
    assert client.get("/api/resources/unknown_thing", headers=auth(token)).status_code == 404

# ---- lead -> deal -> quotation -> invoice ----
def test_lead_deal_quotation_invoice_flow(client):
    reg = register(client); token = reg["token"]
    ids = flow_to_invoice(client, token)
    # items 2*500=1000, -10% discount = 900, +5% tax = 945
    assert ids["quotation"]["subtotal"] == "1000.00"
    assert ids["quotation"]["discount_amount"] == "100.00"
    assert ids["quotation"]["tax_amount"] == "45.00"
    assert ids["quotation"]["total_amount"] == "945.00"
    invoice = ids["invoice"]
    assert invoice["total_amount"] == "945.00"
    assert invoice["paid_amount"] == "0.00"
    assert invoice["outstanding_amount"] == "945.00"
    assert invoice["items"] and invoice["customer_id"] == ids["deal"]["customer_id"]
    lead = client.get(f"/api/resources/leads/{ids['lead']['id']}",
                      headers=auth(token)).json()
    assert lead["status"] == "converted"
    # no re-entry
    r = client.post(f"/api/leads/{ids['lead']['id']}/convert",
                    headers=auth(token), json={})
    assert r.status_code == 409
    r = client.post(f"/api/quotations/{ids['quotation']['id']}/convert-invoice",
                    headers=auth(token), json={})
    assert r.status_code == 409

def test_quotation_convert_requires_accepted_and_pdf(client):
    reg = register(client); token = reg["token"]
    q = create(client, token, "quotations",
               {"name": "Draft Q", "items": [{"name": "Item", "quantity": "1",
                                              "unit_price": "100"}]})
    r = client.post(f"/api/quotations/{q['id']}/convert-invoice",
                    headers=auth(token), json={})
    assert r.status_code == 409
    pdf = client.get(f"/api/quotations/{q['id']}/pdf", headers=auth(token))
    assert pdf.status_code == 200
    assert pdf.headers["content-type"].startswith("application/pdf")
    assert pdf.content.startswith(b"%PDF-") and b"%%EOF" in pdf.content

def test_quotation_item_recompute(client):
    reg = register(client); token = reg["token"]
    q = create(client, token, "quotations", {"name": "Q", "tax_percent": "10"})
    create(client, token, "quotation_items",
           {"quotation_id": q["id"], "name": "A", "quantity": "3", "unit_price": "10"})
    got = client.get(f"/api/resources/quotations/{q['id']}", headers=auth(token)).json()
    assert got["subtotal"] == "30.00" and got["total_amount"] == "33.00"
    assert len(got["items"]) == 1

def test_pipeline_grouping_and_custom_stage(client):
    reg = register(client); token = reg["token"]
    create(client, token, "pipeline_stages", {"name": "Negotiation", "sort_order": 4})
    create(client, token, "deals", {"name": "D1", "amount": "100", "stage": "New"})
    create(client, token, "deals", {"name": "D2", "amount": "250", "stage": "Negotiation"})
    create(client, token, "deals", {"name": "D3", "amount": "50", "stage": "Won"})
    pipe = client.get("/api/deals/pipeline", headers=auth(token)).json()
    by_name = {s["name"]: s for s in pipe["stages"]}
    assert by_name["New"]["count"] == 1 and by_name["New"]["total_amount"] == "100.00"
    assert by_name["Negotiation"]["total_amount"] == "250.00"
    assert by_name["Won"]["deals"][0]["status"] == "won"
    assert pipe["totals"]["open_value"] == "350.00"

# ---- payments ----
def test_partial_payments_confirm_updates_outstanding(client):
    reg = register(client); token = reg["token"]
    agent_token, _ = make_user(client, token, f"agent-pay-{reg['company']['id']}@example.com",
                               "sales_agent")
    acct_token, _ = make_user(client, token, f"acct-pay-{reg['company']['id']}@example.com",
                              "accountant")
    invoice = flow_to_invoice(client, token)["invoice"]  # 945
    r = client.post("/api/payments", headers=auth(agent_token),
                    json={"invoice_id": invoice["id"], "amount": "445", "method": "cash"})
    assert r.status_code == 201, r.text
    payment = r.json()
    assert payment["status"] == "pending_confirmation"
    # pending does not move outstanding
    inv = client.get(f"/api/resources/invoices/{invoice['id']}", headers=auth(token)).json()
    assert inv["outstanding_amount"] == "945.00"
    r = client.post(f"/api/payments/{payment['id']}/confirm",
                    headers=auth(acct_token), json={})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "confirmed"
    assert r.json()["invoice"]["paid_amount"] == "445.00"
    assert r.json()["invoice"]["outstanding_amount"] == "500.00"
    assert r.json()["invoice"]["status"] == "partially_paid"
    # second partial settles it
    p2 = client.post("/api/payments", headers=auth(agent_token),
                     json={"invoice_id": invoice["id"], "amount": "500"}).json()
    r = client.post(f"/api/payments/{p2['id']}/confirm", headers=auth(acct_token), json={})
    assert r.json()["invoice"]["status"] == "paid"
    assert r.json()["invoice"]["outstanding_amount"] == "0.00"

def test_self_confirm_denied_then_policy_allows(client):
    reg = register(client); token = reg["token"]
    acct_token, _ = make_user(client, token, f"acct-self-{reg['company']['id']}@example.com",
                              "accountant")
    invoice = flow_to_invoice(client, token)["invoice"]
    # accountant records, accountant cannot self-confirm
    p = client.post("/api/payments", headers=auth(acct_token),
                    json={"invoice_id": invoice["id"], "amount": "100"}).json()
    r = client.post(f"/api/payments/{p['id']}/confirm", headers=auth(acct_token), json={})
    assert r.status_code == 403
    # sales agent cannot confirm at all
    agent_token, _ = make_user(client, token, f"agent-self-{reg['company']['id']}@example.com",
                               "sales_agent")
    r = client.post(f"/api/payments/{p['id']}/confirm", headers=auth(agent_token), json={})
    assert r.status_code == 403
    # manager enables allow_self_confirm -> self-confirm works
    r = client.patch("/api/settings", headers=auth(token),
                     json={"allow_self_confirm": True})
    assert r.status_code == 200 and r.json()["allow_self_confirm"] is True
    r = client.post(f"/api/payments/{p['id']}/confirm", headers=auth(acct_token), json={})
    assert r.status_code == 200 and r.json()["status"] == "confirmed"

def test_payment_reject_reverse_and_overpay(client):
    reg = register(client); token = reg["token"]
    acct_token, _ = make_user(client, token, f"acct-rev-{reg['company']['id']}@example.com",
                              "accountant")
    invoice = flow_to_invoice(client, token)["invoice"]  # 945
    r = client.post("/api/payments", headers=auth(token),
                    json={"invoice_id": invoice["id"], "amount": "1000"})
    assert r.status_code == 422  # overpay
    p = client.post("/api/payments", headers=auth(token),
                    json={"invoice_id": invoice["id"], "amount": "200"}).json()
    r = client.post(f"/api/payments/{p['id']}/reject", headers=auth(acct_token),
                    json={"reason": "no receipt"})
    assert r.status_code == 200 and r.json()["status"] == "rejected"
    p2 = client.post("/api/payments", headers=auth(token),
                     json={"invoice_id": invoice["id"], "amount": "200"}).json()
    client.post(f"/api/payments/{p2['id']}/confirm", headers=auth(acct_token), json={})
    inv = client.get(f"/api/resources/invoices/{invoice['id']}", headers=auth(token)).json()
    assert inv["outstanding_amount"] == "745.00"
    r = client.post(f"/api/payments/{p2['id']}/reverse", headers=auth(acct_token), json={})
    assert r.status_code == 422  # reason required
    r = client.post(f"/api/payments/{p2['id']}/reverse", headers=auth(acct_token),
                    json={"reason": "bounced cheque"})
    assert r.status_code == 200 and r.json()["status"] == "reversed"
    assert r.json()["invoice"]["outstanding_amount"] == "945.00"
    # generic PATCH cannot change payment status
    p3 = client.post("/api/payments", headers=auth(token),
                     json={"invoice_id": invoice["id"], "amount": "10"}).json()
    r = client.patch(f"/api/resources/payments/{p3['id']}", headers=auth(token),
                     json={"status": "confirmed"})
    assert r.status_code == 422

# ---- overdue / follow-up ----
def test_overdue_and_follow_up(client):
    reg = register(client); token = reg["token"]
    past = (date.today() - timedelta(days=10)).isoformat()
    inv = create(client, token, "invoices",
                 {"name": "Old invoice", "total_amount": "300", "due_date": past})
    create(client, token, "invoices",
           {"name": "Future", "total_amount": "100",
            "due_date": (date.today() + timedelta(days=5)).isoformat()})
    rows = client.get("/api/invoices/overdue", headers=auth(token)).json()
    assert rows["count"] == 1
    assert rows["items"][0]["id"] == inv["id"]
    assert rows["items"][0]["days_overdue"] == 10
    assert rows["items"][0]["owner"]["id"] == reg["user"]["id"]
    assert rows["overdue_amount"] == "300.00"
    r = client.post(f"/api/invoices/{inv['id']}/follow-up", headers=auth(token),
                    json={"note": "Called customer"})
    assert r.status_code == 201, r.text
    assert r.json()["invoice_id"] == inv["id"]
    assert r.json()["description"] == "Called customer"

# ---- reports / dashboard ----
def test_reports_and_no_cross_tenant(client):
    a = register(client); b = register(client)
    acct_token, _ = make_user(client, a["token"], f"acct-rep-{a['company']['id']}@example.com",
                              "accountant")
    invoice = flow_to_invoice(client, a["token"])["invoice"]  # 945, owner=manager
    p = client.post("/api/payments", headers=auth(a["token"]),
                    json={"invoice_id": invoice["id"], "amount": "445"}).json()
    client.post(f"/api/payments/{p['id']}/confirm", headers=auth(acct_token), json={})
    summary = client.get("/api/reports/summary", headers=auth(a["token"])).json()
    assert summary["total_sales"] == "945.00"
    assert summary["collected_confirmed"] == "445.00"
    assert summary["outstanding"] == "500.00"
    assert summary["conversion_rate"] == 100.0
    assert summary["agent_performance"]
    other = client.get("/api/reports/summary", headers=auth(b["token"])).json()
    assert other["total_sales"] == "0.00" and other["collected_confirmed"] == "0.00"
    csv_r = client.get("/api/reports/export.csv", headers=auth(a["token"]))
    assert csv_r.status_code == 200 and "total_sales,945.00" in csv_r.text
    dash = client.get("/api/dashboard", headers=auth(a["token"])).json()
    assert dash["kpis"]["total_sales"] == "945.00"
    assert dash["recent_invoices"] and dash["recent_leads"]
    assert "pending_confirmations" in dash["kpis"]

def test_reports_date_and_agent_filter(client):
    reg = register(client); token = reg["token"]
    flow_to_invoice(client, token)
    today = date.today().isoformat()
    summary = client.get(f"/api/reports/summary?from={today}&to={today}",
                         headers=auth(token)).json()
    assert summary["total_sales"] == "945.00"
    past = (date.today() - timedelta(days=30)).isoformat()
    summary = client.get(f"/api/reports/summary?from={past}&to={past}",
                         headers=auth(token)).json()
    assert summary["total_sales"] == "0.00"
    summary = client.get(f"/api/reports/summary?agent_id={reg['user']['id']}",
                         headers=auth(token)).json()
    assert summary["total_sales"] == "945.00"

# ---- roles / scoping ----
def test_sales_agent_scoping(client):
    reg = register(client); token = reg["token"]
    agent1, _ = make_user(client, token, f"a1-{reg['company']['id']}@example.com", "sales_agent")
    agent2, _ = make_user(client, token, f"a2-{reg['company']['id']}@example.com", "sales_agent")
    mgr_token, _ = make_user(client, token, f"sm-{reg['company']['id']}@example.com",
                             "sales_manager")
    lead = create(client, agent1, "leads", {"name": "Agent1 lead"})
    deal = create(client, agent1, "deals", {"name": "Agent1 deal", "amount": "10"})
    assert client.get("/api/resources/leads", headers=auth(agent2)).json()["total"] == 0
    assert client.get(f"/api/resources/leads/{lead['id']}",
                      headers=auth(agent2)).status_code == 404
    assert client.get(f"/api/resources/deals/{deal['id']}",
                      headers=auth(agent2)).status_code == 404
    # sales manager and company manager see all
    assert client.get("/api/resources/leads", headers=auth(mgr_token)).json()["total"] == 1
    assert client.get("/api/resources/leads", headers=auth(token)).json()["total"] == 1
    pipe = client.get("/api/deals/pipeline", headers=auth(agent2)).json()
    assert pipe["totals"]["deals"] == 0

def test_auditor_read_only_and_team_roles(client):
    reg = register(client); token = reg["token"]
    auditor, auditor_id = make_user(client, token,
                                   f"aud-{reg['company']['id']}@example.com", "auditor")
    r = client.post("/api/resources/leads", headers=auth(auditor), json={"name": "x"})
    assert r.status_code == 403
    assert client.get("/api/resources/leads", headers=auth(auditor)).status_code == 200
    team = client.get("/api/team", headers=auth(token)).json()
    assert team["total"] == 2
    r = client.patch(f"/api/team/{auditor_id}", headers=auth(token),
                     json={"role": "accountant", "active": True})
    assert r.status_code == 200 and r.json()["role"] == "accountant"
    r = client.patch(f"/api/team/{auditor_id}", headers=auth(token),
                     json={"role": "platform_admin"})
    assert r.status_code == 422
    # invite without password -> token accept flow
    r = client.post("/api/team/invite", headers=auth(token),
                    json={"email": f"inv-{reg['company']['id']}@example.com",
                          "full_name": "Invited", "role": "sales_agent"})
    assert r.status_code == 201 and r.json()["invite_token"]
    r2 = client.post("/api/team/invite/accept",
                     json={"token": r.json()["invite_token"], "password": "password123"})
    assert r2.status_code == 200 and r2.json()["user"]["role"] == "sales_agent"

def test_platform_admin_metadata_only(client):
    from app.db import SessionLocal
    from app.models import User
    from app.security import hash_password
    reg = register(client)
    create(client, reg["token"], "leads", {"name": "Tenant secret"})
    db = SessionLocal()
    email = f"platform-{reg['company']['id']}@example.com"
    if not db.query(User).filter(User.email == email).first():
        db.add(User(company_id=None, email=email, name="Platform",
                    password_hash=hash_password("password123"),
                    role="platform_admin", status="active"))
        db.commit()
    db.close()
    login = client.post("/api/auth/login",
                        json={"email": email, "password": "password123"}).json()
    rows = client.get("/api/platform/companies", headers=auth(login["token"]))
    assert rows.status_code == 200
    assert any(c["id"] == reg["company"]["id"] for c in rows.json()["companies"])
    assert "Tenant secret" not in rows.text
    # no tenant business data for platform admin; tenant user cannot list platform
    assert client.get("/api/resources/leads",
                      headers=auth(login["token"])).status_code == 403
    assert client.get("/api/platform/companies",
                      headers=auth(reg["token"])).status_code == 403

# ---- features / settings / audit / notifications ----
def test_feature_flag_approval_audit(client):
    reg = register(client); token = reg["token"]
    agent_token, _ = make_user(client, token, f"feat-{reg['company']['id']}@example.com",
                               "sales_agent")
    r = client.post("/api/features/whatsapp/approve", headers=auth(agent_token), json={})
    assert r.status_code == 403
    r = client.post("/api/features/whatsapp/approve", headers=auth(token), json={})
    assert r.status_code == 200 and r.json()["enabled"] is True
    assert r.json()["approved_by"] == reg["user"]["id"]
    audit_rows = client.get("/api/audit?action=approve_feature",
                            headers=auth(token)).json()["items"]
    assert audit_rows and audit_rows[0]["detail"] == "whatsapp"
    assert audit_rows[0]["entry_hash"] and audit_rows[0]["actor_id"] == reg["user"]["id"]
    r = client.post("/api/features/whatsapp/disable", headers=auth(token), json={})
    assert r.json()["enabled"] is False
    assert client.post("/api/features/nope/approve", headers=auth(token),
                       json={}).status_code == 404
    # agent cannot read audit
    assert client.get("/api/audit", headers=auth(agent_token)).status_code == 403

def test_settings_and_notifications(client):
    reg = register(client); token = reg["token"]
    acct_token, _ = make_user(client, token, f"acct-notif-{reg['company']['id']}@example.com",
                              "accountant")
    r = client.patch("/api/settings", headers=auth(token), json={
        "company_name": "Renamed Co", "currency": "AED", "language": "en",
        "timezone": "Asia/Dubai", "logo_url": "https://example.com/logo.png",
        "branding": {"primary_color": "#123456"}})
    assert r.status_code == 200
    assert r.json()["company_name"] == "Renamed Co"
    assert r.json()["branding"]["primary_color"] == "#123456"
    assert client.patch("/api/settings", headers=auth(acct_token),
                        json={"currency": "EUR"}).status_code == 403
    invoice = flow_to_invoice(client, token)["invoice"]
    client.post("/api/payments", headers=auth(token),
                json={"invoice_id": invoice["id"], "amount": "10"})
    notifs = client.get("/api/notifications", headers=auth(acct_token)).json()
    assert any(n["type"] == "payment_pending" for n in notifs["items"])
    assert notifs["unread_count"] >= 1
