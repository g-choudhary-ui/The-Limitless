import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.rag import DocumentChunk, StudyMaterial


def create_material(db: Session, material: StudyMaterial) -> StudyMaterial:
    db.add(material)
    db.flush()
    return material


def create_chunks(db: Session, chunks: list[DocumentChunk]) -> list[DocumentChunk]:
    db.add_all(chunks)
    db.flush()
    return chunks


def list_materials(db: Session, user_id: uuid.UUID) -> list[StudyMaterial]:
    stmt = (
        select(StudyMaterial)
        .where(StudyMaterial.user_id == user_id)
        .order_by(StudyMaterial.created_at.desc())
    )
    return list(db.scalars(stmt).all())


def get_material_for_user(
    db: Session,
    user_id: uuid.UUID,
    material_id: uuid.UUID,
) -> StudyMaterial | None:
    stmt = select(StudyMaterial).where(
        StudyMaterial.id == material_id,
        StudyMaterial.user_id == user_id,
    )
    return db.scalars(stmt).first()


def list_chunk_ids_for_material(
    db: Session,
    user_id: uuid.UUID,
    material_id: uuid.UUID,
) -> list[str]:
    stmt = select(DocumentChunk.id).where(
        DocumentChunk.user_id == user_id,
        DocumentChunk.material_id == material_id,
    )
    return [str(cid) for cid in db.scalars(stmt).all()]


def get_chunks_by_ids(
    db: Session,
    user_id: uuid.UUID,
    chunk_ids: list[uuid.UUID],
) -> list[tuple[DocumentChunk, StudyMaterial]]:
    if not chunk_ids:
        return []

    stmt = (
        select(DocumentChunk, StudyMaterial)
        .join(StudyMaterial, DocumentChunk.material_id == StudyMaterial.id)
        .where(
            DocumentChunk.user_id == user_id,
            StudyMaterial.user_id == user_id,
            DocumentChunk.id.in_(chunk_ids),
        )
    )
    return [(chunk, material) for chunk, material in db.execute(stmt).all()]
