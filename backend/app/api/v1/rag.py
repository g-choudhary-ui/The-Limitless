from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from sqlalchemy.orm import Session

from app.api.deps import (
    get_current_user,
    get_optional_llm_client,
    get_rag_embedder,
    get_vector_manager,
)
from app.db.session import get_db
from app.llm.base import StructuredLLMClient
from app.models.user import User
from app.rag.embeddings import EmbeddingProvider
from app.rag.pipeline import UserVectorIndexManager, ask_question, ingest_material
from app.repositories import rag_repo
from app.schemas.rag import RagAskAPIOut, RagAskRequest, StudyMaterialOut

MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB
ALLOWED_EXTENSIONS = {".pdf", ".md", ".txt"}
EXTENSION_TO_CONTENT_TYPE = {
    ".pdf": "application/pdf",
    ".md": "text/markdown",
    ".txt": "text/plain",
}

router = APIRouter(prefix="/rag", tags=["RAG Study Materials"])


@router.post(
    "/materials/upload",
    status_code=status.HTTP_201_CREATED,
    response_model=StudyMaterialOut,
)
async def upload_study_material(
    file: UploadFile = File(...),
    skill_id: str | None = Form(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    embedder: EmbeddingProvider = Depends(get_rag_embedder),
    vector_manager: UserVectorIndexManager = Depends(get_vector_manager),
):
    filename = (file.filename or "").strip()
    ext = Path(filename).suffix.lower()
    if not filename or ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported file type '{ext}'. Allowed extensions: .pdf, .md, .txt",
        )

    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is empty.",
        )
    if len(raw_bytes) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="Uploaded file exceeds the 10 MB limit.",
        )

    content_type = EXTENSION_TO_CONTENT_TYPE[ext]
    cleaned_skill_id = skill_id.strip() if skill_id and skill_id.strip() else None

    return ingest_material(
        db,
        current_user.id,
        filename=filename,
        content_type=content_type,
        raw_bytes_or_text=raw_bytes,
        embedder=embedder,
        vector_manager=vector_manager,
        skill_id=cleaned_skill_id,
    )


@router.get("/materials", response_model=list[StudyMaterialOut])
def list_my_materials(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return rag_repo.list_materials(db, current_user.id)


@router.post("/ask", response_model=RagAskAPIOut)
def ask_study_materials(
    payload: RagAskRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    embedder: EmbeddingProvider = Depends(get_rag_embedder),
    vector_manager: UserVectorIndexManager = Depends(get_vector_manager),
    llm_client: StructuredLLMClient | None = Depends(get_optional_llm_client),
) -> RagAskAPIOut:
    return ask_question(
        db,
        current_user.id,
        question=payload.question,
        embedder=embedder,
        vector_manager=vector_manager,
        llm_client=llm_client,
        top_k=payload.top_k,
        min_score=payload.min_score,
        material_id=payload.material_id,
    )
