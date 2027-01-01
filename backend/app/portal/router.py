"""All routes of the front end.

Only /auth works without approval. Add every other route to one of the two lower routers,
then the access check can't be forgotten.
"""

from fastapi import APIRouter, Depends

from app.portal import (
    admin,
    auth,
    case_detail,
    case_list,
    documents,
    freezes,
    messages,
    money,
    runs,
)
from app.portal.access import admin_only, same_site_only, with_access

for_admins = APIRouter(dependencies=[Depends(admin_only)])
for_admins.include_router(admin.router)

for_approved = APIRouter(dependencies=[Depends(with_access)])
for part in (runs, case_list, case_detail, money, freezes, messages, documents):
    for_approved.include_router(part.router)

router = APIRouter(dependencies=[Depends(same_site_only)])
router.include_router(auth.router)
router.include_router(for_admins)
router.include_router(for_approved)
