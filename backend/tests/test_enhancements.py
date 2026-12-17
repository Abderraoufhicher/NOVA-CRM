"""Enhancement tests: currencies, B2B/B2C, contacts/accounts, custom
fields, CSV import, lead forms, scoring, AI assistant/credits/approval,
briefing, forecast, targets, automations, developer, integrations,
billing. Tenant isolation asserted throughout."""
import itertools

from tests.conftest import auth, make_user

_counter = itertools.count(1000)


def register2(client, business_mode="b2b", currency="AED"):
    n = next(_counter)
    r = client.post("/api/auth/register", json={
        "company_name": f"Enh Co {n}", "email": f"enh{n}@example.com",
        "password": "password123", "full_name": "Owner",
        "business_mode": business_mode, "currency": currency,
        "language": "en"})
    assert r.status_code == 201, r.text
    return r.json()


def test_currencies_catalog_and_validation(client):
    reg = register2(client, currency="DZD")
    h = auth(reg["token"])
    assert reg["company"]["currency"] == "DZD"
    assert reg["company"]["default_currency"] == "DZD"
    rows = client.get("/api/currencies", headers=h).json()["items"]
    codes = {r["code"] for r in rows}
    for code in ("AED", "DZD", "SAR", "QAR", "KWD", "EGP", "MAD", "USD",
                 "EUR", "GBP", "JPY"):
        assert code in codes
    aed = client.get("/api/currencies/AED", headers=h).json()
    assert aed["name_ar"] and aed["name_fr"] and aed["symbol"]
    assert aed["decimals"] == 2
    assert client.get("/api/currencies/XXX", headers=h).status_code == 404
    # invalid currency on a deal + on register + on settings
    assert client.post("/api/resources/deals", headers=h, json={
        "name": "Bad", "amount": "10", "currency": "ZZZ"}).status_code == 422
    n = next(_counter)
    assert client.post("/api/auth/register", json={
        "company_name": "Bad Cur", "email": f"bad{n}@example.com",
        "password": "password123", "currency": "ZZZ"}).status_code == 422
    assert client.patch("/api/settings", headers=h,
                        json={"currency": "ZZZ"}).status_code == 422
    # default currency applied to money resources
    deal = client.post("/api/resources/deals", headers=h, json={
        "name": "Default cur deal", "amount": "100"}).json()
    assert deal["currency"] == "DZD"


def test_reports_grouped_by_currency_no_mixing(client):
    reg = register2(client, currency="AED")
    h = auth(reg["token"])
    for cur, total in (("AED", "1000"), ("USD", "500")):
        inv = client.post("/api/resources/invoices", headers=h, json={
            "name": f"Inv {cur}", "total_amount": total, "currency": cur,
            "status": "issued"}).json()
        assert inv["currency"] == cur
        pay = client.post("/api/payments", headers=h, json={
            "invoice_id": inv["id"],
            "amount": "400" if cur == "AED" else "500"}).json()
        assert pay["currency"] == cur  # inherits invoice currency
        # self-confirm off by default: enable then confirm
    client.patch("/api/settings", headers=h, json={"allow_self_confirm": True})
    pays = client.get("/api/resources/payments", headers=h).json()["items"]
    for p in pays:
        r = client.post(f"/api/payments/{p['id']}/confirm", headers=h, json={})
        assert r.status_code == 200, r.text
    summary = client.get("/api/reports/summary", headers=h).json()
    by = summary["by_currency"]
    assert by["AED"]["total_sales"] == "1000.00"
    assert by["AED"]["collected_confirmed"] == "400.00"
    assert by["AED"]["outstanding"] == "600.00"
    assert by["USD"]["total_sales"] == "500.00"
    assert by["USD"]["collected_confirmed"] == "500.00"
    assert by["USD"]["outstanding"] == "0.00"
    dash = client.get("/api/dashboard", headers=h).json()
    assert dash["by_currency"]["AED"]["collected_confirmed"] == "400.00"


def test_b2b_b2c_modes(client):
    b2c = register2(client, business_mode="b2c")
    h = auth(b2c["token"])
    assert b2c["company"]["business_mode"] == "b2c"
    me = client.get("/api/auth/me", headers=h).json()
    assert me["company"]["business_mode"] == "b2c"
    settings = client.get("/api/settings", headers=h).json()
    assert settings["business_mode"] == "b2c"
    lead = client.post("/api/resources/leads", headers=h, json={
        "name": "Individual Buyer", "email": "buyer@example.com"}).json()
    assert lead["contact_type"] == "individual"
    assert lead["business_mode"] == "b2c"
    # manager can switch; agent cannot
    agent_token, _ = make_user(client, b2c["token"],
                               f"agent{next(_counter)}@example.com",
                               "sales_agent")
    assert client.patch("/api/settings", headers=auth(agent_token),
                        json={"business_mode": "b2b"}).status_code == 403
    r = client.patch("/api/settings", headers=h, json={"business_mode": "b2b"})
    assert r.status_code == 200 and r.json()["business_mode"] == "b2b"
    assert client.patch("/api/settings", headers=h,
                        json={"business_mode": "b2x"}).status_code == 422
    lead2 = client.post("/api/resources/leads", headers=h, json={
        "name": "Company Lead", "company_name": "Acme"}).json()
    assert lead2["contact_type"] == "company"


def test_contacts_accounts_crud_isolation(client):
    a = register2(client)
    b = register2(client)
    ha, hb = auth(a["token"]), auth(b["token"])
    contact = client.post("/api/contacts", headers=ha, json={
        "name": "Sara", "email": "sara@example.com", "phone": "+9715",
        "company_name": "Acme"}).json()
    assert contact["code"].startswith("CON-")
    account = client.post("/api/accounts", headers=ha, json={
        "name": "Acme LLC", "email": "hi@acme.example"}).json()
    assert account["code"].startswith("ACC-")
    assert client.get(f"/api/contacts/{contact['id']}",
                      headers=hb).status_code == 404
    assert client.get(f"/api/accounts/{account['id']}",
                      headers=hb).status_code == 404
    assert client.patch(f"/api/contacts/{contact['id']}", headers=hb,
                        json={"name": "Hacked"}).status_code == 404
    assert client.get("/api/contacts", headers=hb).json()["total"] == 0
    upd = client.patch(f"/api/contacts/{contact['id']}", headers=ha,
                       json={"phone": "+9716"}).json()
    assert upd["phone"] == "+9716"
    assert client.delete(f"/api/accounts/{account['id']}",
                         headers=ha).json()["deleted"] is True
    # generic resources also work for contacts/accounts
    assert client.get("/api/resources/contacts", headers=ha).json()["total"] == 1


def test_custom_fields(client):
    reg = register2(client)
    h = auth(reg["token"])
    other = register2(client)
    field = client.post("/api/custom-fields", headers=h, json={
        "label": "Budget Range", "field_type": "select",
        "options": ["low", "high"], "required": False})
    assert field.status_code == 201, field.text
    assert field.json()["key"] == "budget_range"
    assert client.post("/api/custom-fields", headers=h, json={
        "label": "Budget Range", "field_type": "text"}).status_code == 409
    lead = client.post("/api/resources/leads", headers=h, json={
        "name": "CF Lead", "custom_fields": {"budget_range": "high"}}).json()
    assert lead["custom_fields"]["budget_range"] == "high"
    # invalid value + unknown field rejected
    assert client.post("/api/resources/leads", headers=h, json={
        "name": "Bad", "custom_fields": {"budget_range": "mid"}}).status_code == 422
    assert client.post(f"/api/leads/{lead['id']}/custom-fields", headers=h,
                       json={"values": {"nope": 1}}).status_code == 422
    r = client.post(f"/api/leads/{lead['id']}/custom-fields", headers=h,
                    json={"values": {"budget_range": "low"}})
    assert r.status_code == 200
    assert r.json()["values"]["budget_range"] == "low"
    got = client.get(f"/api/leads/{lead['id']}/custom-fields", headers=h).json()
    assert got["values"]["budget_range"] == "low"
    assert len(got["definitions"]) == 1
    # isolation
    assert client.get("/api/custom-fields",
                      headers=auth(other["token"])).json()["total"] == 0


def test_csv_import_preview_commit(client):
    reg = register2(client)
    h = auth(reg["token"])
    csv_text = ("Full Name,Email,Mobile,Company,Value\n"
                "Ali,ali@example.com,+971,Acme,5000\n"
                "Bad Row,not-an-email,,,\n"
                ",also-bad,,,\n")
    preview = client.post("/api/imports/preview", headers=h, json={
        "resource": "leads", "csv_text": csv_text})
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["mapping"]["Full Name"] == "name"
    assert body["mapping"]["Mobile"] == "phone"
    assert body["valid_rows"] == 1
    assert body["invalid_rows"] == 2
    assert body["errors"][0]["row"] == 3
    commit = client.post("/api/imports/commit", headers=h, json={
        "resource": "leads", "csv_text": csv_text})
    assert commit.status_code == 201, commit.text
    assert commit.json()["created"] == 1
    assert commit.json()["error_count"] == 2
    leads = client.get("/api/resources/leads", headers=h).json()["items"]
    assert len(leads) == 1 and leads[0]["name"] == "Ali"
    assert leads[0]["amount"] == "5000.00"
    # contacts import with explicit mapping
    commit2 = client.post("/api/imports/commit", headers=h, json={
        "resource": "contacts",
        "csv_text": "Person,Mail\nMona,mona@example.com\n",
        "mapping": {"Person": "name", "Mail": "email"}})
    assert commit2.json()["created"] == 1
    assert client.get("/api/contacts", headers=h).json()["total"] == 1
    jobs = client.get("/api/imports", headers=h).json()
    assert jobs["total"] == 2


def test_lead_forms_public_submit(client):
    reg = register2(client)
    h = auth(reg["token"])
    form = client.post("/api/lead-forms", headers=h, json={
        "name": "Website Contact"})
    assert form.status_code == 201, form.text
    form = form.json()
    assert form["slug"] and form["public_token"]
    assert form["embed_snippet"] and form["public_url"].endswith(form["slug"])
    public = client.get(f"/api/public/forms/{form['slug']}")
    assert public.status_code == 200
    assert "company_id" not in public.json()
    assert "public_token" not in public.json()
    # wrong token, missing required
    assert client.post(f"/api/public/forms/{form['slug']}/submit", json={
        "token": "wrong", "name": "X", "email": "x@example.com"}
    ).status_code == 403
    assert client.post(f"/api/public/forms/{form['slug']}/submit", json={
        "token": form["public_token"], "name": "X"}).status_code == 422
    ok = client.post(f"/api/public/forms/{form['slug']}/submit", json={
        "token": form["public_token"], "name": "Web Visitor",
        "email": "visitor@example.com", "company_name": "Visitor Co",
        "message": "Interested"})
    assert ok.status_code == 201, ok.text
    assert ok.json()["ok"] is True
    assert "lead_id" not in ok.json()  # no tenant/internal leak
    leads = client.get("/api/resources/leads", headers=h).json()["items"]
    assert len(leads) == 1 and leads[0]["source"] == "lead_form"
    # honeypot creates nothing
    client.post(f"/api/public/forms/{form['slug']}/submit", json={
        "token": form["public_token"], "name": "Bot",
        "email": "bot@example.com", "website": "http://spam"})
    assert client.get("/api/resources/leads", headers=h).json()["total"] == 1
    # disabled form 404s publicly; isolation on management
    other = register2(client)
    assert client.get(f"/api/lead-forms/{form['id']}",
                      headers=auth(other["token"])).status_code == 404
    client.patch(f"/api/lead-forms/{form['id']}", headers=h,
                 json={"status": "disabled"})
    assert client.get(f"/api/public/forms/{form['slug']}").status_code == 404


def test_lead_scoring_and_auto_score_toggle(client):
    reg = register2(client)
    h = auth(reg["token"])
    hot = client.post("/api/resources/leads", headers=h, json={
        "name": "Hot Lead", "email": "hot@example.com", "phone": "+971",
        "company_name": "BigCo", "amount": "80000", "source": "referral",
        "status": "qualified",
        "description": "Very interested in enterprise plan details"}).json()
    assert hot["score"] >= 70 and hot["score_band"] == "hot"  # auto-scored
    cold = client.post("/api/resources/leads", headers=h,
                       json={"name": "Cold"}).json()
    assert cold["score_band"] == "cold"
    scored = client.post(f"/api/leads/{cold['id']}/score", headers=h).json()
    assert scored["band"] == "cold" and "signals" in scored
    got = client.get(f"/api/leads/{hot['id']}/score", headers=h).json()
    assert got["band"] == "hot"
    assert any(s["signal"] == "has_email" for s in got["signals"])
    all_scored = client.post("/api/leads/score-all", headers=h).json()
    assert all_scored["scored"] == 2
    assert all_scored["bands"]["hot"] == 1
    # toggle off: new lead is not auto-scored
    client.patch("/api/settings", headers=h, json={"auto_score": False})
    plain = client.post("/api/resources/leads", headers=h, json={
        "name": "Plain", "email": "p@example.com"}).json()
    assert plain.get("score") is None


def test_ai_assistant_credits_and_approval(client):
    reg = register2(client)
    h = auth(reg["token"])
    client.post("/api/resources/deals", headers=h, json={
        "name": "Big Deal", "amount": "20000", "currency": "AED",
        "stage": "Proposal"})
    credits = client.get("/api/ai/credits", headers=h).json()
    assert credits["balance"] == 100
    assert credits["costs"]["ask"] == 1
    assert any(e["kind"] == "grant" for e in credits["ledger"])
    suggestions = client.get("/api/ai/suggestions", headers=h).json()
    assert suggestions["suggestions"]
    ask = client.post("/api/ai/ask", headers=h,
                      json={"prompt": "Summarize my pipeline"})
    assert ask.status_code == 200, ask.text
    assert ask.json()["intent"] == "pipeline_summary"
    assert ask.json()["credits_charged"] == 1
    assert ask.json()["credits_balance"] == 99
    ask2 = client.post("/api/ai/ask", headers=h,
                       json={"prompt": "Which deals are at risk?"}).json()
    assert ask2["intent"] == "at_risk"
    # proposal does NOT apply until approved
    proposal = client.post("/api/ai/proposals", headers=h, json={
        "action_type": "create_lead",
        "params": {"name": "AI Lead", "email": "ai@example.com"}})
    assert proposal.status_code == 201, proposal.text
    proposal = proposal.json()
    assert proposal["status"] == "pending_approval"
    assert proposal["requires_approval"] is True
    assert client.get("/api/resources/leads", headers=h).json()["total"] == 0
    approved = client.post(f"/api/ai/proposals/{proposal['id']}/approve",
                           headers=h, json={})
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "applied"
    assert client.get("/api/resources/leads", headers=h).json()["total"] == 1
    # double approve 409; reject path
    assert client.post(f"/api/ai/proposals/{proposal['id']}/approve",
                       headers=h, json={}).status_code == 409
    p2 = client.post("/api/ai/proposals", headers=h, json={
        "action_type": "create_note",
        "params": {"note": "call them"}}).json()
    rejected = client.post(f"/api/ai/proposals/{p2['id']}/reject",
                           headers=h, json={"reason": "no"}).json()
    assert rejected["status"] == "rejected"
    # actions toggle off blocks proposals
    client.patch("/api/settings", headers=h,
                 json={"ai_actions_enabled": False})
    assert client.post("/api/ai/proposals", headers=h, json={
        "action_type": "create_lead", "params": {"name": "X"}}
    ).status_code == 403
    # external LLM honest config
    cfg = client.get("/api/ai/config", headers=h).json()
    assert cfg["mode"] == "local_deterministic"
    assert cfg["external_llm"]["live"] is False


def test_ai_proposal_move_stage_and_record_payment(client):
    reg = register2(client)
    h = auth(reg["token"])
    deal = client.post("/api/resources/deals", headers=h, json={
        "name": "Movable", "amount": "1000", "stage": "New"}).json()
    p = client.post("/api/ai/proposals", headers=h, json={
        "action_type": "move_stage",
        "params": {"deal_id": deal["id"], "stage": "Proposal"}}).json()
    client.post(f"/api/ai/proposals/{p['id']}/approve", headers=h, json={})
    moved = client.get(f"/api/resources/deals/{deal['id']}", headers=h).json()
    assert moved["stage"] == "Proposal"
    inv = client.post("/api/resources/invoices", headers=h, json={
        "name": "Inv", "total_amount": "300", "status": "issued"}).json()
    p2 = client.post("/api/ai/proposals", headers=h, json={
        "action_type": "record_payment",
        "params": {"invoice_id": inv["id"], "amount": "300"}}).json()
    out = client.post(f"/api/ai/proposals/{p2['id']}/approve",
                      headers=h, json={}).json()
    # payment stays pending_confirmation (confirmation rules preserved)
    assert out["result"]["payment"]["status"] == "pending_confirmation"


def test_ai_briefing(client):
    reg = register2(client)
    h = auth(reg["token"])
    lead = client.post("/api/resources/leads", headers=h, json={
        "name": "Brief Me", "email": "b@example.com",
        "company_name": "BriefCo", "amount": "15000"}).json()
    r = client.post("/api/ai/briefing", headers=h,
                    json={"lead_id": lead["id"]})
    assert r.status_code == 200, r.text
    assert "Brief Me" in r.json()["briefing"]
    assert r.json()["credits_charged"] == 2
    deal = client.post("/api/resources/deals", headers=h, json={
        "name": "Brief Deal", "amount": "9000", "stage": "Qualified"}).json()
    r2 = client.post("/api/ai/briefing", headers=h,
                     json={"deal_id": deal["id"]}).json()
    assert r2["facts"]["probability"] == 50
    assert r2["facts"]["weighted_value"] == "4500.00"
    # cross-tenant briefing 404
    other = register2(client)
    assert client.post("/api/ai/briefing", headers=auth(other["token"]),
                       json={"lead_id": lead["id"]}).status_code == 404


def test_forecast_weighted_by_currency(client):
    reg = register2(client, currency="AED")
    h = auth(reg["token"])
    client.post("/api/resources/deals", headers=h, json={
        "name": "AED deal", "amount": "10000", "currency": "AED",
        "stage": "Proposal", "probability": 75})
    client.post("/api/resources/deals", headers=h, json={
        "name": "USD deal", "amount": "4000", "currency": "USD",
        "stage": "Qualified", "probability": 50})
    client.post("/api/resources/deals", headers=h, json={
        "name": "Won deal", "amount": "99999", "currency": "AED",
        "stage": "Won"})
    fc = client.get("/api/forecast?months=3", headers=h).json()
    assert fc["by_currency"]["AED"]["pipeline_value"] == "10000.00"
    assert fc["by_currency"]["AED"]["weighted_value"] == "7500.00"
    assert fc["by_currency"]["USD"]["weighted_value"] == "2000.00"
    assert len(fc["periods"]) >= 3
    assert "at_risk" in fc and "stale_deals" in fc


def test_smart_targets(client):
    reg = register2(client, currency="AED")
    h = auth(reg["token"])
    suggested = client.get("/api/targets/suggested", headers=h).json()
    assert suggested["suggestions"]
    assert suggested["suggestions"][0]["currency"] == "AED"
    target = client.post("/api/targets", headers=h, json={
        "target_amount": "10000", "currency": "AED"})
    assert target.status_code == 201, target.text
    target = target.json()
    assert target["target_amount"] == "10000.00"
    inv = client.post("/api/resources/invoices", headers=h, json={
        "name": "Inv", "total_amount": "2500", "currency": "AED",
        "status": "issued"}).json()
    client.patch("/api/settings", headers=h, json={"allow_self_confirm": True})
    pay = client.post("/api/payments", headers=h, json={
        "invoice_id": inv["id"], "amount": "2500"}).json()
    client.post(f"/api/payments/{pay['id']}/confirm", headers=h, json={})
    progress = client.get("/api/targets/progress", headers=h).json()
    item = progress["items"][0]
    assert item["actual_amount"] == "2500.00"
    assert item["progress_percent"] == 25.0
    assert item["remaining_amount"] == "7500.00"
    upd = client.patch(f"/api/targets/{target['id']}", headers=h,
                       json={"target_amount": "5000"}).json()
    assert upd["target_amount"] == "5000.00"
    other = register2(client)
    assert client.get("/api/targets",
                      headers=auth(other["token"])).json()["total"] == 0
    assert client.delete(f"/api/targets/{target['id']}",
                         headers=h).json()["deleted"] is True


def test_automations_on_events_and_manual_evaluate(client):
    reg = register2(client)
    h = auth(reg["token"])
    rule = client.post("/api/automations", headers=h, json={
        "name": "Tag referral leads", "trigger": "lead_created",
        "conditions": [{"field": "source", "operator": "eq",
                        "value": "referral"}],
        "actions": [{"type": "add_tag", "tag": "vip"},
                    {"type": "create_task", "title": "Call VIP lead"},
                    {"type": "notify", "title": "VIP lead arrived"}]})
    assert rule.status_code == 201, rule.text
    lead = client.post("/api/resources/leads", headers=h, json={
        "name": "Ref Lead", "source": "referral"}).json()
    assert "vip" in (lead.get("tags") or [])
    tasks = client.get("/api/resources/activities", headers=h).json()["items"]
    assert any(t["title"] == "Call VIP lead" for t in tasks)
    executions = client.get("/api/automations/executions", headers=h).json()
    assert executions["total"] == 1
    assert executions["items"][0]["status"] == "completed"
    # non-matching lead does not fire
    client.post("/api/resources/leads", headers=h,
                json={"name": "Plain", "source": "ads"})
    assert client.get("/api/automations/executions",
                      headers=h).json()["total"] == 1
    # stage_changed + webhook queued (honest, not sent)
    hook = client.post("/api/developer/webhooks", headers=h, json={
        "name": "Hook", "url": "https://example.com/hook",
        "events": ["deal.stage_changed"]}).json()
    assert hook["signing_secret"].startswith("whsec_")
    client.post("/api/automations", headers=h, json={
        "name": "Hook on stage", "trigger": "stage_changed",
        "actions": [{"type": "webhook", "webhook_id": hook["id"]}]})
    deal = client.post("/api/resources/deals", headers=h, json={
        "name": "Auto Deal", "amount": "100", "stage": "New"}).json()
    client.patch(f"/api/resources/deals/{deal['id']}", headers=h,
                 json={"stage": "Qualified"})
    deliveries = client.get("/api/developer/webhooks/deliveries",
                            headers=h).json()
    assert deliveries["total"] >= 1
    assert deliveries["items"][0]["status"] == "queued"
    # disable stops firing; manual stale evaluation runs
    client.post(f"/api/automations/{rule.json()['id']}/disable",
                headers=h, json={})
    client.post("/api/resources/leads", headers=h,
                json={"name": "Ref2", "source": "referral"})
    assert client.get("/api/automations/executions",
                      headers=h).json()["total"] == 2  # only stage rule added
    client.post("/api/automations", headers=h, json={
        "name": "Stale nudge", "trigger": "stale_check",
        "actions": [{"type": "notify", "title": "Stale deal"}]})
    evaluated = client.post("/api/automations/evaluate", headers=h,
                            json={"trigger": "stale_check", "stale_days": 0})
    assert evaluated.status_code == 200
    assert evaluated.json()["execution_count"] >= 1


def test_developer_api_keys_webhooks_connected_apps(client):
    reg = register2(client)
    h = auth(reg["token"])
    client.post("/api/resources/leads", headers=h, json={"name": "Key Lead"})
    key = client.post("/api/developer/api-keys", headers=h, json={
        "name": "CI key", "scopes": ["leads:read"]})
    assert key.status_code == 201, key.text
    key = key.json()
    assert key["api_key"].startswith("nova_crm_")
    listed = client.get("/api/developer/api-keys", headers=h).json()
    assert "api_key" not in listed["items"][0]  # never shown again
    who = client.get("/api/developer/whoami",
                     headers={"X-API-Key": key["api_key"]})
    assert who.status_code == 200
    assert who.json()["scopes"] == ["leads:read"]
    leads = client.get("/api/developer/leads",
                       headers={"X-API-Key": key["api_key"]}).json()
    assert leads["total"] == 1
    assert client.get("/api/developer/whoami",
                      headers={"X-API-Key": "nova_crm_wrong"}).status_code == 401
    # sensitive resources blocked from generic CRUD
    assert client.get("/api/resources/api_keys", headers=h).status_code == 404
    # revoke
    client.post(f"/api/developer/api-keys/{key['id']}/revoke", headers=h,
                json={})
    assert client.get("/api/developer/whoami",
                      headers={"X-API-Key": key["api_key"]}).status_code == 403
    # webhooks: secret shown once, masked in list, test queues delivery
    hook = client.post("/api/developer/webhooks", headers=h, json={
        "url": "https://example.com/hook", "events": ["lead.created"]}).json()
    listed_hooks = client.get("/api/developer/webhooks", headers=h).json()
    assert "signing_secret" not in listed_hooks["items"][0]
    assert listed_hooks["items"][0]["secret_masked"].startswith("••••")
    delivery = client.post(f"/api/developer/webhooks/{hook['id']}/test",
                           headers=h, json={})
    assert delivery.status_code == 201
    assert delivery.json()["status"] == "queued"
    # connected apps: pending -> approve (token once) -> whoami -> revoke
    app = client.post("/api/developer/connected-apps", headers=h, json={
        "name": "AI Copilot", "scopes": ["leads:read"]}).json()
    assert app["status"] == "pending_approval"
    assert app["client_secret"]
    approved = client.post(
        f"/api/developer/connected-apps/{app['id']}/approve",
        headers=h, json={}).json()
    assert approved["status"] == "approved"
    token = approved["access_token"]
    who2 = client.get("/api/developer/app/whoami",
                      headers={"X-App-Token": token})
    assert who2.status_code == 200
    assert who2.json()["scopes"] == ["leads:read"]
    client.post(f"/api/developer/connected-apps/{app['id']}/revoke",
                headers=h, json={})
    assert client.get("/api/developer/app/whoami",
                      headers={"X-App-Token": token}).status_code == 401
    # non-manager cannot manage developer resources
    agent_token, _ = make_user(client, reg["token"],
                               f"dev{next(_counter)}@example.com",
                               "sales_agent")
    assert client.get("/api/developer/api-keys",
                      headers=auth(agent_token)).status_code == 403


def test_integrations_catalog_approval_honest_status(client):
    reg = register2(client)
    h = auth(reg["token"])
    catalog = client.get("/api/integrations", headers=h).json()
    keys = {i["key"] for i in catalog["items"]}
    for key in ("nova_erp", "nova_identity", "nova_ecommerce",
                "nova_einvoicing", "nova_construction", "nova_people",
                "nova_logistics", "nova_procurement", "dz_pass", "gmail",
                "outlook", "google_sheets", "stripe", "whatsapp",
                "meta_lead_ads", "twilio", "mailchimp", "zoom", "zapier",
                "make", "slack", "microsoft_teams"):
        assert key in keys, key
    dz = next(i for i in catalog["items"] if i["key"] == "dz_pass")
    assert dz["nova_product"] is False
    assert "not a NOVA product" in dz["note"]
    assert all(i["status"] == "not_connected" for i in catalog["items"])
    # request with secret: masked, never returned raw
    req = client.post("/api/integrations/stripe/request-enable", headers=h,
                      json={"config": {"account_id": "acct_1"},
                            "secrets": {"api_key": "sk_live_secret1234"}})
    assert req.status_code == 200, req.text
    assert req.json()["status"] == "pending_approval"
    assert "sk_live_secret1234" not in req.text
    assert req.json()["secrets_masked"]["api_key"].endswith("1234")
    # approve without verified flag -> configured_mock, NOT live
    approved = client.post("/api/integrations/stripe/approve", headers=h,
                           json={}).json()
    assert approved["status"] == "configured_mock"
    # verified + credentials -> live
    client.post("/api/integrations/gmail/request-enable", headers=h, json={
        "secrets": {"oauth_token": "tok123456"}, "verified": True})
    approved2 = client.post("/api/integrations/gmail/approve", headers=h,
                            json={}).json()
    assert approved2["status"] == "live"
    # verified but NO credentials -> still mock
    client.post("/api/integrations/slack/request-enable", headers=h,
                json={"verified": True})
    assert client.post("/api/integrations/slack/approve", headers=h,
                       json={}).json()["status"] == "configured_mock"
    # non-manager cannot approve
    client.post("/api/integrations/zoom/request-enable", headers=h, json={})
    agent_token, _ = make_user(client, reg["token"],
                               f"int{next(_counter)}@example.com",
                               "sales_agent")
    assert client.post("/api/integrations/zoom/approve",
                       headers=auth(agent_token), json={}).status_code == 403
    rejected = client.post("/api/integrations/zoom/reject", headers=h,
                           json={"reason": "later"}).json()
    assert rejected["status"] == "rejected"
    disabled = client.post("/api/integrations/stripe/disable", headers=h,
                           json={}).json()
    assert disabled["status"] == "disabled"
    # isolation: other tenant sees not_connected
    other = register2(client)
    other_catalog = client.get("/api/integrations",
                               headers=auth(other["token"])).json()
    stripe = next(i for i in other_catalog["items"] if i["key"] == "stripe")
    assert stripe["status"] == "not_connected"


def test_billing_plans_usage_checkout_not_configured(client):
    reg = register2(client)
    h = auth(reg["token"])
    plans = client.get("/api/billing/plans", headers=h).json()
    assert {p["key"] for p in plans["plans"]} >= {"trial", "starter",
                                                  "growth", "enterprise"}
    packs = client.get("/api/billing/credit-packs", headers=h).json()
    assert packs["credit_packs"]
    sub = client.get("/api/billing/subscription", headers=h).json()
    assert sub["plan"] == "trial" and sub["status"] == "trial"
    assert sub["trial_ends_at"]
    assert sub["payment_provider_configured"] is False
    client.post("/api/resources/leads", headers=h, json={"name": "Usage Lead"})
    usage = client.get("/api/billing/usage", headers=h).json()
    assert usage["usage"]["leads"] == 1
    assert usage["usage"]["seats"] >= 1
    assert usage["usage"]["ai_credits_balance"] == 100
    checkout = client.post("/api/billing/checkout", headers=h,
                           json={"plan": "growth"})
    assert checkout.status_code == 200
    assert checkout.json()["status"] == "not_configured"
    assert checkout.json()["checkout_url"] is None
    checkout2 = client.post("/api/billing/checkout", headers=h,
                            json={"credit_pack": "credits_500"}).json()
    assert checkout2["status"] == "not_configured"
    # balance unchanged: no fake credits granted
    assert client.get("/api/ai/credits", headers=h).json()["balance"] == 100


def test_forgot_reset_password_flow(client, monkeypatch):
    from app.main import (get_password_reset_token_for_test,
                          clear_password_reset_test_tokens)
    monkeypatch.delenv("SMTP_HOST", raising=False)
    monkeypatch.delenv("SMTP_FROM", raising=False)
    clear_password_reset_test_tokens()
    reg = register2(client)
    email = reg["user"]["email"]
    # enumeration-safe + honest not_configured, token NOT in response
    r = client.post("/api/auth/forgot-password", json={"email": email})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["delivery_status"] == "not_configured"
    assert body["email_delivery"]["configured"] is False
    assert "token" not in body
    ghost = client.post("/api/auth/forgot-password",
                        json={"email": "ghost@example.com"}).json()
    assert ghost["delivery_status"] == body["delivery_status"]
    assert ghost["message"] == body["message"]
    assert get_password_reset_token_for_test("ghost@example.com") is None
    # token available only via dev/test hook
    token = get_password_reset_token_for_test(email)
    assert token and token not in r.text
    # wrong token + short password rejected
    assert client.post("/api/auth/reset-password", json={
        "token": "wrong-token", "new_password": "newpassword123"}
    ).status_code == 400
    assert client.post("/api/auth/reset-password", json={
        "token": token, "new_password": "short"}).status_code == 422
    # expired token rejected
    from datetime import datetime, timedelta, timezone
    from app.db import SessionLocal
    from app.models import User
    db = SessionLocal()
    user = db.query(User).filter(User.email == email).first()
    assert user.password_reset_token_hash != token  # only hash stored
    user.password_reset_expires_at = datetime.now(timezone.utc) \
        - timedelta(minutes=1)
    db.commit(); db.close()
    assert client.post("/api/auth/reset-password", json={
        "token": token, "new_password": "newpassword123"}).status_code == 400
    # fresh token works, single-use, old password dead, new password works
    client.post("/api/auth/forgot-password", json={"email": email})
    token2 = get_password_reset_token_for_test(email)
    ok = client.post("/api/auth/reset-password", json={
        "token": token2, "new_password": "newpassword123"})
    assert ok.status_code == 200, ok.text
    assert client.post("/api/auth/reset-password", json={
        "token": token2, "new_password": "anotherpassword1"}
    ).status_code == 400
    assert client.post("/api/auth/login", json={
        "email": email, "password": "password123"}).status_code == 401
    login = client.post("/api/auth/login", json={
        "email": email, "password": "newpassword123"})
    assert login.status_code == 200


def test_forgot_password_configured_mailer(client, monkeypatch):
    import app.main as main_module
    sent = []
    monkeypatch.setattr(main_module, "PASSWORD_RESET_MAILER",
                        lambda email, token, user: sent.append((email, token)))
    reg = register2(client)
    email = reg["user"]["email"]
    r = client.post("/api/auth/forgot-password", json={"email": email})
    assert r.json()["delivery_status"] == "sent_if_account_exists"
    assert r.json()["email_delivery"]["configured"] is True
    assert len(sent) == 1 and sent[0][0] == email and sent[0][1]
    assert sent[0][1] not in r.text  # token only via mailer


def test_google_oauth_config_honest(client, monkeypatch):
    for var in ("GOOGLE_OAUTH_CLIENT_ID", "GOOGLE_OAUTH_CLIENT_SECRET",
                "GOOGLE_OAUTH_REDIRECT_URIS"):
        monkeypatch.delenv(var, raising=False)
    cfg = client.get("/api/auth/google/config")
    assert cfg.status_code == 200
    assert cfg.json()["status"] == "not_configured"
    assert cfg.json()["configured"] is False
    assert cfg.json()["authorize_url"] is None
    assert client.get("/api/auth/google/status").json()["status"] \
        == "not_configured"
    assert client.post("/api/auth/google/callback",
                       json={"code": "x"}).status_code == 503
    # env set -> configured, authorize URL, secret never returned, not live
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_ID", "client-123")
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_SECRET", "super-secret-value")
    monkeypatch.setenv("GOOGLE_OAUTH_REDIRECT_URIS",
                       "https://crm.example.com/auth/google/callback")
    cfg2 = client.get("/api/auth/google/config")
    assert cfg2.json()["status"] == "configured"
    assert cfg2.json()["live"] is False
    assert cfg2.json()["callback_implemented"] is False
    assert "accounts.google.com" in cfg2.json()["authorize_url"]
    assert "client-123" in cfg2.json()["authorize_url"]
    assert "super-secret-value" not in cfg2.text
    assert client.post("/api/auth/google/callback",
                       json={"code": "x"}).status_code == 501
    # also surfaced in /api/config without secret
    public = client.get("/api/config").json()
    assert public["google_oauth"]["status"] == "configured"
    assert "super-secret-value" not in str(public)


def test_trial_no_card_flags(client):
    reg = register2(client)
    assert reg["no_card_required"] is True
    assert reg["card_required"] is False
    assert reg["trial"]["is_trial"] is True
    assert reg["trial"]["no_card_required"] is True
    assert reg["trial"]["trial_days"] == 14
    assert reg["trial"]["trial_ends_at"]
    assert reg["company"]["no_card_required"] is True
    assert reg["company"]["trial"]["no_card_required"] is True
    h = auth(reg["token"])
    sub = client.get("/api/billing/subscription", headers=h).json()
    assert sub["no_card_required"] is True
    assert sub["card_required"] is False
    assert sub["trial"]["is_trial"] is True
    plans = client.get("/api/billing/plans", headers=h).json()["plans"]
    trial_plan = next(p for p in plans if p["key"] == "trial")
    assert trial_plan["no_card_required"] is True
    assert trial_plan["card_required"] is False
    cfg = client.get("/api/config").json()
    assert cfg["trial"]["no_card_required"] is True
