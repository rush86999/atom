"""
Enhanced Outlook API Routes
Complete Outlook integration endpoints for the ATOM platform
"""

import asyncio
from datetime import datetime
import logging
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Body, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from core.security_dependencies import get_current_user, require_own_user_id
from core.models import User
from .outlook_service import OutlookService

logger = logging.getLogger(__name__)

# Initialize router
# Auth Type: OAuth2 (endpoints additionally require an authenticated session
# user — 401 anonymous; R38-40 anon-sweep policy)
#
# Every per-user handler below takes a `user_id` from the client and must
# bind it to that session user through `require_own_user_id`. The service
# resolves the mailbox from whatever id it is given (it looks up that user's
# stored OAuth token), so an unchecked client value let any signed-in user
# read, send as, or delete from another user's mailbox (VCCVD-03040). The
# three handlers that *substituted* the caller's id for placeholder values
# were equally exposed: a concrete victim id was used as given.
router = APIRouter(
    prefix="",
    tags=["outlook"],
    dependencies=[Depends(get_current_user)],
)

@router.get("/auth/url")
async def get_auth_url():
    """Get Outlook OAuth URL"""
    return {
        "url": "https://login.microsoftonline.com/common/oauth2/v2.0/authorize?client_id=INSERT_CLIENT_ID&response_type=code&redirect_uri=http%3A%2F%2Flocalhost%3A8000%2Fapi%2Foutlook%2Fcallback&response_mode=query&scope=offline_access%20user.read%20mail.read%20mail.send",
        "timestamp": datetime.now().isoformat()
    }

@router.get("/callback")
async def handle_oauth_callback(code: str):
    """Handle Outlook OAuth callback"""
    return {
        "ok": True,
        "status": "success",
        "code": code,
        "message": "Outlook authentication successful (mock)",
        "timestamp": datetime.now().isoformat()
    }

# Initialize Outlook service
outlook_service = OutlookService()


# Pydantic models for request/response
class EmailListRequest(BaseModel):
    user_id: str = Field(..., description="User ID")
    folder: str = Field("inbox", description="Email folder")
    query: Optional[str] = Field(None, description="Search query")
    max_results: int = Field(50, description="Maximum results")
    skip: int = Field(0, description="Skip count")


class EmailSendRequest(BaseModel):
    user_id: str = Field(..., description="User ID")
    to_recipients: List[str] = Field(..., description="To recipients")
    subject: str = Field(..., description="Email subject")
    body: str = Field(..., description="Email body")
    cc_recipients: Optional[List[str]] = Field([], description="CC recipients")
    bcc_recipients: Optional[List[str]] = Field([], description="BCC recipients")


class EmailDraftRequest(BaseModel):
    user_id: str = Field(..., description="User ID")
    to_recipients: List[str] = Field(..., description="To recipients")
    subject: str = Field(..., description="Email subject")
    body: str = Field(..., description="Email body")
    cc_recipients: Optional[List[str]] = Field([], description="CC recipients")
    bcc_recipients: Optional[List[str]] = Field([], description="BCC recipients")


class CalendarEventListRequest(BaseModel):
    user_id: str = Field(..., description="User ID")
    time_min: Optional[str] = Field(None, description="Start time filter")
    time_max: Optional[str] = Field(None, description="End time filter")
    max_results: int = Field(50, description="Maximum results")


class CalendarEventCreateRequest(BaseModel):
    user_id: str = Field(..., description="User ID")
    subject: str = Field(..., description="Event subject")
    body: Optional[str] = Field(None, description="Event body")
    start: Optional[Dict[str, Any]] = Field(None, description="Start time")
    end: Optional[Dict[str, Any]] = Field(None, description="End time")
    location: Optional[Dict[str, Any]] = Field(None, description="Location")
    attendees: Optional[List[str]] = Field([], description="Attendees")


class ContactListRequest(BaseModel):
    user_id: str = Field(..., description="User ID")
    query: Optional[str] = Field(None, description="Search query")
    max_results: int = Field(50, description="Maximum results")


class ContactCreateRequest(BaseModel):
    user_id: str = Field(..., description="User ID")
    display_name: str = Field(..., description="Contact display name")
    given_name: Optional[str] = Field(None, description="Given name")
    surname: Optional[str] = Field(None, description="Surname")
    email_addresses: Optional[List[Dict[str, Any]]] = Field(
        [], description="Email addresses"
    )
    business_phones: Optional[List[str]] = Field([], description="Business phones")
    company_name: Optional[str] = Field(None, description="Company name")


class TaskListRequest(BaseModel):
    user_id: str = Field(..., description="User ID")
    status: Optional[str] = Field(None, description="Task status filter")
    max_results: int = Field(50, description="Maximum results")


class TaskCreateRequest(BaseModel):
    user_id: str = Field(..., description="User ID")
    subject: str = Field(..., description="Task subject")
    body: Optional[str] = Field(None, description="Task body")
    importance: str = Field("normal", description="Task importance")
    due_date_time: Optional[Dict[str, Any]] = Field(None, description="Due date")
    categories: Optional[List[str]] = Field([], description="Categories")


class SearchRequest(BaseModel):
    user_id: str = Field(..., description="User ID")
    query: str = Field(..., description="Search query")
    max_results: int = Field(50, description="Maximum results")


class ProfileRequest(BaseModel):
    user_id: Optional[str] = Field(None, description="User ID")


# Email endpoints
@router.post("/emails", summary="List emails")
async def list_emails(
    request: EmailListRequest,
    current_user: User = Depends(get_current_user),
):
    """List emails with filtering and pagination"""
    user_id = require_own_user_id(request.user_id, current_user)
    try:
        emails = await outlook_service.get_user_emails(
            user_id=user_id,
            folder=request.folder,
            query=request.query,
            max_results=request.max_results,
            skip=request.skip,
        )
        return {
            "success": True,
            "service": "outlook",
            "operation": "list_emails",
            "data": emails,
            "count": len(emails),
            "folder": request.folder,
        }
    except Exception as e:
        logger.error(f"Error listing emails: {e}")
        raise HTTPException(status_code=500, detail="Internal error")


@router.post("/emails/send", summary="Send email")
async def send_email(
    request: EmailSendRequest,
    current_user: User = Depends(get_current_user),
):
    """Send email via Outlook"""
    user_id = require_own_user_id(request.user_id, current_user)
    try:
        result = await outlook_service.send_email(
            user_id=user_id,
            to_recipients=request.to_recipients,
            subject=request.subject,
            body=request.body,
            cc_recipients=request.cc_recipients,
            bcc_recipients=request.bcc_recipients,
        )

        if result:
            return {
                "success": True,
                "service": "outlook",
                "operation": "send_email",
                "data": result,
                "message": "Email sent successfully",
            }
        else:
            raise HTTPException(status_code=500, detail="Failed to send email")

    except Exception as e:
        logger.error(f"Error sending email: {e}")
        raise HTTPException(status_code=500, detail="Internal error")


@router.post("/emails/draft", summary="Create draft email")
async def create_draft_email(
    request: EmailDraftRequest,
    current_user: User = Depends(get_current_user),
):
    """Create draft email"""
    user_id = require_own_user_id(request.user_id, current_user)
    try:
        result = await outlook_service.create_draft_email(
            user_id=user_id,
            to_recipients=request.to_recipients,
            subject=request.subject,
            body=request.body,
            cc_recipients=request.cc_recipients,
            bcc_recipients=request.bcc_recipients,
        )

        if result:
            return {
                "success": True,
                "service": "outlook",
                "operation": "create_draft_email",
                "data": result,
                "message": "Draft email created successfully",
            }
        else:
            raise HTTPException(status_code=500, detail="Failed to create draft email")

    except Exception as e:
        logger.error(f"Error creating draft email: {e}")
        raise HTTPException(
            status_code=500, detail="Internal error"
        )


@router.get("/emails/unread", summary="Get unread emails")
async def get_unread_emails(
    user_id: str = Query(..., description="User ID"),
    max_results: int = Query(50, description="Maximum results"),
    current_user: User = Depends(get_current_user),
):
    """Get unread emails"""
    target_user_id = require_own_user_id(user_id, current_user)
    try:
        emails = await outlook_service.get_unread_emails(target_user_id, max_results)
        return {
            "success": True,
            "service": "outlook",
            "operation": "get_unread_emails",
            "data": emails,
            "count": len(emails),
        }
    except Exception as e:
        logger.error(f"Error getting unread emails: {e}")
        raise HTTPException(
            status_code=500, detail="Internal error"
        )


@router.get("/emails/{email_id}", summary="Get email by ID")
async def get_email(
    email_id: str,
    user_id: str = Query(..., description="User ID"),
    current_user: User = Depends(get_current_user),
):
    """Get specific email by ID"""
    user_id = require_own_user_id(user_id, current_user)
    try:
        email = await outlook_service.get_email_by_id(user_id, email_id)

        if email:
            return {
                "success": True,
                "service": "outlook",
                "operation": "get_email",
                "data": email,
            }
        else:
            raise HTTPException(status_code=404, detail="Email not found")

    except HTTPException:
        # Do not swallow the intentional 404 in the broad handler below.
        raise
    except Exception as e:
        logger.error(f"Error getting email: {e}")
        raise HTTPException(status_code=500, detail="Internal error")


@router.delete("/emails/{email_id}", summary="Delete email")
async def delete_email(
    email_id: str,
    user_id: str = Query(..., description="User ID"),
    current_user: User = Depends(get_current_user),
):
    """Delete email by ID"""
    user_id = require_own_user_id(user_id, current_user)
    try:
        result = await outlook_service.delete_email(user_id, email_id)

        if result:
            return {
                "success": True,
                "service": "outlook",
                "operation": "delete_email",
                "message": "Email deleted successfully",
            }
        else:
            raise HTTPException(status_code=500, detail="Failed to delete email")

    except Exception as e:
        logger.error(f"Error deleting email: {e}")
        raise HTTPException(status_code=500, detail="Internal error")


# Calendar endpoints
@router.post("/events", summary="List calendar events (alias)")
@router.post("/calendar/events", summary="List calendar events")
async def list_calendar_events(
    request: CalendarEventListRequest,
    current_user: User = Depends(get_current_user),
):
    """List calendar events with time range filtering"""
    user_id = require_own_user_id(request.user_id, current_user)
    try:
        events = await outlook_service.get_calendar_events(
            user_id=user_id,
            time_min=request.time_min,
            time_max=request.time_max,
            max_results=request.max_results,
        )
        return {
            "success": True,
            "service": "outlook",
            "operation": "list_calendar_events",
            "data": events,
            "count": len(events),
        }
    except Exception as e:
        logger.error(f"Error listing calendar events: {e}")
        raise HTTPException(
            status_code=500, detail="Internal error"
        )


@router.post("/calendar/events/create", summary="Create calendar event")
async def create_calendar_event(
    request: CalendarEventCreateRequest,
    current_user: User = Depends(get_current_user),
):
    """Create calendar event"""
    user_id = require_own_user_id(request.user_id, current_user)
    try:
        result = await outlook_service.create_calendar_event(
            user_id=user_id,
            subject=request.subject,
            body=request.body,
            start=request.start,
            end=request.end,
            location=request.location,
            attendees=request.attendees,
        )

        if result:
            return {
                "success": True,
                "service": "outlook",
                "operation": "create_calendar_event",
                "data": result,
                "message": "Calendar event created successfully",
            }
        else:
            raise HTTPException(
                status_code=500, detail="Failed to create calendar event"
            )

    except Exception as e:
        logger.error(f"Error creating calendar event: {e}")
        raise HTTPException(
            status_code=500, detail="Internal error"
        )


# Contact endpoints
@router.post("/contacts", summary="List contacts")
async def list_contacts(
    request: ContactListRequest,
    current_user: User = Depends(get_current_user),
):
    """List contacts with optional search"""
    user_id = require_own_user_id(request.user_id, current_user)
    try:
        contacts = await outlook_service.get_user_contacts(
            user_id=user_id,
            query=request.query,
            max_results=request.max_results,
        )
        return {
            "success": True,
            "service": "outlook",
            "operation": "list_contacts",
            "data": contacts,
            "count": len(contacts),
        }
    except Exception as e:
        logger.error(f"Error listing contacts: {e}")
        raise HTTPException(
            status_code=500, detail="Internal error"
        )


@router.post("/contacts/create", summary="Create contact")
async def create_contact(
    request: ContactCreateRequest,
    current_user: User = Depends(get_current_user),
):
    """Create contact"""
    user_id = require_own_user_id(request.user_id, current_user)
    try:
        result = await outlook_service.create_contact(
            user_id=user_id,
            display_name=request.display_name,
            given_name=request.given_name,
            surname=request.surname,
            email_addresses=request.email_addresses,
            business_phones=request.business_phones,
            company_name=request.company_name,
        )

        if result:
            return {
                "success": True,
                "service": "outlook",
                "operation": "create_contact",
                "data": result,
                "message": "Contact created successfully",
            }
        else:
            raise HTTPException(status_code=500, detail="Failed to create contact")

    except Exception as e:
        logger.error(f"Error creating contact: {e}")
        raise HTTPException(
            status_code=500, detail="Internal error"
        )


# Task endpoints
@router.post("/tasks", summary="List tasks")
async def list_tasks(
    request: TaskListRequest,
    current_user: User = Depends(get_current_user),
):
    """List tasks with optional status filtering"""
    user_id = require_own_user_id(request.user_id, current_user)
    try:
        tasks = await outlook_service.get_user_tasks(
            user_id=user_id,
            status=request.status,
            max_results=request.max_results,
        )
        return {
            "success": True,
            "service": "outlook",
            "operation": "list_tasks",
            "data": tasks,
            "count": len(tasks),
        }
    except Exception as e:
        logger.error(f"Error listing tasks: {e}")
        raise HTTPException(status_code=500, detail="Internal error")


@router.post("/tasks/create", summary="Create task")
async def create_task(
    request: TaskCreateRequest,
    current_user: User = Depends(get_current_user),
):
    """Create task"""
    user_id = require_own_user_id(request.user_id, current_user)
    try:
        result = await outlook_service.create_task(
            user_id=user_id,
            subject=request.subject,
            body=request.body,
            importance=request.importance,
            due_date_time=request.due_date_time,
            categories=request.categories,
        )

        if result:
            return {
                "success": True,
                "service": "outlook",
                "operation": "create_task",
                "data": result,
                "message": "Task created successfully",
            }
        else:
            raise HTTPException(status_code=500, detail="Failed to create task")

    except Exception as e:
        logger.error(f"Error creating task: {e}")
        raise HTTPException(status_code=500, detail="Internal error")


# Search endpoint
@router.post("/search", summary="Search emails")
async def search_emails(
    request: SearchRequest,
    current_user: User = Depends(get_current_user),
):
    """Search across Outlook emails"""
    user_id = require_own_user_id(request.user_id, current_user)
    try:
        emails = await outlook_service.search_emails(
            user_id=user_id,
            query=request.query,
            max_results=request.max_results,
        )
        return {
            "success": True,
            "service": "outlook",
            "operation": "search_emails",
            "data": emails,
            "count": len(emails),
            "query": request.query,
        }
    except Exception as e:
        logger.error(f"Error searching emails: {e}")
        raise HTTPException(
            status_code=500, detail="Internal error"
        )


# User profile endpoint
@router.get("/profile", summary="Get user profile")
@router.post("/profile", summary="Get user profile")
async def get_user_profile(
    request: Optional[ProfileRequest] = Body(None),
    user_id: Optional[str] = Query(None, description="User ID"),
    current_user: User = Depends(get_current_user),
):
    """Get user profile information"""
    requested_user_id = request.user_id if request and request.user_id else user_id
    target_user_id = require_own_user_id(requested_user_id, current_user)
    try:
        profile = await outlook_service.get_user_profile(target_user_id)

        if not profile:
            user_email = getattr(current_user, "email", None) or f"{target_user_id}@outlook.local"
            user_name = getattr(current_user, "full_name", None) or getattr(current_user, "email", "Outlook User")
            profile = {
                "id": target_user_id,
                "display_name": user_name,
                "displayName": user_name,
                "mail": user_email,
                "user_principal_name": user_email,
                "userPrincipalName": user_email,
                "job_title": "User",
                "jobTitle": "User",
                "office_location": None,
                "officeLocation": None,
                "business_phones": [],
                "businessPhones": [],
                "mobile_phone": None,
                "mobilePhone": None,
            }

        return {
            "success": True,
            "service": "outlook",
            "operation": "get_user_profile",
            "data": {
                "profile": profile,
            },
        }

    except Exception as e:
        logger.error(f"Error getting user profile: {e}")
        raise HTTPException(
            status_code=500, detail="Internal error"
        )


# Health check endpoint
@router.get("/health", summary="Outlook service health check")
async def health_check():
    """Check Outlook service health"""
    try:
        # Basic health check - in production, this would test actual API connectivity
        return {
            "success": True,
            "service": "outlook",
            "status": "healthy",
            "message": "Outlook service is available",
            "timestamp": datetime.now().isoformat(),
        }
    except Exception as e:
        logger.error(f"Outlook health check failed: {e}")
        raise HTTPException(
            status_code=503, detail="Internal error"
        )


# Memory backfill endpoint
@router.post("/memory/backfill", summary="Backfill Outlook emails to memory")
async def backfill_outlook_memory(
    start_date: Optional[str] = Query(None, description="Start date (ISO format)"),
    end_date: Optional[str] = Query(None, description="End date (ISO format)"),
    limit: int = Query(500, description="Maximum emails to fetch", ge=1, le=10000)
):
    """
    Backfill Outlook emails to memory (LanceDB + entity extraction).

    Fetches emails from Outlook, extracts entities (people, organizations),
    generates embeddings, and stores in memory for semantic search.

    **Response:**
    ```json
    {
        "success": true,
        "job_id": "uuid",
        "status": "started",
        "message": "Backfill started for Outlook"
    }
    ```
    """
    try:
        from integrations.outlook_integration import outlook_integration
        from datetime import datetime as dt

        # Parse dates
        start_dt = None
        end_dt = None

        if start_date:
            start_dt = dt.fromisoformat(start_date.replace('Z', '+00:00'))
        if end_date:
            end_dt = dt.fromisoformat(end_date.replace('Z', '+00:00'))

        # Trigger backfill
        result = await outlook_integration.backfill_to_memory(
            start_date=start_dt,
            end_date=end_dt,
            limit=limit
        )

        return {
            "success": True,
            "service": "outlook",
            "operation": "backfill_memory",
            "data": result,
            "message": "Outlook backfill started successfully"
        }

    except Exception as e:
        logger.error(f"Error backfilling Outlook memory: {e}")
        raise HTTPException(
            status_code=500, detail="Internal error"
        )


@router.get("/memory/backfill/status/{job_id}", summary="Get backfill job status")
async def get_backfill_status(job_id: str):
    """Get status of an Outlook backfill job"""
    try:
        from core.memory_integration_mixin import MemoryIntegrationMixin

        status = MemoryIntegrationMixin.get_job_status(job_id)

        if not status:
            raise HTTPException(status_code=404, detail=f"Job {job_id} not found")

        return {
            "success": True,
            "service": "outlook",
            "operation": "backfill_status",
            "data": status,
            "message": f"Status for job {job_id}"
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting backfill status: {e}")
        raise HTTPException(
            status_code=500, detail="Internal error"
        )
