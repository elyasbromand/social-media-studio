import asyncio
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Request
from pydantic import BaseModel
from sqlalchemy import ForeignKey, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Mapped, Session, mapped_column

from studio.db import Base
from studio.publishers.base import Delivery, Receipt

router = APIRouter(tags=["Previews"])


class MockPost(Base):
    __tablename__ = "mock_posts"

    id: Mapped[int] = mapped_column(primary_key=True)
    slot_id: Mapped[int] = mapped_column(ForeignKey("slots.id"), unique=True)
    random_id: Mapped[int] = mapped_column(unique=True)
    payload: Mapped[str]


class Preview(BaseModel):
    id: int
    delivery: Delivery


class LocalPublisher:
    name: str

    def __init__(self, engine: Engine):
        self.engine = engine

    @staticmethod
    def lookup_receipt(session: Session, delivery: Delivery) -> Receipt | None:
        post = session.scalar(select(MockPost).where(
            MockPost.slot_id == delivery.slot_id, MockPost.random_id == delivery.random_id,
        ))
        if post is None or post.payload != delivery.payload():
            return None
        return Receipt(post.id, f"/previews/{post.id}")

    async def publish(self, delivery: Delivery) -> Receipt:
        if delivery.publisher != self.name or delivery.destination != f"local:{self.name}":
            raise ValueError("Delivery does not match this local publisher")
        return await asyncio.to_thread(
            self._store, delivery.slot_id, delivery.random_id, delivery.payload()
        )

    def _store(self, slot_id: int, random_id: int, payload: str) -> Receipt:
        from studio.slots import Slot

        with Session(self.engine) as session, session.begin():
            slot = session.get(Slot, slot_id)
            if slot is None or Delivery.model_validate(slot).payload() != payload:
                raise ValueError("Delivery does not match the booked slot")
            session.execute(
                insert(MockPost)
                .values(slot_id=slot_id, random_id=random_id, payload=payload)
                .on_conflict_do_nothing()
            )
            post = session.scalar(select(MockPost).where(MockPost.random_id == random_id))
            if post is None or post.payload != payload:
                raise ValueError("Preview key already belongs to a different delivery")
            return Receipt(id=post.id, url=f"/previews/{post.id}")


@router.get("/previews/{id}")
def read_preview(id: Annotated[int, Path(ge=1, lt=2**63)], request: Request) -> Preview:
    with Session(request.app.state.engine) as session:
        post = session.get(MockPost, id)
        if post is None:
            raise HTTPException(404, "Preview not found")
        return Preview(id=post.id, delivery=Delivery.model_validate_json(post.payload))
