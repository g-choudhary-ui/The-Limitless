from collections.abc import Generator
from datetime import datetime, timedelta, timezone
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.orm import Session

from app.api import deps
from app.core.security import hash_password
from app.db.seed import seed_curriculum
from app.db.session import engine, get_db
from app.dkt.predictor import DKTMasteryEstimator, HeuristicMasteryEstimator
from app.dkt.revision import compute_decayed_retention
from app.dkt.trainer import load_dkt_checkpoint
from app.main import create_app
from app.models import LearnerProfile, Question, StrategyExperiment, User, UserSkillState
from app.repositories import learning_repo
from app.schemas.learning import AssessmentSubmitRequest
from app.services import learning_service


@pytest.fixture
def db_session() -> Generator[Session, None, None]:
    """Isolate each DKT integration test inside a rolled-back PostgreSQL transaction."""
    connection = engine.connect()
    outer_transaction = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        seed_curriculum(session)
        yield session
    finally:
        session.close()
        outer_transaction.rollback()
        connection.close()


def _create_user_with_profile(
    db: Session,
    *,
    preferred_format: str = "worked_example",
) -> User:
    user = User(
        email=f"dkt_{uuid.uuid4().hex[:8]}@example.com",
        hashed_password=hash_password("StrongPass123!"),
        full_name="DKT Learner",
    )
    db.add(user)
    db.flush()
    db.add(LearnerProfile(user_id=user.id, preferred_format=preferred_format))
    db.flush()
    return user


def test_ebbinghaus_decay_math() -> None:
    fresh = compute_decayed_retention(0.8, days_since=0.0, evidence_count=1)
    stale = compute_decayed_retention(0.8, days_since=14.0, evidence_count=1)
    reinforced = compute_decayed_retention(0.8, days_since=14.0, evidence_count=5)

    assert fresh == pytest.approx(0.8, rel=1e-6)
    assert 0.0 < stale < fresh
    assert stale < reinforced < fresh
    assert compute_decayed_retention(1.4, days_since=-3.0, evidence_count=0) == pytest.approx(1.0)


def test_dkt_submit_assessment_after_flush_and_unassessed_isolation(
    db_session: Session,
) -> None:
    assert deps.DEFAULT_DKT_CHECKPOINT_PATH.exists(), "Train DKT checkpoint before running integration tests."
    model, vocab, _ = load_dkt_checkpoint(deps.DEFAULT_DKT_CHECKPOINT_PATH)
    estimator = DKTMasteryEstimator(model=model, vocab=vocab)

    user = _create_user_with_profile(db_session)
    question = Question(
        id=f"q_rec_{uuid.uuid4().hex[:8]}",
        skill_id="recursion_basics",
        prompt="What stops infinite recursion?",
        options=[
            {
                "id": "A",
                "text": "A base case",
                "is_correct": True,
                "misconception": None,
                "feedback": "Correct!",
            },
            {
                "id": "B",
                "text": "More stack frames",
                "is_correct": False,
                "misconception": "missing_base_case",
                "feedback": "Recursion terminates via a base case.",
            },
        ],
        concept_tested="Base case termination",
        difficulty="easy",
        question_type="diagnostic",
    )
    db_session.add(question)
    db_session.flush()

    wrong_scores: list[float] = []
    for _ in range(3):
        out = learning_service.submit_assessment(
            db_session,
            user.id,
            AssessmentSubmitRequest(
                skill_id="recursion_basics",
                question_id=question.id,
                selected_option_id="B",
                confidence_level="low",
                time_spent_ms=4000,
            ),
            estimator=estimator,
        )
        assert out.mastery_source == "dkt_lstm"
        assert out.new_status == "gap_detected"
        wrong_scores.append(out.updated_mastery_score)

    right_scores: list[float] = []
    for _ in range(2):
        out = learning_service.submit_assessment(
            db_session,
            user.id,
            AssessmentSubmitRequest(
                skill_id="recursion_basics",
                question_id=question.id,
                selected_option_id="A",
                confidence_level="high",
                time_spent_ms=3500,
            ),
            estimator=estimator,
        )
        assert out.mastery_source == "dkt_lstm"
        right_scores.append(out.updated_mastery_score)

    assert right_scores[-1] > wrong_scores[-1]

    # Only the practiced skill should have a persisted UserSkillState row; others stay unassessed.
    states = learning_repo.list_user_skill_states(db_session, user.id)
    assert [s.skill_id for s in states] == ["recursion_basics"]
    assert states[0].evidence_count == 5

    plan = learning_service.get_revision_recommendations(
        db_session, user.id, estimator=estimator
    )
    status_by_skill = {item.skill_id: item.status for item in plan.recommendations}
    assert status_by_skill["bst_invariants"] == "unassessed"
    assert status_by_skill["dp_memoization"] == "unassessed"
    assert status_by_skill["cache_invalidation"] == "unassessed"


def test_revision_plan_prioritizes_gaps_decay_and_best_strategy(
    db_session: Session,
) -> None:
    user = _create_user_with_profile(db_session, preferred_format="worked_example")
    now = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)

    db_session.add_all(
        [
            StrategyExperiment(
                user_id=user.id,
                skill_id="bst_invariants",
                strategy_type="worked_example",
                retention_score=65.0,
                clarity_rating=3,
                followup_correct=False,
            ),
            StrategyExperiment(
                user_id=user.id,
                skill_id="bst_invariants",
                strategy_type="visual_diagram",
                retention_score=92.0,
                clarity_rating=5,
                followup_correct=True,
            ),
            UserSkillState(
                user_id=user.id,
                skill_id="recursion_basics",
                mastery_score=35.0,
                evidence_count=2,
                status="gap_detected",
                last_assessed_at=now - timedelta(days=1),
            ),
            UserSkillState(
                user_id=user.id,
                skill_id="dp_memoization",
                mastery_score=72.0,
                evidence_count=1,
                status="developing",
                last_assessed_at=now - timedelta(days=12),
            ),
            UserSkillState(
                user_id=user.id,
                skill_id="bst_invariants",
                mastery_score=90.0,
                evidence_count=3,
                status="mastered",
                last_assessed_at=now,
            ),
        ]
    )
    db_session.flush()

    plan = learning_service.get_revision_recommendations(
        db_session,
        user.id,
        estimator=HeuristicMasteryEstimator(),
        now=now,
    )

    assert plan.mastery_source == "heuristic"
    assert plan.best_strategy_format == "visual_diagram"

    ranked_ids = [rec.skill_id for rec in plan.recommendations]
    assert ranked_ids[0] == "recursion_basics"
    assert ranked_ids.index("dp_memoization") < ranked_ids.index("bst_invariants")

    by_id = {rec.skill_id: rec for rec in plan.recommendations}
    assert by_id["recursion_basics"].priority == "high"
    assert by_id["dp_memoization"].priority == "high"
    assert by_id["dp_memoization"].effective_retention < 60.0
    assert by_id["bst_invariants"].priority == "low"
    assert all(rec.recommended_format == "visual_diagram" for rec in plan.recommendations)


def test_dkt_and_revisions_http_e2e(db_session: Session) -> None:
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db_session
    client = TestClient(app)

    unauth = client.get("/api/v1/learning-path/revisions")
    assert unauth.status_code in (401, 403)

    email = f"dkt_e2e_{uuid.uuid4().hex[:8]}@example.com"
    password = "StrongPassword123!"
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": password,
            "full_name": "E2E DKT Student",
        },
    )
    assert reg.status_code == 201
    login = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    )
    assert login.status_code == 200
    token = login.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    sub = client.post(
        "/api/v1/assessments/submit",
        headers=headers,
        json={
            "skill_id": "bst_invariants",
            "question_id": "q_bst_1",
            "selected_option_id": "A",
            "confidence_level": "high",
            "time_spent_ms": 2800,
        },
    )
    assert sub.status_code == 200
    sub_body = sub.json()
    assert sub_body["mastery_source"] == "dkt_lstm"
    assert 0.0 <= sub_body["updated_mastery_score"] <= 100.0

    rev = client.get("/api/v1/learning-path/revisions", headers=headers)
    assert rev.status_code == 200
    rev_body = rev.json()
    assert rev_body["mastery_source"] == "dkt_lstm"
    assert len(rev_body["recommendations"]) >= 4

    by_id = {item["skill_id"]: item for item in rev_body["recommendations"]}
    assert by_id["bst_invariants"]["status"] in ("developing", "mastered")
    assert by_id["dp_memoization"]["status"] == "unassessed"


def test_get_dkt_estimator_falls_back_when_checkpoint_missing(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    deps.get_dkt_estimator.cache_clear()
    monkeypatch.setattr(deps, "DEFAULT_DKT_CHECKPOINT_PATH", tmp_path / "missing.pt")
    try:
        estimator = deps.get_dkt_estimator()
        assert estimator.source == "heuristic"
    finally:
        deps.get_dkt_estimator.cache_clear()
