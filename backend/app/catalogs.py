"""Static catalogs: currencies, integrations, billing plans, AI costs.

Honesty rules: an integration is only ever labelled ``live`` when the tenant
has supplied credentials AND an explicit verified flag; otherwise it is
``not_connected``, ``pending_approval`` or ``configured_mock``. Billing has no
live payment provider unless one is configured in the environment, and even
then checkout never fabricates a payment session.
"""

# (code, name_en, name_ar, name_fr, symbol, decimals)
_CURRENCY_ROWS = [
    # Arab currencies (incl. AED and DZD)
    ("AED", "UAE Dirham", "درهم إماراتي", "Dirham des Émirats arabes unis", "د.إ", 2),
    ("SAR", "Saudi Riyal", "ريال سعودي", "Riyal saoudien", "ر.س", 2),
    ("QAR", "Qatari Riyal", "ريال قطري", "Riyal qatari", "ر.ق", 2),
    ("KWD", "Kuwaiti Dinar", "دينار كويتي", "Dinar koweïtien", "د.ك", 3),
    ("BHD", "Bahraini Dinar", "دينار بحريني", "Dinar bahreïni", "د.ب", 3),
    ("OMR", "Omani Rial", "ريال عماني", "Rial omanais", "ر.ع", 3),
    ("JOD", "Jordanian Dinar", "دينار أردني", "Dinar jordanien", "د.أ", 3),
    ("EGP", "Egyptian Pound", "جنيه مصري", "Livre égyptienne", "ج.م", 2),
    ("MAD", "Moroccan Dirham", "درهم مغربي", "Dirham marocain", "د.م", 2),
    ("TND", "Tunisian Dinar", "دينار تونسي", "Dinar tunisien", "د.ت", 3),
    ("DZD", "Algerian Dinar", "دينار جزائري", "Dinar algérien", "د.ج", 2),
    ("LYD", "Libyan Dinar", "دينار ليبي", "Dinar libyen", "د.ل", 3),
    ("IQD", "Iraqi Dinar", "دينار عراقي", "Dinar irakien", "د.ع", 3),
    ("LBP", "Lebanese Pound", "ليرة لبنانية", "Livre libanaise", "ل.ل", 2),
    ("SYP", "Syrian Pound", "ليرة سورية", "Livre syrienne", "ل.س", 2),
    ("YER", "Yemeni Rial", "ريال يمني", "Rial yéménite", "ر.ي", 2),
    ("SDG", "Sudanese Pound", "جنيه سوداني", "Livre soudanaise", "ج.س", 2),
    ("MRU", "Mauritanian Ouguiya", "أوقية موريتانية", "Ouguiya mauritanien", "أ.م", 2),
    ("SOS", "Somali Shilling", "شلن صومالي", "Shilling somalien", "ش.ص", 2),
    ("DJF", "Djiboutian Franc", "فرنك جيبوتي", "Franc djiboutien", "ف.ج", 0),
    ("KMF", "Comorian Franc", "فرنك قمري", "Franc comorien", "ف.ق", 0),
    # World majors
    ("USD", "US Dollar", "دولار أمريكي", "Dollar américain", "$", 2),
    ("EUR", "Euro", "يورو", "Euro", "€", 2),
    ("GBP", "British Pound", "جنيه إسترليني", "Livre sterling", "£", 2),
    ("JPY", "Japanese Yen", "ين ياباني", "Yen japonais", "¥", 0),
    ("CHF", "Swiss Franc", "فرنك سويسري", "Franc suisse", "CHF", 2),
    ("CAD", "Canadian Dollar", "دولار كندي", "Dollar canadien", "$", 2),
    ("AUD", "Australian Dollar", "دولار أسترالي", "Dollar australien", "$", 2),
    ("NZD", "New Zealand Dollar", "دولار نيوزيلندي", "Dollar néo-zélandais", "$", 2),
    ("CNY", "Chinese Yuan", "يوان صيني", "Yuan chinois", "¥", 2),
    ("HKD", "Hong Kong Dollar", "دولار هونغ كونغ", "Dollar de Hong Kong", "$", 2),
    ("SGD", "Singapore Dollar", "دولار سنغافوري", "Dollar de Singapour", "$", 2),
    ("INR", "Indian Rupee", "روبية هندية", "Roupie indienne", "₹", 2),
    ("KRW", "South Korean Won", "وون كوري جنوبي", "Won sud-coréen", "₩", 0),
    ("TRY", "Turkish Lira", "ليرة تركية", "Lire turque", "₺", 2),
    ("ZAR", "South African Rand", "راند جنوب أفريقي", "Rand sud-africain", "R", 2),
    ("BRL", "Brazilian Real", "ريال برازيلي", "Réal brésilien", "R$", 2),
    ("MXN", "Mexican Peso", "بيزو مكسيكي", "Peso mexicain", "$", 2),
    ("RUB", "Russian Ruble", "روبل روسي", "Rouble russe", "₽", 2),
    ("PLN", "Polish Zloty", "زلوتي بولندي", "Zloty polonais", "zł", 2),
    ("SEK", "Swedish Krona", "كرونة سويدية", "Couronne suédoise", "kr", 2),
    ("NOK", "Norwegian Krone", "كرونة نرويجية", "Couronne norvégienne", "kr", 2),
    ("DKK", "Danish Krone", "كرونة دنماركية", "Couronne danoise", "kr", 2),
    ("IDR", "Indonesian Rupiah", "روبية إندونيسية", "Roupie indonésienne", "Rp", 2),
    ("MYR", "Malaysian Ringgit", "رينغيت ماليزي", "Ringgit malaisien", "RM", 2),
    ("THB", "Thai Baht", "بات تايلاندي", "Baht thaïlandais", "฿", 2),
    ("PHP", "Philippine Peso", "بيزو فلبيني", "Peso philippin", "₱", 2),
    ("PKR", "Pakistani Rupee", "روبية باكستانية", "Roupie pakistanaise", "Rs", 2),
    ("NGN", "Nigerian Naira", "نايرا نيجيرية", "Naira nigérian", "₦", 2),
    ("KES", "Kenyan Shilling", "شلن كيني", "Shilling kényan", "KSh", 2),
]

CURRENCIES = [
    {"code": c, "name": en, "name_en": en, "name_ar": ar, "name_fr": fr,
     "symbol": sym, "decimals": dec}
    for c, en, ar, fr, sym, dec in _CURRENCY_ROWS
]
CURRENCY_CODES = {c["code"] for c in CURRENCIES}
CURRENCY_BY_CODE = {c["code"]: c for c in CURRENCIES}


def _integration(key, name, category, description, nova=False, note=""):
    return {"key": key, "name": name, "category": category,
            "description": description, "nova_product": nova, "note": note,
            "requires_manager_approval": True}


INTEGRATION_CATALOG = [
    _integration("nova_erp", "NOVA ERP", "nova", "Sync customers, invoices and payments with NOVA ERP.", nova=True),
    _integration("nova_identity", "NOVA Identity", "nova", "Central identity / SSO relying party (client nova-crm).", nova=True),
    _integration("nova_ecommerce", "NOVA E-Commerce", "nova", "Import store customers and orders as leads/deals.", nova=True),
    _integration("nova_einvoicing", "NOVA E-Invoicing", "nova", "Push CRM invoices to NOVA E-Invoicing.", nova=True),
    _integration("nova_construction", "NOVA Construction", "nova", "Link construction projects to CRM accounts.", nova=True),
    _integration("nova_people", "NOVA People", "nova", "Sync sales team members from NOVA People.", nova=True),
    _integration("nova_logistics", "NOVA Logistics", "nova", "Shipment status on deals and accounts.", nova=True),
    _integration("nova_procurement", "NOVA Procurement", "nova", "Supplier accounts shared with procurement.", nova=True),
    _integration("dz_pass", "DZ PASS", "identity", "Algerian digital identity verification.",
                 note="DZ PASS is an independent Algerian platform, not a NOVA product; any link requires a government agreement."),
    _integration("gmail", "Gmail", "email", "Send and track email from Gmail (requires Google OAuth configuration)."),
    _integration("outlook", "Outlook / Microsoft 365", "email", "Send and track email from Outlook (requires Microsoft OAuth configuration)."),
    _integration("google_sheets", "Google Sheets", "data", "Export leads and reports to Google Sheets."),
    _integration("google_calendar", "Google Calendar", "calendar", "Sync follow-ups and meetings to Google Calendar."),
    _integration("outlook_calendar", "Outlook Calendar", "calendar", "Sync follow-ups and meetings to Outlook Calendar."),
    _integration("stripe", "Stripe", "payments", "Card payment links for invoices (requires Stripe keys; no live charging until verified)."),
    _integration("whatsapp", "WhatsApp Business", "messaging", "WhatsApp messaging with leads (requires WhatsApp Business provider configuration)."),
    _integration("meta_lead_ads", "Meta Lead Ads", "ads", "Import Facebook/Instagram lead ads as CRM leads."),
    _integration("twilio", "Twilio", "messaging", "SMS and voice via Twilio."),
    _integration("mailchimp", "Mailchimp", "marketing", "Sync contacts to Mailchimp audiences."),
    _integration("zoom", "Zoom", "meetings", "Create Zoom meeting links for activities."),
    _integration("google_meet", "Google Meet", "meetings", "Create Google Meet links for activities."),
    _integration("zapier", "Zapier", "automation", "Connect CRM events to Zapier zaps."),
    _integration("make", "Make", "automation", "Connect CRM events to Make scenarios."),
    _integration("slack", "Slack", "messaging", "Deal and payment notifications in Slack."),
    _integration("microsoft_teams", "Microsoft Teams", "messaging", "Deal and payment notifications in Teams."),
    _integration("hubspot_import", "HubSpot Import", "data", "One-way import of contacts/deals from HubSpot."),
    _integration("salesforce_import", "Salesforce Import", "data", "One-way import of accounts/opportunities from Salesforce."),
    _integration("quickbooks", "QuickBooks", "accounting", "Sync invoices and payments to QuickBooks."),
    _integration("xero", "Xero", "accounting", "Sync invoices and payments to Xero."),
]
INTEGRATION_KEYS = [i["key"] for i in INTEGRATION_CATALOG]
INTEGRATION_BY_KEY = {i["key"]: i for i in INTEGRATION_CATALOG}

PLANS = [
    {"key": "trial", "name": "Trial", "price_monthly": "0.00", "currency": "USD",
     "trial_days": 14, "no_card_required": True, "card_required": False,
     "seats_included": 3, "leads_included": 500, "ai_credits_monthly": 100,
     "features": ["leads", "deals", "quotations", "invoices", "payments"]},
    {"key": "starter", "name": "Starter", "price_monthly": "19.00", "currency": "USD",
     "seats_included": 5, "leads_included": 5000, "ai_credits_monthly": 500,
     "features": ["leads", "deals", "quotations", "invoices", "payments",
                  "lead_forms", "csv_import", "lead_scoring"]},
    {"key": "growth", "name": "Growth", "price_monthly": "49.00", "currency": "USD",
     "seats_included": 20, "leads_included": 50000, "ai_credits_monthly": 2000,
     "features": ["everything_in_starter", "ai_assistant", "automations",
                  "forecasting", "smart_targets", "integrations"]},
    {"key": "enterprise", "name": "Enterprise", "price_monthly": "149.00", "currency": "USD",
     "seats_included": 100, "leads_included": 500000, "ai_credits_monthly": 10000,
     "features": ["everything_in_growth", "api_keys", "webhooks",
                  "connected_apps", "priority_support"]},
    {"key": "self_hosted", "name": "Self-Hosted", "price_monthly": "0.00", "currency": "USD",
     "seats_included": None, "leads_included": None, "ai_credits_monthly": 100,
     "features": ["customer_infrastructure", "data_on_customer_servers"]},
]

CREDIT_PACKS = [
    {"key": "credits_500", "name": "500 AI credits", "credits": 500,
     "price": "9.00", "currency": "USD"},
    {"key": "credits_2000", "name": "2,000 AI credits", "credits": 2000,
     "price": "29.00", "currency": "USD"},
    {"key": "credits_10000", "name": "10,000 AI credits", "credits": 10000,
     "price": "99.00", "currency": "USD"},
]

# AI credit cost per action (deterministic local assistant).
AI_CREDIT_COSTS = {"ask": 1, "briefing": 2, "proposal": 1, "score_all": 0,
                   "suggestions": 0}
TRIAL_AI_CREDITS = 100

API_KEY_SCOPES = ["leads:read", "leads:write", "contacts:read",
                  "contacts:write", "deals:read", "deals:write",
                  "invoices:read", "reports:read"]
