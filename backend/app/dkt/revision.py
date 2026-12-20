from datetime import datetime, timezone
import math
from typing import Any, Literal

from app.dkt.predictor import MasteryPrediction
from app.models.learning import Skill, UserSkillState
from app.schemas.learning import RevisionPlanOut, RevisionRecommendationOut

VALID_STUDY_FORMATS = (
    "worked_example",
    "visual_diagram",
    "active_practice",
    "structured_text",
)


def compute_decayed_retention(
    mastery_prob: float,
    days_since: float,
    evidence_count: int,
) -> float:
    """Compute Ebbinghaus decayed retention in [0, 1] with evidence-scaled stability."""
    prob = min(1.0, max(0.0, float(mastery_prob)))
    elapsed = max(0.0, float(days_since))
    stability_days = 7.0 + 3.0 * max(0, int(evidence_count))
    return float(prob * math.exp(-elapsed / stability_days))


def _resolve_best_format(
    strategy_aggregates: list[dict[str, Any]],
    preferred_format: str | None,
) -> str:
    if strategy_aggregates:
        best = max(
            strategy_aggregates,
            key=lambda row: (
                float(row.get("avg_retention", 0.0)),
                float(row.get("success_rate", 0.0)),
                int(row.get("trials_completed", 0)),
            ),
        )
        candidate = str(best.get("strategy_type", ""))
        if candidate in VALID_STUDY_FORMATS:
            return candidate

    if preferred_format and preferred_format in VALID_STUDY_FORMATS:
        return preferred_format
    return "worked_example"


def build_revision_plan(
    *,
    skill_rows: list[tuple[Skill, UserSkillState | None]],
    dkt_prediction: MasteryPrediction,
    strategy_aggregates: list[dict[str, Any]],
    preferred_format: str | None,
    now: datetime | None = None,
) -> RevisionPlanOut:
    """Rank curriculum skills by urgency using Ebbinghaus decay, DKT readiness, and best format."""
    ref_now = now or datetime.now(timezone.utc)
    if ref_now.tzinfo is None:
        ref_now = ref_now.replace(tzinfo=timezone.utc)

    best_format = _resolve_best_format(strategy_aggregates, preferred_format)

    prerequisite_targets: set[str] = set()
    for skill, _ in skill_rows:
        for prereq in skill.prerequisites or []:
            prerequisite_targets.add(prereq)

    scored_items: list[tuple[tuple[int, float, str], RevisionRecommendationOut]] = []

    for skill, state in skill_rows:
        assessed = state is not None and state.evidence_count > 0
        status = state.status if (assessed and state is not None) else "unassessed"
        dkt_score = dkt_prediction.skill_scores.get(
            skill.id,
            round(float(state.mastery_score), 2) if (assessed and state is not None) else 0.0,
        )

        if assessed and state is not None:
            if state.last_assessed_at is not None:
                last_dt = (
                    state.last_assessed_at
                    if state.last_assessed_at.tzinfo is not None
                    else state.last_assessed_at.replace(tzinfo=timezone.utc)
                )
                days_since = max(0.0, (ref_now - last_dt).total_seconds() / 86400.0)
            else:
                days_since = 0.0

            base_prob = (
                dkt_score / 100.0
                if (dkt_prediction.source == "dkt_lstm" and dkt_score > 0.0)
                else float(state.mastery_score) / 100.0
            )
            eff_ret_pct = round(
                compute_decayed_retention(base_prob, days_since, state.evidence_count) * 100.0,
                2,
            )
        else:
            days_since = 0.0
            eff_ret_pct = round(dkt_score, 2) if dkt_prediction.source == "dkt_lstm" else 0.0

        is_prereq = skill.id in prerequisite_targets
        if status == "gap_detected":
            priority: Literal["high", "medium", "low"] = "high"
            tier = 0
            reason = (
                f"Active misconception gap detected — revisit {skill.title} using {best_format}."
            )
        elif assessed and eff_ret_pct < 60.0:
            priority = "high"
            tier = 1
            reason = (
                f"Effective retention dropped to {eff_ret_pct:.1f}% after "
                f"{days_since:.1f} days since last practice."
            )
        elif not assessed and (is_prereq or (dkt_prediction.source == "dkt_lstm" and dkt_score < 60.0)):
            priority = "medium"
            tier = 2
            if is_prereq:
                reason = f"Foundational prerequisite skill (unassessed) — build a baseline using {best_format}."
            else:
                reason = (
                    f"Unassessed skill with {dkt_score:.1f}% DKT readiness — "
                    f"recommended next diagnostic via {best_format}."
                )
        elif assessed and eff_ret_pct < 80.0:
            priority = "medium"
            tier = 3
            reason = f"Developing retention ({eff_ret_pct:.1f}%) — reinforce with {best_format}."
        else:
            priority = "low"
            tier = 4
            if assessed:
                reason = f"Strong retention ({eff_ret_pct:.1f}%) — schedule light spaced review."
            else:
                reason = f"Unassessed skill ready to explore using {best_format}."

        rec = RevisionRecommendationOut(
            skill_id=skill.id,
            title=skill.title,
            status=status,
            dkt_mastery_score=round(dkt_score, 2),
            effective_retention=eff_ret_pct,
            days_since_last_practice=round(days_since, 2),
            priority=priority,
            recommended_format=best_format,
            reason=reason,
        )
        scored_items.append(((tier, eff_ret_pct, skill.id), rec))

    scored_items.sort(key=lambda pair: pair[0])
    return RevisionPlanOut(
        mastery_source=dkt_prediction.source,
        best_strategy_format=best_format,
        recommendations=[rec for _, rec in scored_items],
    )
