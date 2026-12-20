from collections.abc import Iterator, Sequence
import threading
from typing import Any
import uuid

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import (
    BaseCheckpointSaver,
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
    SerializerProtocol,
    WRITES_IDX_MAP,
    get_checkpoint_id,
    get_checkpoint_metadata,
)
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.langgraph_checkpoint import LangGraphCheckpoint, LangGraphWrite


class SqlAlchemyCheckpointSaver(BaseCheckpointSaver[str]):
    """Multi-tenant PostgreSQL LangGraph checkpointer delegating commit() to the caller."""

    def __init__(
        self,
        db: Session,
        user_id: uuid.UUID,
        *,
        serde: SerializerProtocol | None = None,
    ) -> None:
        super().__init__(serde=serde)
        self.db = db
        self.user_id = user_id
        self._lock = threading.RLock()

    def _load_pending_writes(
        self,
        thread_id: str,
        checkpoint_ns: str,
        checkpoint_id: str,
    ) -> list[tuple[str, str, Any]]:
        stmt = (
            select(LangGraphWrite)
            .where(
                LangGraphWrite.user_id == self.user_id,
                LangGraphWrite.thread_id == thread_id,
                LangGraphWrite.checkpoint_ns == checkpoint_ns,
                LangGraphWrite.checkpoint_id == checkpoint_id,
            )
            .order_by(LangGraphWrite.idx.asc())
        )
        write_rows = self.db.scalars(stmt).all()
        return [
            (
                row.task_id,
                row.channel,
                self.serde.loads_typed((row.value_type, row.value_blob)),
            )
            for row in write_rows
        ]

    def _row_to_tuple(self, row: LangGraphCheckpoint) -> CheckpointTuple:
        checkpoint: Checkpoint = self.serde.loads_typed(
            (row.checkpoint_type, row.checkpoint_blob)
        )
        metadata: CheckpointMetadata = self.serde.loads_typed(
            (row.metadata_type, row.metadata_blob)
        )
        parent_config: RunnableConfig | None = (
            {
                "configurable": {
                    "thread_id": row.thread_id,
                    "checkpoint_ns": row.checkpoint_ns,
                    "checkpoint_id": row.parent_checkpoint_id,
                }
            }
            if row.parent_checkpoint_id
            else None
        )
        pending_writes = self._load_pending_writes(
            row.thread_id, row.checkpoint_ns, row.checkpoint_id
        )
        return CheckpointTuple(
            config={
                "configurable": {
                    "thread_id": row.thread_id,
                    "checkpoint_ns": row.checkpoint_ns,
                    "checkpoint_id": row.checkpoint_id,
                }
            },
            checkpoint=checkpoint,
            metadata=metadata,
            parent_config=parent_config,
            pending_writes=pending_writes,
        )

    def get_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        configurable = config.get("configurable", {})
        thread_id = str(configurable["thread_id"])
        checkpoint_ns = str(configurable.get("checkpoint_ns", ""))
        checkpoint_id = get_checkpoint_id(config)

        stmt = select(LangGraphCheckpoint).where(
            LangGraphCheckpoint.user_id == self.user_id,
            LangGraphCheckpoint.thread_id == thread_id,
            LangGraphCheckpoint.checkpoint_ns == checkpoint_ns,
        )
        if checkpoint_id:
            stmt = stmt.where(LangGraphCheckpoint.checkpoint_id == checkpoint_id)
        else:
            stmt = stmt.order_by(LangGraphCheckpoint.checkpoint_id.desc()).limit(1)

        with self._lock:
            row = self.db.scalars(stmt).first()
            if row is None:
                return None
            return self._row_to_tuple(row)

    def put(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        del new_versions
        configurable = config.get("configurable", {})
        thread_id = str(configurable["thread_id"])
        checkpoint_ns = str(configurable.get("checkpoint_ns", ""))
        parent_checkpoint_id = configurable.get("checkpoint_id")

        ckpt_type, ckpt_blob = self.serde.dumps_typed(checkpoint)
        meta_type, meta_blob = self.serde.dumps_typed(
            get_checkpoint_metadata(config, metadata)
        )

        row = LangGraphCheckpoint(
            thread_id=thread_id,
            checkpoint_ns=checkpoint_ns,
            checkpoint_id=checkpoint["id"],
            user_id=self.user_id,
            parent_checkpoint_id=parent_checkpoint_id,
            checkpoint_type=ckpt_type,
            checkpoint_blob=ckpt_blob,
            metadata_type=meta_type,
            metadata_blob=meta_blob,
        )
        with self._lock:
            self.db.merge(row)
            self.db.flush()

        return {
            "configurable": {
                "thread_id": thread_id,
                "checkpoint_ns": checkpoint_ns,
                "checkpoint_id": checkpoint["id"],
            }
        }

    def put_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        configurable = config.get("configurable", {})
        thread_id = str(configurable["thread_id"])
        checkpoint_ns = str(configurable.get("checkpoint_ns", ""))
        checkpoint_id = str(configurable["checkpoint_id"])

        with self._lock:
            for idx, (channel, value) in enumerate(writes):
                write_idx = WRITES_IDX_MAP.get(channel, idx)
                val_type, val_blob = self.serde.dumps_typed(value)
                write_row = LangGraphWrite(
                    thread_id=thread_id,
                    checkpoint_ns=checkpoint_ns,
                    checkpoint_id=checkpoint_id,
                    task_id=task_id,
                    idx=write_idx,
                    user_id=self.user_id,
                    channel=channel,
                    value_type=val_type,
                    value_blob=val_blob,
                    task_path=task_path,
                )
                self.db.merge(write_row)
            self.db.flush()

    def list(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> Iterator[CheckpointTuple]:
        stmt = select(LangGraphCheckpoint).where(
            LangGraphCheckpoint.user_id == self.user_id
        )
        if config is not None:
            configurable = config.get("configurable", {})
            if "thread_id" in configurable:
                stmt = stmt.where(
                    LangGraphCheckpoint.thread_id == str(configurable["thread_id"])
                )
            if "checkpoint_ns" in configurable:
                stmt = stmt.where(
                    LangGraphCheckpoint.checkpoint_ns
                    == str(configurable["checkpoint_ns"])
                )

        if before is not None:
            before_id = get_checkpoint_id(before)
            if before_id:
                stmt = stmt.where(LangGraphCheckpoint.checkpoint_id < before_id)

        stmt = stmt.order_by(LangGraphCheckpoint.checkpoint_id.desc())
        with self._lock:
            rows = self.db.scalars(stmt).all()
            tuples = [self._row_to_tuple(row) for row in rows]

        emitted = 0
        for tup in tuples:
            if filter:
                meta = tup.metadata or {}
                if not all(meta.get(k) == v for k, v in filter.items()):
                    continue
            yield tup
            emitted += 1
            if limit is not None and emitted >= limit:
                break
