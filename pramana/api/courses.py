"""``/courses`` — minimal course creation.

Only the create route exists so far: ``content_draft.course_id`` is NOT NULL,
so a fresh deployment needs a way to create a course before any quiz can be
ingested. The remaining ``/courses`` operations in the OpenAPI document
(list/get/update/archive) stay deferred.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, status

from pramana.api.dependencies import CourseService, get_course_service, require_roles
from pramana.api.schemas import CourseCreate, CourseOut
from pramana.db.models.identity import RoleName

router = APIRouter(prefix="/courses", tags=["Courses"])

Service = Annotated[CourseService, Depends(get_course_service)]

_AUTHORING = require_roles(RoleName.CONTENT_AUTHOR, RoleName.COMPLIANCE_ADMIN)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=CourseOut,
    summary="Create a course",
    dependencies=[Depends(_AUTHORING)],
)
async def create_course(body: CourseCreate, service: Service) -> CourseOut:
    return CourseOut.of(await service.create_course(body.model_dump()))
