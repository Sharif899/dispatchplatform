"""Matching tests: scoring, threshold, auto assign, override,
candidates, run and report endpoints, RBAC and seeding.

The matching router is mounted on a local app in this file,
because the main app mounts it at integration. All endpoint tests
go through that mounted app with real auth tokens.
"""

import json

import pytest
from fastapi.testclient import TestClient

import dispatchplatform.matching as matching_module
from dispatchplatform.app import create_app
from dispatchplatform.auth import create_access_token, hash_password
from dispatchplatform.db import get_session
from dispatchplatform.gps.simulator import LANES, generate_fleet
from dispatchplatform.matching import router as matching_router
from dispatchplatform.matching.engine import (
    AUTO_THRESHOLD,
    auto_match,
    get_auto_threshold,
    rank_candidates,
    run_matching,
    score_pair,
)
from dispatchplatform.matching.seed import seed_loads
from dispatchplatform.matching.service import (
    get_match_report,
    match_single_load,
    override_assign,
)
from dispatchplatform.models import (
    Assignment,
    AuditLog,
    Carrier,
    Driver,
    Load,
    MatchAttempt,
    Truck,
    User,
)

PASSWORD = "supersecretpw"
HASHED = hash_password(PASSWORD)


@pytest.fixture()
def mclient(db_session):
    """Provide a TestClient with the matching router mounted."""
    app = create_app()
    app.include_router(matching_router)

    def override_get_session():
        try:
            yield db_session
        finally:
            pass

    app.dependency_overrides[get_session] = override_get_session
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def make_user(db_session, username="admin", email="admin@example.com", role="admin"):
    """Create a user row directly in the test database."""
    user = User(
        username=username,
        email=email,
        hashed_password=HASHED,
        role=role,
        is_active=True,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def token_for(user):
    """Build a token for a user without going through login."""
    return create_access_token({"sub": user.username, "role": user.role})


def auth_headers(user):
    """Build an Authorization header for a user."""
    return {"Authorization": f"Bearer {token_for(user)}"}


def make_carrier(
    db_session,
    mc_number="MC-100001",
    lanes=None,
    equipment=None,
    rate_per_mile=2.50,
    compliance_status="compliant",
    capacity_trucks=10,
):
    """Create a carrier row directly in the test database."""
    carrier = Carrier(
        name=f"Carrier {mc_number}",
        mc_number=mc_number,
        lanes=json.dumps(lanes if lanes is not None else ["CHI-JOL"]),
        equipment=json.dumps(
            equipment if equipment is not None else ["dry_van"]
        ),
        capacity_trucks=capacity_trucks,
        rate_per_mile=rate_per_mile,
        compliance_status=compliance_status,
        active=True,
    )
    db_session.add(carrier)
    db_session.commit()
    db_session.refresh(carrier)
    return carrier


def make_truck(db_session, carrier, unit="UNIT-00001", status="available"):
    """Create a truck row directly in the test database."""
    truck = Truck(
        unit_number=unit,
        carrier_id=carrier.id,
        status=status,
        lat=41.8781,
        lng=-87.6298,
        speed_mph=0.0,
        heading=0.0,
    )
    db_session.add(truck)
    db_session.commit()
    db_session.refresh(truck)
    return truck


def make_driver(
    db_session, carrier, truck=None, name="James Carter", hos=11.0,
    status="available",
):
    """Create a driver row directly in the test database."""
    driver = Driver(
        name=name,
        phone="+13125550001",
        carrier_id=carrier.id,
        truck_id=truck.id if truck is not None else None,
        status=status,
        hos_hours_remaining=hos,
    )
    db_session.add(driver)
    db_session.commit()
    db_session.refresh(driver)
    return driver


def make_load(
    db_session,
    reference="LD-000001",
    lane="CHI-JOL",
    rate_usd=100.0,
    equipment_required="dry_van",
    hazmat=False,
    weight_lbs=20000,
):
    """Create a posted load row directly in the test database."""
    load = Load(
        reference=reference,
        origin="Chicago, IL",
        destination="Joliet, IL",
        lane=lane,
        weight_lbs=weight_lbs,
        rate_usd=rate_usd,
        equipment_required=equipment_required,
        hazmat=hazmat,
        status="posted",
    )
    db_session.add(load)
    db_session.commit()
    db_session.refresh(load)
    return load


def make_fleet(db_session, **carrier_kwargs):
    """Create one carrier with one free truck and driver."""
    carrier = make_carrier(db_session, **carrier_kwargs)
    truck = make_truck(db_session, carrier)
    driver = make_driver(db_session, carrier, truck)
    return carrier, truck, driver


def test_public_exports():
    assert matching_module.router is matching_router
    assert matching_module.score_pair is score_pair
    assert matching_module.rank_candidates is rank_candidates
    assert matching_module.auto_match is auto_match
    assert matching_module.run_matching is run_matching
    assert matching_module.seed_loads is seed_loads
    assert matching_module.match_single_load is match_single_load
    assert matching_module.override_assign is override_assign
    assert matching_module.get_match_report is get_match_report
    assert AUTO_THRESHOLD == 70.0


def test_score_pair_perfect_load_scores_100(db_session):
    carrier, truck, driver = make_fleet(db_session)
    load = make_load(db_session)
    result = score_pair(load, carrier, truck, driver)
    assert result["total"] == 100.0
    assert result["breakdown"] == {
        "lane": 1.0,
        "rate": 1.0,
        "capacity": 1.0,
        "equipment": 1.0,
        "compliance": 1.0,
        "hours": 1.0,
    }


def test_score_pair_lane_mismatch_gates_to_zero(db_session):
    carrier, truck, driver = make_fleet(db_session)
    load = make_load(db_session, lane="CHI-RFD", rate_usd=212.5)
    result = score_pair(load, carrier, truck, driver)
    assert result["breakdown"]["lane"] == 0.0
    assert result["total"] == 0.0


def test_score_pair_rate_below_minimum_scales_down(db_session):
    carrier, truck, driver = make_fleet(db_session)
    load = make_load(db_session, rate_usd=90.0)
    result = score_pair(load, carrier, truck, driver)
    assert result["breakdown"]["rate"] == 0.5
    assert result["total"] == 90.0


def test_score_pair_rate_more_than_20_percent_below_gates_to_zero(db_session):
    carrier, truck, driver = make_fleet(db_session)
    load = make_load(db_session, rate_usd=50.0)
    result = score_pair(load, carrier, truck, driver)
    assert result["breakdown"]["rate"] == 0.0
    assert result["total"] == 0.0


def test_score_pair_rate_above_minimum_scores_full(db_session):
    carrier, truck, driver = make_fleet(db_session)
    load = make_load(db_session, rate_usd=200.0)
    result = score_pair(load, carrier, truck, driver)
    assert result["breakdown"]["rate"] == 1.0


def test_score_pair_capacity_full_scores_zero(db_session):
    carrier = make_carrier(db_session)
    truck = make_truck(db_session, carrier, status="on_load")
    driver = make_driver(db_session, carrier, truck, status="on_load")
    load = make_load(db_session)
    result = score_pair(load, carrier, truck, driver)
    assert result["breakdown"]["capacity"] == 0.0
    assert result["total"] == 85.0


def test_score_pair_capacity_full_by_count_with_db(db_session):
    carrier = make_carrier(db_session)
    truck = make_truck(db_session, carrier, status="on_load")
    driver = make_driver(db_session, carrier, truck, status="on_load")
    load = make_load(db_session)
    result = score_pair(load, carrier, truck, driver, db=db_session)
    assert result["breakdown"]["capacity"] == 0.0


def test_score_pair_equipment_mismatch_loses_15(db_session):
    carrier, truck, driver = make_fleet(db_session)
    load = make_load(db_session, equipment_required="reefer")
    result = score_pair(load, carrier, truck, driver)
    assert result["breakdown"]["equipment"] == 0.0
    assert result["total"] == 85.0


def test_score_pair_review_compliance_scores_half(db_session):
    carrier, truck, driver = make_fleet(
        db_session, compliance_status="review"
    )
    load = make_load(db_session)
    result = score_pair(load, carrier, truck, driver)
    assert result["breakdown"]["compliance"] == 0.5
    assert result["total"] == 95.0


def test_score_pair_suspended_carrier_scores_zero(db_session):
    carrier, truck, driver = make_fleet(
        db_session, compliance_status="suspended"
    )
    load = make_load(db_session)
    result = score_pair(load, carrier, truck, driver)
    assert result["total"] == 0.0


def test_score_pair_hazmat_without_hazmat_equipment_scores_zero(db_session):
    carrier, truck, driver = make_fleet(db_session)
    load = make_load(db_session, equipment_required="hazmat", hazmat=True)
    result = score_pair(load, carrier, truck, driver)
    assert result["total"] == 0.0


def test_score_pair_hazmat_with_hazmat_equipment_scores(db_session):
    carrier, truck, driver = make_fleet(
        db_session, equipment=["dry_van", "hazmat"]
    )
    load = make_load(db_session, equipment_required="hazmat", hazmat=True)
    result = score_pair(load, carrier, truck, driver)
    assert result["total"] == 100.0


@pytest.mark.parametrize(
    "hos,expected",
    [(11.0, 1.0), (8.0, 1.0), (5.0, 0.5), (2.0, 0.0), (1.0, 0.0)],
)
def test_score_pair_hours_of_service_scales(db_session, hos, expected):
    carrier = make_carrier(db_session)
    truck = make_truck(db_session, carrier)
    driver = make_driver(db_session, carrier, truck, hos=hos)
    load = make_load(db_session)
    result = score_pair(load, carrier, truck, driver)
    assert result["breakdown"]["hours"] == expected


def test_score_pair_missing_driver_hours_scores_zero(db_session):
    carrier, truck, driver = make_fleet(db_session)
    load = make_load(db_session)
    result = score_pair(load, carrier, truck, None)
    assert result["breakdown"]["hours"] == 0.0
    assert result["total"] == 90.0


def test_threshold_default_and_env_override(monkeypatch):
    assert get_auto_threshold() == 70.0
    monkeypatch.setenv("DISPATCH_MATCHING_AUTO_THRESHOLD", "80.0")
    assert get_auto_threshold() == 80.0
    monkeypatch.setenv("DISPATCH_MATCHING_AUTO_THRESHOLD", "not a number")
    assert get_auto_threshold() == 70.0
    monkeypatch.delenv("DISPATCH_MATCHING_AUTO_THRESHOLD", raising=False)
    assert get_auto_threshold() == 70.0


def test_auto_match_at_threshold_assigns(db_session):
    carrier, truck, driver = make_fleet(
        db_session, compliance_status="review"
    )
    make_driver(db_session, carrier, truck, name="Second Driver", hos=1.0)
    load = make_load(db_session, equipment_required="reefer")
    driver.hos_hours_remaining = 1.0
    db_session.commit()
    result = score_pair(load, carrier, truck, driver)
    assert result["total"] == 70.0
    assignment = auto_match(db_session, load)
    assert assignment is not None
    assert assignment.matched_by == "auto"
    assert assignment.match_score == 70.0
    db_session.refresh(load)
    assert load.status == "assigned"
    assert load.carrier_id == carrier.id
    assert load.truck_id == truck.id
    assert load.driver_id == driver.id


def test_auto_match_just_below_threshold_does_not_assign(db_session):
    carrier, truck, driver = make_fleet(
        db_session, compliance_status="review"
    )
    driver.hos_hours_remaining = 1.0
    db_session.commit()
    load = make_load(
        db_session, rate_usd=99.0, equipment_required="reefer"
    )
    result = score_pair(load, carrier, truck, driver)
    assert result["total"] < 70.0
    assignment = auto_match(db_session, load)
    assert assignment is None
    db_session.refresh(load)
    assert load.status == "posted"
    attempt = (
        db_session.query(MatchAttempt).filter_by(load_id=load.id).first()
    )
    assert attempt is not None
    assert attempt.matched is False
    assert attempt.score == result["total"]
    assert attempt.reason is not None


def test_auto_match_unmatched_hazmat_records_reason(db_session):
    carrier, truck, driver = make_fleet(db_session)
    load = make_load(db_session, equipment_required="hazmat", hazmat=True)
    assignment = auto_match(db_session, load)
    assert assignment is None
    attempt = (
        db_session.query(MatchAttempt).filter_by(load_id=load.id).first()
    )
    assert attempt.matched is False
    assert attempt.score == 0.0
    assert attempt.reason == "hazmat needs manual review"


def test_auto_match_no_candidates_records_attempt(db_session):
    load = make_load(db_session)
    assignment = auto_match(db_session, load)
    assert assignment is None
    attempt = (
        db_session.query(MatchAttempt).filter_by(load_id=load.id).first()
    )
    assert attempt.matched is False
    assert attempt.reason == "no compliant carrier"


def test_auto_match_threshold_from_env(monkeypatch, db_session):
    carrier, truck, driver = make_fleet(
        db_session, compliance_status="review"
    )
    load = make_load(db_session)
    assert score_pair(load, carrier, truck, driver)["total"] == 95.0
    monkeypatch.setenv("DISPATCH_MATCHING_AUTO_THRESHOLD", "96.0")
    assert get_auto_threshold() == 96.0
    assert auto_match(db_session, load) is None
    monkeypatch.setenv("DISPATCH_MATCHING_AUTO_THRESHOLD", "70.0")
    load2 = make_load(db_session, reference="LD-000002")
    assert auto_match(db_session, load2) is not None


def test_auto_match_idempotent(db_session):
    carrier, truck, driver = make_fleet(db_session)
    load = make_load(db_session)
    first = auto_match(db_session, load)
    second = auto_match(db_session, load)
    assert first is not None
    assert second is not None
    assert first.id == second.id
    count = (
        db_session.query(Assignment).filter_by(load_id=load.id).count()
    )
    assert count == 1


def test_auto_match_skips_non_posted_load(db_session):
    carrier, truck, driver = make_fleet(db_session)
    load = make_load(db_session)
    load.status = "cancelled"
    db_session.commit()
    assert auto_match(db_session, load) is None
    assert db_session.query(MatchAttempt).count() == 0


def test_auto_match_moves_truck_and_driver_on_load(db_session):
    carrier, truck, driver = make_fleet(db_session)
    load = make_load(db_session)
    auto_match(db_session, load)
    db_session.refresh(truck)
    db_session.refresh(driver)
    assert truck.status == "on_load"
    assert driver.status == "on_load"


def test_rank_candidates_sorted_and_zero_scored_included(db_session):
    good = make_carrier(db_session, mc_number="MC-100001")
    good_truck = make_truck(db_session, good, unit="UNIT-00001")
    make_driver(db_session, good, good_truck)
    bad = make_carrier(
        db_session, mc_number="MC-100002", compliance_status="suspended"
    )
    bad_truck = make_truck(db_session, bad, unit="UNIT-00002")
    make_driver(db_session, bad, bad_truck)
    load = make_load(db_session)
    ranked = rank_candidates(db_session, load)
    assert len(ranked) == 2
    assert ranked[0]["carrier_id"] == good.id
    assert ranked[0]["total"] == 100.0
    assert ranked[0]["reason"] is None
    assert ranked[1]["carrier_id"] == bad.id
    assert ranked[1]["total"] == 0.0
    assert ranked[1]["reason"] == "no compliant carrier"
    assert ranked[0]["truck_unit_number"] == "UNIT-00001"
    assert ranked[0]["driver_name"] == "James Carter"
    assert ranked[0]["carrier_name"] == "Carrier MC-100001"
    assert set(ranked[0]["breakdown"]) == {
        "lane", "rate", "capacity", "equipment", "compliance", "hours",
    }


def test_rank_candidates_skips_carrier_without_free_truck(db_session):
    carrier = make_carrier(db_session)
    truck = make_truck(db_session, carrier, status="on_load")
    make_driver(db_session, carrier, truck, status="on_load")
    load = make_load(db_session)
    assert rank_candidates(db_session, load) == []


def test_rank_candidates_reason_names_lowest_dimension(db_session):
    carrier, truck, driver = make_fleet(db_session)
    load = make_load(db_session, lane="CHI-RFD", rate_usd=212.5)
    ranked = rank_candidates(db_session, load)
    assert ranked[0]["total"] == 0.0
    assert ranked[0]["reason"] == "no carrier in lane"


def test_auto_match_off_lane_load_does_not_match(db_session):
    carrier, truck, driver = make_fleet(db_session)
    load = make_load(db_session, lane="CHI-RFD", rate_usd=212.5)
    assert auto_match(db_session, load) is None
    db_session.refresh(load)
    assert load.status == "posted"
    attempt = db_session.query(MatchAttempt).filter_by(load_id=load.id).first()
    assert attempt is not None
    assert attempt.matched is False
    assert attempt.reason == "no carrier in lane"


def test_auto_match_low_rate_load_does_not_match(db_session):
    carrier, truck, driver = make_fleet(db_session)
    load = make_load(db_session, rate_usd=50.0)
    assert auto_match(db_session, load) is None
    db_session.refresh(load)
    assert load.status == "posted"
    attempt = db_session.query(MatchAttempt).filter_by(load_id=load.id).first()
    assert attempt is not None
    assert attempt.matched is False
    assert attempt.reason == "rate below carrier minimum"


def test_run_matching_report_from_real_run(db_session):
    carrier, truck, driver = make_fleet(db_session)
    truck2 = make_truck(db_session, carrier, unit="UNIT-00002")
    make_driver(db_session, carrier, truck2, name="Maria Santos")
    truck3 = make_truck(db_session, carrier, unit="UNIT-00003")
    make_driver(db_session, carrier, truck3, name="Robert Kim")
    make_load(db_session, reference="LD-000001")
    make_load(db_session, reference="LD-000002")
    make_load(
        db_session,
        reference="LD-000003",
        equipment_required="hazmat",
        hazmat=True,
    )
    report = run_matching(db_session)
    assert report["total"] == 3
    assert report["matched"] == 2
    assert report["unmatched"] == 1
    assert report["match_rate"] == pytest.approx(2 / 3)
    assert report["reasons"] == {"hazmat needs manual review": 1}
    assert report["matching_ms"] >= 0.0
    assert db_session.query(Assignment).count() == 2
    assert db_session.query(MatchAttempt).count() == 3


def test_run_matching_empty_report(db_session):
    report = run_matching(db_session)
    assert report == {
        "total": 0,
        "matched": 0,
        "unmatched": 0,
        "match_rate": 0.0,
        "reasons": {},
        "matching_ms": pytest.approx(report["matching_ms"]),
    }


def test_match_single_load_assigns_and_audits(db_session):
    admin = make_user(db_session)
    carrier, truck, driver = make_fleet(db_session)
    load = make_load(db_session)
    assignment, best = match_single_load(
        db_session, load.id, user_id=admin.id, ip="127.0.0.1"
    )
    assert assignment is not None
    assert best is not None
    assert best["total"] == 100.0
    audit = (
        db_session.query(AuditLog)
        .filter_by(action="matching.auto")
        .first()
    )
    assert audit is not None
    assert audit.user_id == admin.id
    assert audit.resource_id == load.id


def test_match_single_load_unmatched_audits_run(db_session):
    admin = make_user(db_session)
    load = make_load(db_session)
    assignment, best = match_single_load(
        db_session, load.id, user_id=admin.id, ip="127.0.0.1"
    )
    assert assignment is None
    assert best is None
    audit = (
        db_session.query(AuditLog).filter_by(action="matching.run").first()
    )
    assert audit is not None


def test_match_single_load_missing_raises(db_session):
    with pytest.raises(LookupError):
        match_single_load(db_session, 999)


def test_override_assign_manual(db_session):
    admin = make_user(db_session)
    carrier, truck, driver = make_fleet(db_session)
    load = make_load(db_session, equipment_required="hazmat", hazmat=True)
    assignment = override_assign(
        db_session,
        load.id,
        carrier.id,
        truck.id,
        driver.id,
        "Customer asked for this carrier",
        user_id=admin.id,
        ip="127.0.0.1",
    )
    assert assignment.matched_by == "manual"
    assert assignment.match_score is None
    db_session.refresh(load)
    assert load.status == "assigned"
    assert load.carrier_id == carrier.id
    attempt = (
        db_session.query(MatchAttempt).filter_by(load_id=load.id).first()
    )
    assert attempt.matched is True
    assert attempt.reason == "Customer asked for this carrier"
    audit = (
        db_session.query(AuditLog)
        .filter_by(action="matching.override")
        .first()
    )
    assert audit is not None
    assert audit.user_id == admin.id


def test_override_assign_requires_reason(db_session):
    carrier, truck, driver = make_fleet(db_session)
    load = make_load(db_session)
    with pytest.raises(ValueError, match="Reason is required"):
        override_assign(
            db_session, load.id, carrier.id, truck.id, driver.id, "  "
        )


def test_override_assign_validates_entities(db_session):
    carrier, truck, driver = make_fleet(db_session)
    load = make_load(db_session)
    with pytest.raises(LookupError):
        override_assign(
            db_session, load.id, 999, truck.id, driver.id, "Manual pick"
        )
    with pytest.raises(LookupError):
        override_assign(
            db_session, 999, carrier.id, truck.id, driver.id, "Manual pick"
        )
    other = make_carrier(db_session, mc_number="MC-100002")
    other_truck = make_truck(db_session, other, unit="UNIT-00002")
    with pytest.raises(ValueError, match="does not belong"):
        override_assign(
            db_session,
            load.id,
            carrier.id,
            other_truck.id,
            driver.id,
            "Manual pick",
        )


def test_override_assign_requires_posted_load(db_session):
    carrier, truck, driver = make_fleet(db_session)
    load = make_load(db_session)
    auto_match(db_session, load)
    truck2 = make_truck(db_session, carrier, unit="UNIT-00002")
    driver2 = make_driver(
        db_session, carrier, truck2, name="Maria Santos"
    )
    with pytest.raises(ValueError, match="not posted"):
        override_assign(
            db_session,
            load.id,
            carrier.id,
            truck2.id,
            driver2.id,
            "Manual pick",
        )


def test_get_match_report_reads_recorded_attempts(db_session):
    carrier, truck, driver = make_fleet(db_session)
    truck2 = make_truck(db_session, carrier, unit="UNIT-00002")
    make_driver(db_session, carrier, truck2, name="Maria Santos")
    make_load(db_session, reference="LD-000001")
    make_load(
        db_session,
        reference="LD-000002",
        equipment_required="hazmat",
        hazmat=True,
    )
    run_matching(db_session)
    report = get_match_report(db_session)
    assert report["total_attempts"] == 2
    assert report["matched"] == 1
    assert report["unmatched"] == 1
    assert report["match_rate"] == pytest.approx(0.5)
    assert report["reasons"] == {"hazmat needs manual review": 1}


def test_override_assign_validates_driver_and_availability(db_session):
    carrier, truck, driver = make_fleet(db_session)
    load = make_load(db_session)
    other = make_carrier(db_session, mc_number="MC-100002")
    other_driver = make_driver(
        db_session, other, None, name="Maria Santos"
    )
    with pytest.raises(ValueError, match="does not belong"):
        override_assign(
            db_session,
            load.id,
            carrier.id,
            truck.id,
            other_driver.id,
            "Manual pick",
        )
    with pytest.raises(LookupError):
        override_assign(
            db_session, load.id, carrier.id, 999, driver.id, "Manual pick"
        )
    with pytest.raises(LookupError):
        override_assign(
            db_session, load.id, carrier.id, truck.id, 999, "Manual pick"
        )
    busy_truck = make_truck(db_session, carrier, unit="UNIT-00002", status="on_load")
    busy_driver = make_driver(
        db_session, carrier, busy_truck, name="Robert Kim", status="on_load"
    )
    with pytest.raises(ValueError, match="not available"):
        override_assign(
            db_session,
            load.id,
            carrier.id,
            busy_truck.id,
            driver.id,
            "Manual pick",
        )
    free_truck = make_truck(db_session, carrier, unit="UNIT-00003")
    with pytest.raises(ValueError, match="not available"):
        override_assign(
            db_session,
            load.id,
            carrier.id,
            free_truck.id,
            busy_driver.id,
            "Manual pick",
        )


def test_score_pair_bad_carrier_data_and_zero_rate(db_session):
    carrier = make_carrier(db_session, rate_per_mile=0.0)
    carrier.lanes = "not json"
    carrier.equipment = "not json"
    db_session.commit()
    truck = make_truck(db_session, carrier)
    driver = make_driver(db_session, carrier, truck)
    load = make_load(db_session)
    result = score_pair(load, carrier, truck, driver)
    assert result["breakdown"]["lane"] == 0.0
    assert result["breakdown"]["equipment"] == 0.0
    assert result["breakdown"]["rate"] == 1.0


def test_get_match_report_empty(db_session):
    report = get_match_report(db_session)
    assert report["total_attempts"] == 0
    assert report["match_rate"] == 0.0
    assert report["reasons"] == {}


def test_seed_loads_requires_carriers(db_session):
    with pytest.raises(ValueError, match="Seed the GPS fleet first"):
        seed_loads(db_session, n=10, seed=7)


def test_seed_loads_creates_mix_and_is_idempotent(db_session):
    generate_fleet(db_session, n=200, seed=42)
    created = seed_loads(db_session, n=500, seed=7)
    assert created == 500
    loads = db_session.query(Load).all()
    assert len(loads) == 500
    assert all(load.status == "posted" for load in loads)
    assert all(5000 <= load.weight_lbs <= 45000 for load in loads)
    hazmat_loads = [load for load in loads if load.hazmat]
    assert len(hazmat_loads) >= 1
    assert all(
        load.equipment_required == "hazmat" for load in hazmat_loads
    )
    off_lane = [load for load in loads if load.lane == "JOL-DAL"]
    assert len(off_lane) >= 1
    assert all(load.lane in LANES for load in loads if load.lane != "JOL-DAL")
    assert seed_loads(db_session, n=500, seed=7) == 500
    assert db_session.query(Load).count() == 500
    assert seed_loads(db_session, n=10, seed=7, force=True) == 10
    assert db_session.query(Load).count() == 510


def test_created_load_keeps_equipment_and_hazmat(mclient, db_session):
    admin = make_user(db_session)
    body = {
        "origin": "Chicago, IL",
        "destination": "Joliet, IL",
        "lane": "CHI-JOL",
        "weight_lbs": 20000,
        "rate_usd": 400.0,
        "equipment_required": "reefer",
        "hazmat": True,
    }
    response = mclient.post("/loads", json=body, headers=auth_headers(admin))
    assert response.status_code == 201
    assert response.json()["equipment_required"] == "reefer"
    assert response.json()["hazmat"] is True
    row = db_session.query(Load).filter_by(id=response.json()["id"]).first()
    assert row.equipment_required == "reefer"
    assert row.hazmat is True


def test_run_endpoint_returns_real_report(mclient, db_session):
    admin = make_user(db_session)
    carrier, truck, driver = make_fleet(db_session)
    truck2 = make_truck(db_session, carrier, unit="UNIT-00002")
    make_driver(db_session, carrier, truck2, name="Maria Santos")
    make_load(db_session, reference="LD-000001")
    make_load(
        db_session,
        reference="LD-000002",
        equipment_required="hazmat",
        hazmat=True,
    )
    response = mclient.post("/matching/run", headers=auth_headers(admin))
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 2
    assert body["matched"] == 1
    assert body["unmatched"] == 1
    assert body["match_rate"] == pytest.approx(0.5)
    assert body["reasons"] == {"hazmat needs manual review": 1}
    assert body["matching_ms"] >= 0.0
    audit = (
        db_session.query(AuditLog).filter_by(action="matching.run").first()
    )
    assert audit is not None


def test_match_single_endpoint_matched(mclient, db_session):
    admin = make_user(db_session)
    carrier, truck, driver = make_fleet(db_session)
    load = make_load(db_session)
    response = mclient.post(
        f"/matching/loads/{load.id}/match", headers=auth_headers(admin)
    )
    assert response.status_code == 200
    body = response.json()
    assert body["matched"] is True
    assert body["assignment"]["matched_by"] == "auto"
    assert body["assignment"]["match_score"] == 100.0
    assert body["best_candidate"]["carrier_id"] == carrier.id


def test_match_single_endpoint_unmatched(mclient, db_session):
    admin = make_user(db_session)
    carrier, truck, driver = make_fleet(db_session)
    load = make_load(db_session, equipment_required="hazmat", hazmat=True)
    response = mclient.post(
        f"/matching/loads/{load.id}/match", headers=auth_headers(admin)
    )
    assert response.status_code == 200
    body = response.json()
    assert body["matched"] is False
    assert body["assignment"] is None
    assert body["reason"] == "hazmat needs manual review"


def test_match_single_endpoint_404(mclient, db_session):
    admin = make_user(db_session)
    response = mclient.post(
        "/matching/loads/999/match", headers=auth_headers(admin)
    )
    assert response.status_code == 404


def test_candidates_endpoint_ranked(mclient, db_session):
    admin = make_user(db_session)
    carrier, truck, driver = make_fleet(db_session)
    load = make_load(db_session)
    response = mclient.get(
        f"/matching/loads/{load.id}/candidates",
        headers=auth_headers(admin),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["load_id"] == load.id
    assert len(body["candidates"]) == 1
    candidate = body["candidates"][0]
    assert candidate["total"] == 100.0
    assert candidate["breakdown"]["lane"] == 1.0
    assert candidate["truck_unit_number"] == "UNIT-00001"


def test_candidates_endpoint_404(mclient, db_session):
    admin = make_user(db_session)
    response = mclient.get(
        "/matching/loads/999/candidates", headers=auth_headers(admin)
    )
    assert response.status_code == 404


def test_report_endpoint_reads_attempts(mclient, db_session):
    admin = make_user(db_session)
    carrier, truck, driver = make_fleet(db_session)
    make_load(db_session, reference="LD-000001")
    run_matching(db_session)
    response = mclient.get("/matching/report", headers=auth_headers(admin))
    assert response.status_code == 200
    body = response.json()
    assert body["total_attempts"] == 1
    assert body["matched"] == 1
    assert body["match_rate"] == pytest.approx(1.0)


def test_override_endpoint(mclient, db_session):
    admin = make_user(db_session)
    carrier, truck, driver = make_fleet(db_session)
    load = make_load(db_session)
    response = mclient.post(
        f"/matching/loads/{load.id}/override",
        json={
            "carrier_id": carrier.id,
            "truck_id": truck.id,
            "driver_id": driver.id,
            "reason": "Customer asked for this carrier",
        },
        headers=auth_headers(admin),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["matched_by"] == "manual"
    assert body["match_score"] is None
    db_session.refresh(load)
    assert load.status == "assigned"


def test_override_endpoint_requires_reason(mclient, db_session):
    admin = make_user(db_session)
    carrier, truck, driver = make_fleet(db_session)
    load = make_load(db_session)
    response = mclient.post(
        f"/matching/loads/{load.id}/override",
        json={
            "carrier_id": carrier.id,
            "truck_id": truck.id,
            "driver_id": driver.id,
            "reason": "no",
        },
        headers=auth_headers(admin),
    )
    assert response.status_code == 422
    response = mclient.post(
        f"/matching/loads/{load.id}/override",
        json={
            "carrier_id": carrier.id,
            "truck_id": truck.id,
            "driver_id": driver.id,
        },
        headers=auth_headers(admin),
    )
    assert response.status_code == 422


def test_override_endpoint_load_not_posted_returns_422(mclient, db_session):
    admin = make_user(db_session)
    carrier, truck, driver = make_fleet(db_session)
    load = make_load(db_session)
    auto_match(db_session, load)
    truck2 = make_truck(db_session, carrier, unit="UNIT-00002")
    driver2 = make_driver(db_session, carrier, truck2, name="Maria Santos")
    response = mclient.post(
        f"/matching/loads/{load.id}/override",
        json={
            "carrier_id": carrier.id,
            "truck_id": truck2.id,
            "driver_id": driver2.id,
            "reason": "Manual pick",
        },
        headers=auth_headers(admin),
    )
    assert response.status_code == 422


def test_override_endpoint_404(mclient, db_session):
    admin = make_user(db_session)
    carrier, truck, driver = make_fleet(db_session)
    response = mclient.post(
        "/matching/loads/999/override",
        json={
            "carrier_id": carrier.id,
            "truck_id": truck.id,
            "driver_id": driver.id,
            "reason": "Manual pick",
        },
        headers=auth_headers(admin),
    )
    assert response.status_code == 404


def test_matching_rbac(mclient, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com",
        role="dispatcher",
    )
    driver_user = make_user(
        db_session, username="drv", email="drv@example.com", role="driver"
    )
    carrier, truck, driver = make_fleet(db_session)
    load = make_load(db_session)
    for method, path, kwargs in [
        ("POST", "/matching/run", {}),
        ("POST", f"/matching/loads/{load.id}/match", {}),
        ("GET", f"/matching/loads/{load.id}/candidates", {}),
        ("GET", "/matching/report", {}),
        (
            "POST",
            f"/matching/loads/{load.id}/override",
            {
                "json": {
                    "carrier_id": carrier.id,
                    "truck_id": truck.id,
                    "driver_id": driver.id,
                    "reason": "Manual pick",
                }
            },
        ),
    ]:
        response = mclient.request(
            method, path, headers=auth_headers(driver_user), **kwargs
        )
        assert response.status_code == 403, (method, path)
        response = mclient.request(method, path, **kwargs)
        assert response.status_code == 401, (method, path)
    response = mclient.post("/matching/run", headers=auth_headers(dispatcher))
    assert response.status_code == 200


def test_matching_dispatcher_can_use_endpoints(mclient, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com",
        role="dispatcher",
    )
    load = make_load(db_session)
    response = mclient.get(
        f"/matching/loads/{load.id}/candidates",
        headers=auth_headers(dispatcher),
    )
    assert response.status_code == 200
    response = mclient.get("/matching/report", headers=auth_headers(dispatcher))
    assert response.status_code == 200
