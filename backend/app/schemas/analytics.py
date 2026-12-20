from pydantic import BaseModel, Field


class RadarSkillOut(BaseModel):
    skill_id: str
    subject: str
    title: str
    demonstrated: float = Field(..., ge=0.0, le=100.0)
    required: float = Field(..., ge=0.0, le=100.0)
    assessed: bool
    evidence_status: str


class SkillsRadarOut(BaseModel):
    target_profile: str
    skills: list[RadarSkillOut]


class StrategyEfficacyOut(BaseModel):
    strategy_type: str
    avg_retention: float = Field(..., ge=0.0, le=100.0)
    trials_completed: int = Field(..., ge=0)
    success_rate: float = Field(..., ge=0.0, le=100.0)
    recommended: bool


class AnalyticsOverviewOut(BaseModel):
    total_interactions: int = Field(..., ge=0)
    overall_accuracy: float = Field(..., ge=0.0, le=100.0)
    avg_mastery: float = Field(..., ge=0.0, le=100.0)
    skills_mastered: int = Field(..., ge=0)
    skills_developing: int = Field(..., ge=0)
    active_gaps: int = Field(..., ge=0)
    unassessed_skills: int = Field(..., ge=0)
    strategy_efficacy: list[StrategyEfficacyOut]
