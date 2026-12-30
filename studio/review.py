from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Path, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy import text
from sqlalchemy.orm import Session

from studio.posts import StoredVariant, Variant, validate_text
from studio.slots import has_active_slot

router = APIRouter(prefix="/variants", tags=["Review"])
VariantId = Annotated[int, Path(ge=-(2**63), lt=2**63)]


class EditVariant(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str


@router.patch("/{id}")
def edit_variant(id: VariantId, body: EditVariant, request: Request) -> StoredVariant:
    return _review(request, id, "edit", body.text)


@router.post("/{id}/approve")
def approve_variant(id: VariantId, request: Request, revision: int | None = None) -> StoredVariant:
    return _review(request, id, "approve", revision=revision)


@router.post("/{id}/reject")
def reject_variant(id: VariantId, request: Request, revision: int | None = None) -> StoredVariant:
    return _review(request, id, "reject", revision=revision)


@router.post("/{id}/reopen")
def reopen_variant(id: VariantId, request: Request) -> StoredVariant:
    return _review(request, id, "reopen")


def _review(
    request: Request,
    variant_id: int,
    action: Literal["edit", "approve", "reject", "reopen"],
    candidate: str = "",
    revision: int | None = None,
) -> StoredVariant:
    with Session(request.app.state.engine) as session, session.begin():
        # Lock before reading so competing SQLite writers cannot both act on one draft.
        session.execute(text("BEGIN IMMEDIATE"))
        variant = session.get(Variant, variant_id)
        if variant is None:
            raise HTTPException(404, "Variant not found")
        if action in ("edit", "reopen") and has_active_slot(session, variant_id):
            raise HTTPException(409, "An active slot locks this variant")

        if action == "edit":
            if variant.status == "published":
                raise HTTPException(409, "Reopen a published variant before editing it")
            updated = validate_text(variant.platform, candidate)
            if updated != variant.text:
                variant.text = updated
                variant.revision += 1
                variant.status = "draft"
        elif action == "reopen":
            if variant.status != "published":
                raise HTTPException(409, "Only a published variant can be reopened")
            variant.revision += 1
            variant.status = "draft"
        else:
            decision = "approved" if action == "approve" else "rejected"
            if variant.status != "draft":
                raise HTTPException(409, f"Only a draft can be {decision}")
            if revision is not None and revision != variant.revision:
                raise HTTPException(409, "Revision changed. Review the current text first")
            variant.status = decision
        return StoredVariant.model_validate(variant)
