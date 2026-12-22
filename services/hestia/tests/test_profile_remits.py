import asyncio
from unittest.mock import AsyncMock, patch

import focus_areas
import oracle
import scope_audit
import scope_profiles
import scope_timeline
from scope_profile_schema import validate_profile_payload
from sophia_models import ScopeProfileBusinessIntent


def _store(initial):
    holder = {"item": initial}

    async def _get(app, id_):
        return holder["item"]

    async def _put(app, id_, **fields):
        holder["item"] = {"app": app, "id": id_, **fields}
        return holder["item"]

    return AsyncMock(side_effect=_get), AsyncMock(side_effect=_put)


def _legacy_stored():
    return {
        "profiles": {
            "completeautomate": {
                "name": "completeautomate",
                "label": "Complete Automate",
                "scope_text": "old completeautomate scope",
                "in_scope": ["completeautomate.com consultancy marketing site"],
                "out_of_scope": ["admin console"],
                "business_intent": {
                    "product": "Complete Automate consultancy marketing website",
                    "audience": "Prospects",
                    "goals": ["Grow leads"],
                    "outcomes": ["More enquiries"],
                },
                "created_at": "t0",
                "updated_at": "t0",
            },
            "vimalmenon": {
                "name": "vimalmenon",
                "label": "Vimal Menon",
                "scope_text": "old vimalmenon scope",
                "in_scope": ["vimalmenon.com personal portfolio site"],
                "out_of_scope": ["admin console"],
                "business_intent": {
                    "product": "Vimal Menon personal portfolio website",
                    "audience": "Hiring managers",
                    "goals": ["Showcase projects"],
                    "outcomes": ["More opportunities"],
                },
                "created_at": "t0",
                "updated_at": "t0",
            },
            "admin": {
                "name": "admin",
                "label": "Admin",
                "scope_text": "old admin scope",
                "in_scope": ["admin console"],
                "out_of_scope": ["finance"],
                "business_intent": {
                    "product": "Complete Automate admin console",
                    "audience": "Product owner",
                    "goals": ["Maintain admin workflows"],
                    "outcomes": ["Faster decisions"],
                },
                "created_at": "t0",
                "updated_at": "t0",
            },
        },
        "active_profile": "admin",
        "version": 5,
    }


def test_schema_accepts_business_intent_payload_with_what_and_metrics():
    payload = validate_profile_payload(
        {
            "name": "work",
            "scope_text": "Work scope",
            "in_scope": [],
            "out_of_scope": [],
            "business_intent": {
                "what": " Marketing website for AI automation services ",
                "audience": " Prospective clients ",
                "goals": [" Grow qualified leads "],
                "metrics": [" Booked consultations "],
            },
        }
    )
    assert payload["business_intent"] == {
        "what": "Marketing website for AI automation services",
        "audience": "Prospective clients",
        "goals": ["Grow qualified leads"],
        "metrics": ["Booked consultations"],
    }
    model = ScopeProfileBusinessIntent(**payload["business_intent"])
    assert model.model_dump() == payload["business_intent"]
    legacy = ScopeProfileBusinessIntent(product="Legacy product", outcomes=["Outcome"])
    assert legacy.model_dump() == {
        "what": "Legacy product",
        "audience": "",
        "goals": [],
        "metrics": ["Outcome"],
    }


def test_apply_profile_remits_versions_audits_and_populates_timeline():
    get_item, put_item = _store(_legacy_stored())
    audit_docs = []

    async def _put_audit(app, id_, **doc):
        audit_docs.append({"app": app, "id": id_, **doc})
        return doc

    with (
        patch("scope_profiles.get_item", new=get_item),
        patch("scope_profiles.put_item", new=put_item),
        patch("scope_audit.put_item", new=AsyncMock(side_effect=_put_audit)),
    ):
        result = asyncio.run(scope_profiles.apply_profile_remits())
        profiles = {
            profile["name"]: profile
            for profile in asyncio.run(scope_profiles.list_profiles())
        }
        assert asyncio.run(scope_profiles.apply_profile_remits()) == {
            "applied": [],
            "skipped": ["admin", "completeautomate", "vimalmenon"],
            "version": 1,
        }

    assert result["applied"] == ["completeautomate", "vimalmenon", "admin"]
    assert result["skipped"] == []
    assert result["version"] == 1
    for name, remit in scope_profiles.PROFILE_REMITS.items():
        assert profiles[name]["scope_text"] == remit["scope_text"]
        assert profiles[name]["business_intent"] == remit["business_intent"]
        assert set(profiles[name]["business_intent"]) == {
            "what",
            "audience",
            "goals",
            "metrics",
        }
        assert profiles[name]["business_intent"]["what"]
        assert profiles[name]["business_intent"]["metrics"]
    assert len(audit_docs) == 3
    assert [doc["profile"] for doc in audit_docs] == [
        "completeautomate",
        "vimalmenon",
        "admin",
    ]
    assert all(doc["app"] == scope_audit.PROFILE_AUDIT_APP for doc in audit_docs)
    assert all(
        doc["actor"] == "migration" and doc["action"] == "edit" for doc in audit_docs
    )
    assert [(doc["from_version"], doc["to_version"]) for doc in audit_docs] == [
        (5, 6),
        (6, 7),
        (7, 8),
    ]

    admin_event = audit_docs[-1]
    with (
        patch(
            "scope_timeline.list_profile_audit_events",
            new=AsyncMock(return_value=audit_docs),
        ),
        patch("scope_timeline.list_audit_events", new=AsyncMock(return_value=[])),
        patch(
            "scope_timeline.list_approval_audit_events",
            new=AsyncMock(return_value=[]),
        ),
        patch(
            "scope_timeline.scope_profiles.get_active_profile",
            new=AsyncMock(return_value="admin"),
        ),
        patch(
            "scope_timeline.scope_change_request.list_change_requests",
            new=AsyncMock(return_value=[]),
        ),
    ):
        timeline = asyncio.run(scope_timeline.build_profile_timeline("admin"))

    item = timeline["items"][0]
    assert item["id"] == admin_event["id"]
    assert item["action"] == "edit"
    assert item["actor"] == "migration"
    assert item["from_version"] == 7 and item["to_version"] == 8
    assert "v7" in item["summary"] and "v8" in item["summary"]


def test_focus_derivation_uses_updated_what_audience_and_metrics():
    headings, objectives = focus_areas._intent_parts(
        {
            "business_intent": scope_profiles.PROFILE_REMITS["completeautomate"][
                "business_intent"
            ]
        }
    )
    remit = scope_profiles.PROFILE_REMITS["completeautomate"]
    assert headings == [
        remit["business_intent"]["what"],
        remit["business_intent"]["audience"],
    ]
    assert objectives == [
        *remit["business_intent"]["goals"],
        *remit["business_intent"]["metrics"],
    ]
    complete = focus_areas.derive_focus_areas(
        {
            "business_intent": remit["business_intent"],
            "in_scope": [
                "completeautomate.com AI automation consultancy marketing site"
            ],
        }
    )
    assert set(complete["focuses"]) == {"Marketing", "SEO", "Conversion"}
    admin_remit = scope_profiles.PROFILE_REMITS["admin"]
    admin = focus_areas.derive_focus_areas(
        {
            "business_intent": admin_remit["business_intent"],
            "in_scope": ["admin console"],
        }
    )
    assert "Platform" in admin["focuses"] and "Observability" in admin["focuses"]
    vimal_remit = scope_profiles.PROFILE_REMITS["vimalmenon"]
    vimal = focus_areas.derive_focus_areas(
        {
            "business_intent": vimal_remit["business_intent"],
            "in_scope": ["vimalmenon.com personal portfolio site"],
        }
    )
    assert vimal["focuses"]
    # Updated intent-only profile (no in_scope) still derives focus from what/metrics.
    updated_only = focus_areas.derive_focus_areas(
        {
            "business_intent": {
                "what": "Admin console microservices k3s platform",
                "audience": "Internal operators",
                "goals": ["Raise platform maturity"],
                "metrics": ["Service availability and SLO attainment"],
            },
            "in_scope": [],
        }
    )
    assert "Platform" in updated_only["focuses"]


def test_oracle_focus_prompt_reflects_updated_profile_intent():
    remit = scope_profiles.PROFILE_REMITS["completeautomate"]
    profile = {
        "name": "completeautomate",
        "business_intent": remit["business_intent"],
        "in_scope": ["completeautomate.com AI automation consultancy marketing site"],
        "out_of_scope": ["admin console"],
    }
    generate = AsyncMock(return_value="Focus summary")
    with (
        patch("oracle.list_guidelines", new=AsyncMock(return_value=[])),
        patch("oracle.list_decisions", new=AsyncMock(return_value=[])),
        patch(
            "oracle._get_focus_state",
            new=AsyncMock(return_value={"focused": [], "defocused": []}),
        ),
        patch(
            "oracle.get_active_profile", new=AsyncMock(return_value="completeautomate")
        ),
        patch("scope_profiles.get_profile", new=AsyncMock(return_value=profile)),
        patch("oracle.get_active_focus_area", new=AsyncMock(return_value=None)),
        patch("oracle.get_backlog", new=AsyncMock(return_value=[])),
        patch(
            "oracle.rollup_story_features",
            new=AsyncMock(side_effect=RuntimeError("no rollup")),
        ),
        patch("oracle.generate_text", new=generate),
    ):
        result = asyncio.run(oracle.oracle_focus())

    prompt = generate.await_args.args[0]
    assert remit["business_intent"]["what"] in prompt
    assert remit["business_intent"]["audience"] in prompt
    assert remit["business_intent"]["goals"][0] in prompt
    assert remit["business_intent"]["metrics"][0] in prompt
    assert (
        "Derived focus areas for profile completeautomate: Marketing, SEO, Conversion"
        in prompt
    )
    assert result["active_profile"] == "completeautomate"
    assert set(result["derived_focus_areas"]) == {"Marketing", "SEO", "Conversion"}
