from dataclasses import dataclass
from typing import Literal, Protocol
import uuid

from sqlalchemy.orm import Session
import torch

from app.dkt.dataset import load_user_interaction_sequence
from app.dkt.encoding import SkillVocabulary, encode_inference_inputs
from app.dkt.model import DeepKnowledgeTracingLSTM
from app.repositories import analytics_repo


@dataclass(frozen=True)
class MasteryPrediction:
    skill_scores: dict[str, float]
    source: Literal["dkt_lstm", "heuristic"]


class MasteryEstimator(Protocol):
    @property
    def source(self) -> Literal["dkt_lstm", "heuristic"]:
        ...

    def predict_all_skills(self, db: Session, user_id: uuid.UUID) -> MasteryPrediction:
        ...

    def estimate_skill_update(
        self,
        db: Session,
        user_id: uuid.UUID,
        *,
        skill_id: str,
        current_score: float | None,
        is_correct: bool,
        question_type: str,
    ) -> tuple[float, str, Literal["dkt_lstm", "heuristic"]]:
        ...


class HeuristicMasteryEstimator:
    """Deterministic fallback mastery updater when no trained DKT checkpoint is loaded."""

    @property
    def source(self) -> Literal["dkt_lstm", "heuristic"]:
        return "heuristic"

    def predict_all_skills(self, db: Session, user_id: uuid.UUID) -> MasteryPrediction:
        rows = analytics_repo.get_skills_with_user_states(db, user_id)
        scores = {
            skill.id: round(float(state.mastery_score), 2) if state is not None else 0.0
            for skill, state in rows
        }
        return MasteryPrediction(skill_scores=scores, source="heuristic")

    def estimate_skill_update(
        self,
        db: Session,
        user_id: uuid.UUID,
        *,
        skill_id: str,
        current_score: float | None,
        is_correct: bool,
        question_type: str,
    ) -> tuple[float, str, Literal["dkt_lstm", "heuristic"]]:
        del db, user_id, skill_id
        baseline = 50.0 if current_score is None else current_score
        if is_correct:
            delta = 35.0 if question_type == "followup" else 20.0
            new_score = min(100.0, baseline + delta)
            new_status = "mastered" if new_score >= 80.0 else "developing"
        else:
            new_score = max(15.0, baseline - 10.0)
            new_status = "gap_detected"
        return round(new_score, 2), new_status, "heuristic"


class DKTMasteryEstimator:
    """Live PyTorch DeepKnowledgeTracingLSTM mastery estimator using chronological DB history."""

    def __init__(
        self,
        model: DeepKnowledgeTracingLSTM,
        vocab: SkillVocabulary,
    ) -> None:
        self.model = model
        self.vocab = vocab
        self._fallback = HeuristicMasteryEstimator()

    @property
    def source(self) -> Literal["dkt_lstm", "heuristic"]:
        return "dkt_lstm"

    def predict_all_skills(self, db: Session, user_id: uuid.UUID) -> MasteryPrediction:
        skill_indices, correct_flags = load_user_interaction_sequence(
            db, user_id, self.vocab
        )
        if not skill_indices:
            return MasteryPrediction(
                skill_scores={sid: 0.0 for sid in self.vocab.skills},
                source="dkt_lstm",
            )

        tokens = encode_inference_inputs(
            skill_indices, correct_flags, self.vocab.num_skills
        )
        input_tensor = torch.tensor(tokens, dtype=torch.long)
        probs = self.model.predict_latest_skill_probs(input_tensor)

        scores = {
            self.vocab.index_to_skill[idx]: round(float(probs[idx].item()) * 100.0, 2)
            for idx in range(self.vocab.num_skills)
        }
        return MasteryPrediction(skill_scores=scores, source="dkt_lstm")

    def estimate_skill_update(
        self,
        db: Session,
        user_id: uuid.UUID,
        *,
        skill_id: str,
        current_score: float | None,
        is_correct: bool,
        question_type: str,
    ) -> tuple[float, str, Literal["dkt_lstm", "heuristic"]]:
        if skill_id not in self.vocab.skill_to_index:
            return self._fallback.estimate_skill_update(
                db,
                user_id,
                skill_id=skill_id,
                current_score=current_score,
                is_correct=is_correct,
                question_type=question_type,
            )

        prediction = self.predict_all_skills(db, user_id)
        updated_score = prediction.skill_scores[skill_id]
        if not is_correct:
            new_status = "gap_detected"
        else:
            new_status = "mastered" if updated_score >= 80.0 else "developing"
        return updated_score, new_status, "dkt_lstm"
