from sqlalchemy.orm import Session

from app.curriculum import QUESTIONS, TOPICS
from app.db.session import SessionLocal
from app.models.learning import Question, Skill


def seed_curriculum(db: Session) -> dict[str, int]:
    """Idempotently seed shared curriculum skills and diagnostic questions."""
    for topic in TOPICS:
        db.merge(
            Skill(
                id=topic["id"],
                subject=topic["subject"],
                title=topic["title"],
                description=topic["description"],
                difficulty=topic["difficulty"],
                estimated_minutes=topic.get("estimated_minutes", 10),
                prerequisites=list(topic.get("prerequisites", [])),
            )
        )

    # Flush skills first so Question foreign keys resolve cleanly.
    db.flush()

    for question in QUESTIONS:
        q_type = "followup" if "followup" in question["id"] else "diagnostic"
        db.merge(
            Question(
                id=question["id"],
                skill_id=question["topic_id"],
                prompt=question["prompt"],
                options=list(question["options"]),
                concept_tested=question["concept_tested"],
                difficulty=question["difficulty"],
                question_type=q_type,
            )
        )

    db.commit()
    return {"skills_seeded": len(TOPICS), "questions_seeded": len(QUESTIONS)}


if __name__ == "__main__":
    session = SessionLocal()
    try:
        summary = seed_curriculum(session)
        print(f"Curriculum seeded successfully: {summary}")
    finally:
        session.close()
