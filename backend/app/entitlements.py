"""Plans and feature entitlements. The feature matrix below is a PLACEHOLDER for the commercial packaging, which will be decided later: change it here, nothing else moves."""
BASE = {"spend_analytics", "classification", "unified_master", "price_variation", "maverick", "manufacturer"}
TEAM = BASE | {"review_workflow", "opportunities", "ai_focus_strategy", "price_compliance"}
ALL = TEAM | {"supplier_risk", "erp_integration"}
PLANS = {
    "individual": {"label": "Individual", "features": BASE, "limits": {"users": 1, "entities": 1, "lines": 50_000}},
    "team": {"label": "Team", "features": TEAM, "limits": {"users": 10, "entities": 5, "lines": 1_000_000}},
    "enterprise": {"label": "Enterprise", "features": ALL, "limits": {"users": None, "entities": None, "lines": None}},
    "trial": {"label": "Trial", "features": TEAM, "limits": {"users": 3, "entities": 3, "lines": 50_000}},
}
PATH_FEATURES = (("/api/data/analytics/opportunities", "opportunities"), ("/api/data/risk", "supplier_risk"), ("/api/integration/", "erp_integration"),
                 ("/api/admin/erp-sources", "erp_integration"), ("/api/review/", "review_workflow"))


def features(plan):
    return sorted(PLANS.get(plan, PLANS["trial"])["features"])


def allowed(plan, feature):
    return feature in PLANS.get(plan, PLANS["trial"])["features"]


def within(plan, limit, count):
    """True if one more item is still within the plan's limit (None = unlimited)."""
    cap = PLANS.get(plan, PLANS["trial"])["limits"].get(limit)
    return cap is None or count < cap


def feature_for_path(path):
    return next((f for p, f in PATH_FEATURES if path.startswith(p)), None)
