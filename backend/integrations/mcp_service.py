import logging
import json
import asyncio
from core.asyncio_compat import get_event_loop, iscoroutinefunction
import inspect
import re
from typing import Dict, Any, List, Optional
from datetime import datetime, timezone
import os
import httpx
from .mcp_converter import MCPToolConverter
from tools.registry import get_tool_registry

from core.database import SessionLocal
from core.byok_endpoints import get_byok_manager
from core.integration_service import IntegrationService
from core.operator.legacy_bridge import LEGACY_BROWSER_TOOL_NAMES

logger = logging.getLogger(__name__)

# Presentation producers whose CanvasAudit row must bind to the exact trusted
# dispatch identity (operation + scope), never a model-authored argument.
_CANVAS_PRESENTATION_TOOLS = frozenset({
    "present_chart",
    "present_markdown",
    "present_form",
    "update_canvas",
})
_SERVER_SCOPE_KEYS = (
    "user_id", "tenant_id", "workspace_id",
    "session_id", "operation_id", "agent_id",
)


# --- Agent-facing read shape (gap #1/#2 of the 2026-09 data-access audit) ---
#
# The audit's sharpest finding: no agent-facing tool schema carried a cursor
# parameter, so at 100K records the agent could not ask for page two even in
# principle — and, seeing `status: success`, answered from page one as if it
# were the whole record set. Two more knobs belong on the same surface:
# `limit` (page size) and `fields` (projection — the dominant token waste on
# wide CRM objects).
#
# Declared ONCE here and injected into every read-shaped local tool, so a new
# read tool inherits the contract instead of re-spelling it (and drifting).

_READ_SHAPE_PARAMS: Dict[str, str] = {
    "limit": "integer (optional) — max records in this page (default 25, max 200)",
    "page_token": (
        "string (optional) — OPAQUE cursor copied verbatim from a previous "
        "call's page.next_page_token; pass it to fetch the NEXT page"
    ),
    "fields": (
        "array of string (optional) — return only these fields per record, "
        "e.g. ['id','name']; use it whenever a record is wide or you need "
        "one column across many rows"
    ),
}

#: Local tools whose backing integration read returns a record set AND
#: routes through UniversalIntegrationService (so the limit/cursor/
#: projection contract is actually honored end to end). Tools that read
#: local state (discover_connections, list_integrations), the formula
#: index (search_formulas), or a service that ignores the read shape are
#: deliberately EXCLUDED — advertising a cursor a tool cannot honor is the
#: same class of lie as reporting success with no data.
READ_SHAPED_LOCAL_TOOLS = frozenset({
    "search_contacts", "get_sales_pipeline", "list_projects", "get_tasks",
    "search_tasks", "search_emails", "unified_communication_search",
    "search_files", "list_files", "query_financial_metrics",
    "list_finance_invoices", "global_search",
})


def _with_read_shape_params(
    tools: List[Dict[str, Any]],
    names: Optional[frozenset] = None,
) -> List[Dict[str, Any]]:
    """Add limit/page_token/fields to the read-shaped tools in ``tools``.

    Additive, idempotent, and per-KEY: a tool that already spells its own
    ``limit`` keeps that spelling and still gains ``page_token``/``fields``
    (``list_finance_invoices`` ships its own ``limit: number`` — skipping the
    whole tool would leave it with no cursor, which is the bug this set
    exists to close). Calling twice is a no-op. Tools that only mutate state
    are left alone — a ``page_token`` on ``send_email`` is schema noise.
    """
    wanted = READ_SHAPED_LOCAL_TOOLS if names is None else names
    out: List[Dict[str, Any]] = []
    for tool in tools:
        if not isinstance(tool, dict) or tool.get("name") not in wanted:
            out.append(tool)
            continue
        params = tool.get("parameters")
        if not isinstance(params, dict):
            out.append(tool)
            continue
        missing = {k: v for k, v in _READ_SHAPE_PARAMS.items() if k not in params}
        if not missing:
            out.append(tool)
            continue
        merged = dict(params)
        merged.update(missing)
        enriched = dict(tool)
        enriched["parameters"] = merged
        out.append(enriched)
    return out


class MCPService(IntegrationService):
    """
    Model Context Protocol (MCP) Service.
    Enables agents to use tools from MCP servers and perform web search.

    NOTE: This is a stateful singleton wrapper service that manages
    tool execution across multiple MCP servers. The IntegrationService
    interface is implemented for registry compatibility, but the
    singleton pattern is preserved for cross-tenant tool access.
    """

    _instance = None

    def __new__(cls, *args, **kwargs):
        if not cls._instance:
            cls._instance = super(MCPService, cls).__new__(cls)
        return cls._instance

    def __init__(self, tenant_id: str = "default", config: Dict[str, Any] = None):
        # Singleton initialization - only run once
        if not hasattr(self, 'initialized'):
            self.tenant_id = tenant_id
            self.config = config or {}
            self.initialized = True
            self.active_servers = {}
            self.search_api_key = os.getenv("TAVILY_API_KEY") or os.getenv("BRAVE_SEARCH_API_KEY")
            logger.info("MCP Service initialized")

    def get_capabilities(self) -> Dict[str, Any]:
        """Return MCP integration capabilities"""
        return {
            "operations": [
                {"id": "get_openai_tools", "name": "Get OpenAI Tools"},
                {"id": "get_server_tools", "name": "Get Server Tools", "parameters": {"server_id": "string"}},
                {"id": "call_tool", "name": "Call Tool", "parameters": {"tool_name": "string", "arguments": "object"}},
                {"id": "search_tools", "name": "Search Tools", "parameters": {"query": "string", "limit": "integer"}},
                {"id": "web_search", "name": "Web Search", "parameters": {"query": "string"}},
                {"id": "web_fetch", "name": "Web Fetch", "parameters": {"query": "string (containing a URL)"}}
            ],
            "required_params": [],
            "rate_limits": {"requests_per_minute": 200},
            "supports_webhooks": False
        }

    def health_check(self) -> Dict[str, Any]:
        """Check if MCP service is healthy"""
        is_healthy = bool(self.initialized)
        return {
            "ok": is_healthy,
            "status": "healthy" if is_healthy else "unhealthy",
            "healthy": is_healthy,
            "service": "mcp",
            "message": "MCP service initialized" if is_healthy else "Service not initialized",
            "active_servers": len(self.active_servers),
            "timestamp": datetime.now(timezone.utc).isoformat()
        }

    async def execute_operation(
        self,
        operation: str,
        parameters: Dict[str, Any],
        context: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """Execute an MCP operation with tenant context."""
        try:
            # Extract tenant_id from context for multi-tenancy
            tenant_id = context.get("tenant_id") if context else self.tenant_id

            if operation == "get_openai_tools":
                tools = await self.get_openai_tools()
                return {"success": True, "result": tools}
            elif operation == "get_server_tools":
                tools = await self.get_server_tools(parameters.get("server_id", "local-tools"))
                return {"success": True, "result": tools}
            elif operation == "call_tool":
                result = await self.call_tool(
                    parameters["tool_name"],
                    parameters.get("arguments", {}),
                    context
                )
                return {"success": True, "result": result}
            elif operation == "search_tools":
                tools = await self.search_tools(
                    parameters.get("query", ""),
                    parameters.get("limit", 5)
                )
                return {"success": True, "result": tools}
            elif operation == "web_search":
                result = await self.web_search(
                    parameters["query"],
                    tenant_id
                )
                return {"success": True, "result": result}
            elif operation == "web_fetch":
                result = await self.web_fetch(
                    parameters.get("query") or parameters.get("url"),
                    tenant_id
                )
                return {"success": True, "result": result}
            else:
                return {"success": False, "error": f"Unknown operation: {operation}"}
        except Exception as e:
            logger.error(f"Error executing MCP operation {operation}: {e}")
            return {"success": False, "error": str(e)}


    async def get_openai_tools(self) -> List[Dict[str, Any]]:
        """Returns all available tools in OpenAI function calling format."""
        all_tools = await self.get_all_tools()
        return MCPToolConverter.convert_to_openai_tools(all_tools)

    async def get_active_connections(self) -> List[Dict[str, Any]]:
        """Returns a list of currently connected MCP servers.

        Includes servers registered through the real P6 client (``core.mcp_service``)
        — the register route writes there, and before this merge the legacy list
        endpoint reported only the three built-in pseudo-servers, so a newly
        connected external server was invisible to every UI/agent consumer.
        """
        out = [
            {
                "server_id": sid,
                "name": info.get("name"),
                "connected_at": info.get("connected_at"),
                "status": "connected"
            } for sid, info in self.active_servers.items()
        ]
        try:
            from core.mcp_service import mcp_service as core_mcp

            known = {row["server_id"] for row in out}
            for sid, tools in core_mcp.tools_cache.items():
                if sid in known or sid not in core_mcp.external_clients:
                    continue
                out.append({
                    "server_id": sid,
                    "name": sid,
                    "connected_at": None,
                    "status": "connected",
                    "tool_count": len(tools),
                    "external": True,
                })
        except Exception as exc:  # noqa: BLE001 — read surface must not crash
            logger.debug("external MCP connection merge skipped: %s", exc)
        return out

    async def get_server_tools(self, server_id: str) -> List[Dict[str, Any]]:
        """Returns a list of tools supported by a specific MCP server."""
        try:
            from core.mcp_service import mcp_service as core_mcp

            if server_id in core_mcp.external_clients and server_id in core_mcp.tools_cache:
                return [
                    {"name": t.name, "description": t.description,
                     "parameters": t.parameters}
                    for t in core_mcp.tools_cache[server_id]
                ]
        except Exception:  # noqa: BLE001
            pass
        if server_id == "google-search":
            return [
                {"name": "web_search", "description": "Search the web for real-time information", "parameters": {"query": "string"}},
                {"name": "fetch_page", "description": "Fetch the content of a specific URL", "parameters": {"url": "string"}}
            ]
        elif server_id == "local-tools":
            local_tools = [
                # --- Common & Discovery ---
                {
                    "name": "discover_connections",
                    "description": "List all active integration connections for the current workspace",
                    "parameters": {}
                },
                {
                    "name": "global_search",
                    "description": "Search for a query across all connected platforms simultaneously",
                    "parameters": {
                        "query": "string",
                        "platforms": "array (optional, list of platforms to search, defaults to all active)"
                    }
                },
                # --- CRM & Sales ---
                {
                    "name": "search_contacts",
                    "description": "Search for contacts across CRM platforms (Salesforce, HubSpot, Zoho, Pipedrive, Intercom)",
                    "parameters": {"query": "string", "platform": "string (optional)"}
                },
                {
                    "name": "create_crm_lead",
                    "description": "Create a new lead or contact in a CRM platform",
                    "parameters": {
                        "platform": "string (salesforce, hubspot, zoho_crm)",
                        "first_name": "string",
                        "last_name": "string",
                        "email": "string",
                        "company": "string (optional)"
                    }
                },
                {
                    "name": "get_sales_pipeline",
                    "description": "Fetch the current sales pipeline/deals from CRM platforms",
                    "parameters": {"platform": "string (optional)", "status": "string (optional)"}
                },
                {
                    "name": "update_crm_lead",
                    "description": "Update an existing lead or contact in a CRM platform",
                    "parameters": {
                        "platform": "string (salesforce, hubspot, zoho_crm)",
                        "id": "string (the record ID to update)",
                        "data": "object (fields to update, e.g. {'status': 'Qualified', 'phone': '123-456'})"
                    }
                },
                {
                    "name": "create_crm_deal",
                    "description": "Create a new deal or opportunity in a CRM platform",
                    "parameters": {
                        "platform": "string (salesforce, hubspot)",
                        "title": "string",
                        "amount": "number",
                        "close_date": "string (YYYY-MM-DD)",
                        "stage": "string",
                        "data": "object (optional extra fields)"
                    }
                },
                {
                    "name": "update_crm_deal",
                    "description": "Update an existing deal or opportunity in a CRM platform",
                    "parameters": {
                        "platform": "string (salesforce, hubspot)",
                        "id": "string",
                        "data": "object (e.g. {'stage': 'Closed Won', 'probability': 100})"
                    }
                },

                # --- Project Management ---
                {
                    "name": "list_projects",
                    "description": "List projects/boards from project management platforms (Jira, Asana, Linear, Monday)",
                    "parameters": {"platform": "string"}
                },
                {
                    "name": "get_tasks",
                    "description": "Fetch tasks from integrated project management platforms",
                    "parameters": {"platform": "string (optional)", "project": "string (optional)", "assignee": "string (optional)"}
                },
                {
                    "name": "create_task",
                    "description": "Create a task in an integrated project management platform",
                    "parameters": {
                        "platform": "string (optional)",
                        "project": "string",
                        "title": "string",
                        "description": "string (optional)",
                        "due_date": "string (optional)"
                    }
                },
                {
                    "name": "update_task",
                    "description": "Update a task in an integrated project management platform (Jira, Asana, Linear, Monday)",
                    "parameters": {
                        "platform": "string",
                        "id": "string (task ID)",
                        "data": "object (fields to update, e.g. {'status': 'Done', 'priority': 'High'})"
                    }
                },
                {
                    "name": "create_support_ticket",
                    "description": "Create a new support ticket (Zendesk, Freshdesk, Intercom)",
                    "parameters": {
                        "platform": "string",
                        "subject": "string",
                        "description": "string",
                        "priority": "string (optional)",
                        "data": "object (optional extra fields)"
                    }
                },
                {
                    "name": "update_support_ticket",
                    "description": "Update an existing support ticket (Zendesk, Freshdesk, Intercom)",
                    "parameters": {
                        "platform": "string",
                        "id": "string",
                        "data": "object (fields to update, e.g. {'status': 'solved', 'priority': 'high'})"
                    }
                },

                # --- Knowledge & Memory (Phase 18) ---
                {
                    "name": "ingest_knowledge_from_text",
                    "description": "Extract structured knowledge (entities/relationships) from text and store it in Atom's memory and knowledge graph",
                    "parameters": {
                        "text": "string (the raw text content to process)",
                        "doc_id": "string (optional ID for the document)",
                        "source": "string (optional source description, e.g. 'email from client')"
                    }
                },
                {
                    "name": "ingest_knowledge_from_file",
                    "description": "Extract structured knowledge from a file (PDF, DOCX, Image, Spreadsheet) and store it in Atom's knowledge systems",
                    "parameters": {
                        "file_path": "string (absolute path to the file)",
                        "file_type": "string (optional extension like 'pdf', 'png')"
                    }
                },
                {
                    "name": "query_knowledge_graph",
                    "description": "Search Atom's knowledge graph for complex relationships and themes. Use 'global' for high-level summaries and 'local' for specific entity details.",
                    "parameters": {
                        "query": "string (the complex question or search term)",
                        "mode": "string (optional: 'global', 'local', or 'auto')"
                    }
                },
                {
                    "name": "save_business_fact",
                    "description": "Store a verifiable business fact with citations. Use this for Truths (policies, rules), not just observations.",
                    "parameters": {
                        "fact": "string (The fact statement)",
                        "citations": "list[str] (List of file paths or docs supporting this)",
                        "reason": "string (Why this fact is relevant)",
                        "source": "string (optional context)"
                    }
                },
                {
                    "name": "verify_citation",
                    "description": "Check if a citation (file path) is valid and read it to confirm the fact.",
                    "parameters": {
                        "path": "string (Absolute file path or unique doc ID)"
                    }
                },
                {
                    "name": "search_tasks",
                    "description": "Search for tasks/issues across project management platforms",
                    "parameters": {"query": "string", "platform": "string (optional)"}
                },
                {
                    "name": "search_formulas",
                    "description": "Search for business logic, math definitions, and extracted Excel formulas in Atom's memory",
                    "parameters": {}
                },
                {
                    "name": "canvas_tool",
                    "description": "Render custom UI widgets (Generative UI) to the user's dashboard. Use to present data visualization, forms, or status.",
                    "parameters": {
                        "action": "string (present, update, close)",
                        "component": "string (optional: 'chart', 'form', 'status_panel', 'markdown', 'custom')",
                        "data": "object (payload for the component)",
                        "title": "string (optional title for the widget)"
                    }
                },

                # --- Communication & Collaboration ---
                {
                    "name": "analyze_message",
                    "description": "Analyze a communication message for sentiment, intent, and suggested tags",
                    "parameters": {"message_id": "string", "content": "string (optional, if not in db)"}
                },
                {
                    "name": "draft_response",
                    "description": "Save a draft response for a message in the Communication Hub",
                    "parameters": {
                        "message_id": "string", 
                        "content": "string", 
                        "confidence": "number (0.0 to 1.0)"
                    }
                },
                {
                    "name": "approve_draft",
                    "description": "Approve and send a draft response",
                    "parameters": {"message_id": "string", "edited_content": "string (optional)"}
                },
                {
                    "name": "send_message",
                    "description": "Send a message across integrated platforms (Slack, Teams, Discord, WhatsApp)",
                    "parameters": {
                        "platform": "string (optional)",
                        "target": "string (channel ID or user ID)",
                        "message": "string"
                    }
                },
                {
                    "name": "ingest_message_attachment",
                    "description": "Ingest an email's attachment(s) into memory: fetch them from the connected mailbox and add their text or extracted content (PDF/DOCX/XLSX; images via OCR, textless photos described) so it is recallable. Idempotent — content already in memory is skipped. Pass attachment_id to target one attachment; omit it to ingest every attachment on the message.",
                    "parameters": {
                        "message_id": "string",
                        "attachment_id": "string (optional — omit to ingest every attachment on the message)",
                        "platform": "string (outlook or gmail; optional — inferred from the connected mailbox)",
                        "file_name": "string (optional label used when the provider omits the filename)"
                    }
                },
                {
                    "name": "post_channel_message",
                    "description": "Post a high-visibility update to a specific team channel",
                    "parameters": {
                        "platform": "string (slack, teams, discord)",
                        "channel": "string (channel name or ID)",
                        "message": "string"
                    }
                },
                {
                    "name": "send_email",
                    "description": "Send an email via Gmail, Outlook, or Zoho Mail. To reply within an existing thread pass thread_id (from search results) or reply_to_message_id — recipients and subject are inherited; do not re-fetch the thread. reply_all: true = reply to all (Outlook).",
                    "parameters": {
                        "platform": "string (gmail, outlook, zoho_mail, optional)",
                        "to": "string (recipient email; optional when thread_id or reply_to_message_id is given)",
                        "subject": "string (ignored for thread replies)",
                        "body": "string",
                        "thread_id": "string (Gmail threadId or Outlook conversationId from search_emails results — reply into that thread)",
                        "reply_to_message_id": "string (reply to this specific message)",
                        "reply_all": "boolean (Outlook only — reply to the whole thread)"
                    }
                },
                {
                    "name": "search_emails",
                    "description": "Search for emails across Gmail, Outlook, and Zoho Mail",
                    "parameters": {"query": "string", "platform": "string (optional)"}
                },
                {
                    "name": "unified_communication_search",
                    "description": "Global search across Slack, Teams, Gmail, and other channels",
                    "parameters": {"query": "string"}
                },
                # --- WhatsApp Business ---
                {
                    "name": "whatsapp_send_message",
                    "description": "Send a WhatsApp message to a customer or contact. Requires connected WhatsApp Business.",
                    "parameters": {
                        "to": "string (recipient phone number with country code, e.g. +14155551234)",
                        "message": "string (message text)"
                    }
                },
                {
                    "name": "whatsapp_send_template",
                    "description": "Send a pre-approved WhatsApp template message for marketing or notifications",
                    "parameters": {
                        "to": "string (recipient phone number)",
                        "template_name": "string (name of pre-approved template)",
                        "language": "string (optional, default 'en')",
                        "components": "array (optional, template variable values)"
                    }
                },
                {
                    "name": "whatsapp_list_templates",
                    "description": "List all available WhatsApp message templates for this business",
                    "parameters": {}
                },

                # --- Storage & Knowledge ---
                {
                    "name": "search_files",
                    "description": "Search for files and folders across storage platforms (Drive, Dropbox, Notion, Box, OneDrive, Zoho WorkDrive)",
                    "parameters": {"query": "string", "platform": "string (optional)"}
                },
                {
                    "name": "upload_file_to_storage",
                    "description": "Upload a file to a storage platform (Drive, Dropbox, OneDrive, Box, S3, GCS)",
                    "parameters": {
                        "platform": "string",
                        "file_path": "string",
                        "destination_path": "string (optional)",
                        "folder_id": "string (optional)"
                    }
                },
                {
                    "name": "create_storage_folder",
                    "description": "Create a new folder in a storage platform",
                    "parameters": {
                        "platform": "string",
                        "name": "string",
                        "parent_id": "string (optional)"
                    }
                },
                {
                    "name": "list_files",
                    "description": "List files from a specific storage platform",
                    "parameters": {"platform": "string", "path": "string (optional)"}
                },
                {
                    "name": "unified_knowledge_search",
                    "description": "Global semantic search across all business systems (storage, project management, crm)",
                    "parameters": {"query": "string"}
                },
                
                # --- Marketing & Social Proof ---
                {
                    "name": "manage_reviews",
                    "description": "Gather new reviews from platforms (e.g. Google Reviews) and suggest responses",
                    "parameters": {"platform": "string (optional, default: 'google_reviews')"}
                },
                {
                    "name": "request_testimonial",
                    "description": "Send a formal testimonial request to a customer via email or slack",
                    "parameters": {"customer_id": "string", "platform": "string (optional, e.g. 'email', 'slack')"}
                },
                {
                    "name": "analyze_ads_performance",
                    "description": "Get performance insights from advertising platforms (Meta, Google, LinkedIn Ads)",
                    "parameters": {"service": "string (e.g. 'meta_ads', 'google_ads', 'linkedin_ads')"}
                },

                # --- Sales & Lead Intelligence ---
                {
                    "name": "score_lead",
                    "description": "Calculate a lead quality score based on CRM data and provide reasoning",
                    "parameters": {"lead_data": "object", "platform": "string (optional, e.g. 'hubspot', 'salesforce')"}
                },
                {
                    "name": "draft_sales_outreach",
                    "description": "Generate personalized sales outreach copy for a specific lead",
                    "parameters": {"lead_id": "string", "context": "string (optional)", "platform": "string (optional)"}
                },
                {
                    "name": "monitor_pipeline_health",
                    "description": "Identify stalled deals and audit CRM pipeline health",
                    "parameters": {"platform": "string (optional, e.g. 'hubspot', 'salesforce')"}
                },

                # --- B2B Procurement (Phase 16) ---
                {
                    "name": "b2b_extract_po",
                    "description": "Extract structured Purchase Order data from email or unstructured text using AI",
                    "parameters": {"text": "string"}
                },
                {
                    "name": "b2b_create_draft_order",
                    "description": "Create a draft order from extracted PO data. Resolves customer identity and applies B2B pricing.",
                    "parameters": {
                        "workspace_id": "string",
                        "customer_email": "string",
                        "po_data": "object"
                    }
                },
                {
                    "name": "b2b_push_to_integrations",
                    "description": "Push a B2B order to external CRM (HubSpot) and Accounting (QuickBooks) systems.",
                    "parameters": {
                        "order_id": "string",
                        "customer_id": "string (optional)"
                    }
                },

                {
                    "name": "shopify_create_product",
                    "description": "Create a new product listing in Shopify",
                    "parameters": {
                        "title": "string (required)",
                        "body_html": "string (optional, product description HTML)",
                        "vendor": "string (optional)",
                        "product_type": "string (optional)",
                        "tags": "string (optional, comma separated)",
                        "handle": "string (optional)",
                        "status": "string (optional, active|draft|archived, default active)",
                        "variants": "array (optional, list of variant objects e.g. [{title, price, sku, inventory_quantity}])",
                        "images": "array (optional, list of image URLs or {src: 'https://...'})"
                    }
                },
                {
                    "name": "shopify_create_blog",
                    "description": "Create a blog in Shopify to host articles/posts",
                    "parameters": {
                        "title": "string (required, blog title)",
                        "handle": "string (optional)"
                    }
                },
                {
                    "name": "shopify_create_article",
                    "description": "Create/publish a blog article (post) in a Shopify blog",
                    "parameters": {
                        "blog_id": "string (required, target blog id)",
                        "title": "string (required)",
                        "body_html": "string (required, article HTML body)",
                        "author": "string (optional)",
                        "tags": "string (optional, comma separated)",
                        "published": "boolean (optional, default true)"
                    }
                },
                {
                    "name": "shopify_list_blogs",
                    "description": "List all blogs on the connected Shopify store",
                    "parameters": {}
                },
                {
                    "name": "shopify_update_inventory",
                    "description": "Update inventory level for a variant",
                    "parameters": {
                        "inventory_item_id": "string",
                        "location_id": "string",
                        "available": "integer (new available quantity)"
                    }
                },
                {
                    "name": "shopify_get_orders",
                    "description": "Get recent orders from Shopify",
                    "parameters": {
                        "limit": "integer (optional, default 10)",
                        "status": "string (optional, any/open/closed)"
                    }
                },
                {
                    "name": "shopify_get_fulfillments",
                    "description": "List fulfillments (shipments with tracking status) for a Shopify order. Check this before creating a fulfillment to avoid double-shipping.",
                    "parameters": {
                        "order_id": "string (required, Shopify order id)"
                    }
                },
                {
                    "name": "shopify_create_fulfillment",
                    "description": "Fulfill a Shopify order: ships every remaining line item of its open fulfillment orders, optionally with tracking. Shopify derives the ship-from location from the order's fulfillment orders. Fails with 'nothing to fulfill' if the order is already fully fulfilled or cancelled.",
                    "parameters": {
                        "order_id": "string (required, Shopify order id)",
                        "tracking_number": "string (optional, tracking number sent to the customer)",
                        "tracking_company": "string (optional, carrier name e.g. 'USPS')",
                        "location_id": "string (optional, only fulfill items assigned to this location)",
                        "notify_customer": "boolean (optional, default true — emails the customer the tracking info)"
                    }
                },
                # --- Finance & Accounting ---
                {
                    "name": "query_financial_metrics",
                    "description": "Extract aggregated revenue and expense metrics from Stripe/Quickbooks",
                    "parameters": {"period": "string", "metrics": "list[str]"}
                },
                {
                    "name": "list_finance_invoices",
                    "description": "List recent invoices from Stripe, QuickBooks, Xero, or Zoho Books",
                    "parameters": {"platform": "string (optional)", "limit": "number (optional)"}
                },
                {
                    "name": "finance_close_check", 
                    "description": "Run a financial close readiness check for a period",
                    "parameters": {"period": "YYYY-MM"}
                },
                {
                    "name": "create_invoice",
                    "description": "Create a new invoice in Stripe, QuickBooks, Xero, or Zoho Books",
                    "parameters": {
                        "platform": "string",
                        "customer_id": "string",
                        "amount": "number",
                        "currency": "string",
                        "description": "string",
                        "data": "object (optional extra fields)"
                    }
                },
                {
                    "name": "push_to_integration",
                    "description": "STANDARDIZED PUSH: Sync or create data in any connected integration in a granular way",
                    "parameters": {
                        "service": "string (e.g. 'salesforce', 'hubspot', 'slack')",
                        "action": "string (e.g. 'create', 'update', 'sync')",
                        "params": "object (granular data for the action)"
                    }
                },
                {
                    "name": "create_ecommerce_order",
                    "description": "Create a new order in Shopify or other ecommerce platforms",
                    "parameters": {
                        "platform": "string",
                        "customer_id": "string",
                        "line_items": "array",
                        "data": "object (optional extra fields)"
                    }
                },
                {
                    "name": "add_marketing_subscriber",
                    "description": "Add a new subscriber to a marketing list (Mailchimp, HubSpot)",
                    "parameters": {
                        "platform": "string",
                        "email": "string",
                        "list_id": "string (optional)",
                        "tags": "array (optional)"
                    }
                },
                {
                    "name": "create_record",
                    "description": "Universal granular record creation across 46+ supported services",
                    "parameters": {
                        "service": "string",
                        "entity": "string (e.g. 'lead', 'task', 'ticket', 'order')",
                        "data": "object"
                    }
                },
                {
                    "name": "update_record",
                    "description": "Universal granular record update across 46+ supported services",
                    "parameters": {
                        "service": "string",
                        "entity": "string",
                        "id": "string",
                        "data": "object"
                    }
                },

                # --- Specialized Specialty Agent Tools ---
                {"name": "list_agents", "description": "List all available specialty agent templates", "parameters": {}},
                {"name": "spawn_agent", "description": "Spawn a specialty agent to handle a sub-task", "parameters": {"template": "string", "task": "string"}},
                {"name": "list_workflows", "description": "List all available automated workflows", "parameters": {}},
                {"name": "trigger_workflow", "description": "Trigger a specific workflow automation", "parameters": {"workflow_id": "string", "input_data": "dict (optional)"}},
                
                # --- Governance & Meta ---
                {
                    "name": "get_system_health",
                    "description": "Query the health, performance, and drift of integrated services",
                    "parameters": {"service": "string (optional, e.g. 'shopify')"}
                },
                {
                    "name": "request_human_intervention",
                    "description": "Explicitly pause execution to ask a human for approval or clarification on a sensitive action",
                    "parameters": {
                        "action": "string (what you want to do)",
                        "reason": "string (why you need approval)",
                        "params": "object (optional, parameters for the action)"
                    }
                },

                # --- Utilities ---
                {
                    "name": "generate_pdf_report",
                    "description": "Generate a PDF report from data or HTML content",
                    "parameters": {"content": "string", "filename": "string"}
                },

                # --- Shipping & Logistics ---
                {
                    "name": "create_shipment",
                    "description": "Create a shipment with any connected carrier (Shippo, EasyPost, UPS, FedEx, etc.)",
                    "parameters": {
                        "platform": "string (shippo, easypost, ups, fedex, purolator, freightcom, shipstation)",
                        "from_address": "object (address JSON)",
                        "to_address": "object (address JSON)",
                        "parcel": "object (weight, dimensions)"
                    }
                },
                {
                    "name": "get_shipping_rates",
                    "description": "Get shipping rates from connected carriers for a package",
                    "parameters": {
                        "platform": "string (optional, gets from all if not specified)",
                        "from_address": "object",
                        "to_address": "object",
                        "parcel": "object"
                    }
                },
                {
                    "name": "create_shipping_label",
                    "description": "Purchase and create a shipping label for a shipment",
                    "parameters": {
                        "platform": "string",
                        "rate_id": "string (rate selected from get_shipping_rates)"
                    }
                },
                {
                    "name": "track_shipment",
                    "description": "Get tracking status for a shipment",
                    "parameters": {
                        "platform": "string (optional)",
                        "tracking_number": "string",
                        "carrier": "string (optional, auto-detected if not provided)"
                    }
                },
                {
                    "name": "validate_address",
                    "description": "Validate and standardize a shipping address",
                    "parameters": {
                        "platform": "string (shippo, easypost)",
                        "address": "object (street, city, state, postal_code, country)"
                    }
                },

                # --- Cloud Providers ---
                {
                    "name": "s3_upload",
                    "description": "Upload a file or content to AWS S3 bucket",
                    "parameters": {
                        "bucket": "string (S3 bucket name)",
                        "key": "string (object key/path)",
                        "content": "string (file content or base64 data)"
                    }
                },
                {
                    "name": "s3_download",
                    "description": "Download a file from AWS S3 bucket",
                    "parameters": {
                        "bucket": "string (S3 bucket name)",
                        "key": "string (object key/path)"
                    }
                },
                {
                    "name": "lambda_invoke",
                    "description": "Invoke an AWS Lambda function",
                    "parameters": {
                        "function_name": "string (Lambda function name or ARN)",
                        "payload": "object (optional, JSON payload to pass)"
                    }
                },
                {
                    "name": "sqs_send",
                    "description": "Send a message to an AWS SQS queue",
                    "parameters": {
                        "queue_url": "string (SQS queue URL)",
                        "message_body": "string (message content)"
                    }
                },
                {
                    "name": "sns_publish",
                    "description": "Publish a message to an AWS SNS topic",
                    "parameters": {
                        "topic_arn": "string (SNS topic ARN)",
                        "message": "string (message content)"
                    }
                },
                {
                    "name": "azure_blob_upload",
                    "description": "Upload content to Azure Blob Storage",
                    "parameters": {
                        "container": "string (container name)",
                        "blob_name": "string (blob name)",
                        "content": "string (file content)"
                    }
                },
                {
                    "name": "azure_blob_download",
                    "description": "Download content from Azure Blob Storage",
                    "parameters": {
                        "container": "string (container name)",
                        "blob_name": "string (blob name)"
                    }
                },
                {
                    "name": "azure_function_invoke",
                    "description": "Invoke an Azure Function",
                    "parameters": {
                        "function_url": "string (Azure Function HTTP URL)",
                        "payload": "object (optional, JSON payload)"
                    }
                },
                {
                    "name": "gcs_upload",
                    "description": "Upload content to Google Cloud Storage",
                    "parameters": {
                        "bucket": "string (GCS bucket name)",
                        "object_name": "string (object name)",
                        "content": "string (file content)"
                    }
                },
                {
                    "name": "gcs_download",
                    "description": "Download content from Google Cloud Storage",
                    "parameters": {
                        "bucket": "string (GCS bucket name)",
                        "object_name": "string (object name)"
                    }
                },
                {
                    "name": "cloud_function_invoke",
                    "description": "Invoke a Google Cloud Function",
                    "parameters": {
                        "function_url": "string (Cloud Function HTTP URL)",
                        "payload": "object (optional, JSON payload)"
                    }
                },
                {
                    "name": "pubsub_publish",
                    "description": "Publish a message to Google Cloud Pub/Sub",
                    "parameters": {
                        "project_id": "string (GCP project ID)",
                        "topic": "string (Pub/Sub topic name)",
                        "message": "string (message content)"
                    }
                },

                # --- Low-Intent Fallbacks ---
                {
                    "name": "call_integration",
                    "description": "GENERIC FALLBACK: Execute any action on any connected integration",
                    "parameters": {
                        "service": "string",
                        "action": "string",
                        "params": "dict"
                    }
                },
                {
                    "name": "list_integrations", 
                    "description": "List all 46+ available native integrations and Activepieces catalog",
                    "parameters": {}
                },
                # --- Computer Use (Phase 28) ---
                # Legacy browser_* advertising removed 2026-09-12: the real
                # governed browser tools (session-based, from the
                # ToolRegistry) are already surfaced via get_all_tools, and
                # these legacy entries duplicated them with a weaker
                # contract. The legacy NAMES still dispatch (backward
                # compat) via core/operator/legacy_bridge.py.
                {
                    "name": "operator_start_task",
                    "description": "Start a computer-use operator task: a governed browser session runs the observe-decide-act loop in the background; returns an operator_run_id handle",
                    "parameters": {
                        "task": "string (what to accomplish on the web)",
                        "start_url": "string (optional, opening page)",
                        "max_steps": "number (optional, step budget)"
                    }
                },
                {
                    "name": "operator_get_status",
                    "description": "Get status, step log, and result of an operator task run",
                    "parameters": {"run_id": "string"}
                },
                {
                    "name": "operator_get_screenshot",
                    "description": "Get the last screenshot captured by an operator task run",
                    "parameters": {"run_id": "string"}
                },
                {
                    "name": "operator_stop_task",
                    "description": "Stop an operator task run and close its browser session",
                    "parameters": {"run_id": "string"}
                }
            ]
            return _with_read_shape_params(local_tools)
        return self.active_servers.get(server_id, {}).get("tools", [])

    async def get_all_tools(self) -> List[Dict[str, Any]]:
        """Returns a unified list of all tools from all available servers."""
        all_tools = []
        # Use dynamic Tool Registry for core tools
        all_tools.extend(get_tool_registry().get_simplified_tools())
        
        # Add dynamic tools from action_registry (Ontology Actions)
        from core.action_registry import action_registry
        # BPE workspace meta-actions (docs/architecture/BPE_WORKSPACE_PLAN.md):
        # shadow-first — hidden from the tool list until the flag is on.
        from core.bpe.actions import bpe_enabled
        for action in action_registry.get_all_definitions():
            if action.name.startswith("workspace.") and not bpe_enabled():
                continue
            simplified_params = {}
            props = action.parameters_schema.get("properties", {})
            required = action.parameters_schema.get("required", [])
            for p_name, p_info in props.items():
                p_type = p_info.get("type", "string")
                is_optional = p_name not in required
                simplified_params[p_name] = f"{p_type}{' (optional)' if is_optional else ''}"
            
            all_tools.append({
                "name": action.name,
                "description": action.description,
                "parameters": simplified_params
            })
        
        # Add tools from connected MCP servers
        for server_id, info in self.active_servers.items():
            if server_id not in ["google-search", "local-tools"]:
                all_tools.extend(info.get("tools", []))

        # Native local-tools surface (discover_connections, CRM/sales, search).
        # These are dispatchable via call_tool, so expose them to the agent loop
        # too; dedupe against registry/action/server tools (e.g. browser_navigate
        # is registered in both the core registry and local-tools).
        local_tools = await self.get_server_tools("local-tools")
        seen_names = {t["name"] for t in all_tools}
        for tool in local_tools:
            if tool["name"] not in seen_names:
                all_tools.append(tool)
                seen_names.add(tool["name"])

        return all_tools

    async def register_integration_tools(
        self,
        tenant_id: str,
        db: Optional[Any] = None
    ) -> List[Dict[str, Any]]:
        """
        Discover and register all integration operations as MCP tools.

        Makes integration operations discoverable to AI agents through
        the MCP tool discovery mechanism.

        Args:
            tenant_id: Tenant UUID for multi-tenancy
            db: Optional database session

        Returns:
            List of registered tool definitions

        CRITICAL: All TenantIntegration queries MUST filter by tenant_id.
        CRITICAL: Cache key pattern must be `{tenant_id}:{connector_id}` to prevent cross-tenant cache poisoning.
        """
        from core.models import TenantIntegration
        from core.integration_registry import IntegrationRegistry

        # Use provided db or create new session
        created_db = db is None
        if not db:
            db = SessionLocal()

        try:
            # Query active integrations for this tenant
            # CRITICAL: Filter by tenant_id to prevent cross-tenant data exposure
            integrations = db.query(TenantIntegration).filter(
                TenantIntegration.tenant_id == tenant_id,
                TenantIntegration.is_active == True
            ).all()

            registered_tools = []

            # Initialize IntegrationRegistry
            registry = IntegrationRegistry(db=db, use_cache=True)

            for integration in integrations:
                connector_id = integration.connector_id

                try:
                    # Get service instance for this integration
                    service = await registry.get_service_instance(
                        connector_id, tenant_id
                    )

                    if not service:
                        logger.warning(
                            f"No service instance found for connector '{connector_id}' "
                            f"(tenant '{tenant_id}')"
                        )
                        continue

                    # Get operations from service
                    if hasattr(service, 'get_operations'):
                        operations = service.get_operations()
                    else:
                        logger.warning(
                            f"Service '{connector_id}' does not implement get_operations()"
                        )
                        continue

                    # Register each operation as an MCP tool
                    for operation in operations:
                        tool_name = f"{connector_id}_{operation['name']}"

                        tool_definition = {
                            "name": tool_name,
                            "description": operation.get('description', ''),
                            "parameters": operation.get('parameters', {}),
                            "server_id": "integration",
                            "connector_id": connector_id,
                            "operation_name": operation['name'],
                            "complexity": operation.get('complexity', 2)
                        }

                        # Store in tools cache with tenant-scoped key
                        # CRITICAL: Cache key includes tenant_id to prevent cross-tenant cache poisoning
                        cache_key = f"{tenant_id}:{connector_id}:{operation['name']}"

                        # Store tool definition in cache
                        if not hasattr(self, 'tools_cache'):
                            self.tools_cache = {}

                        self.tools_cache[cache_key] = tool_definition

                        registered_tools.append(tool_definition)

                        logger.info(
                            f"Registered integration tool: {tool_name} "
                            f"(tenant '{tenant_id}')"
                        )

                except Exception as e:
                    logger.error(
                        f"Failed to register tools for connector '{connector_id}': {e}"
                    )
                    continue

            logger.info(
                f"Registered {len(registered_tools)} integration tools "
                f"for tenant '{tenant_id}'"
            )

            return registered_tools

        finally:
            # Close session only if we created it (never the caller's)
            if created_db and db is not None:
                db.close()

    async def execute_integration_tool(
        self,
        tool_name: str,
        arguments: Dict[str, Any],
        context: Dict[str, Any],
        db: Optional[Any] = None
    ) -> Dict[str, Any]:
        """
        Execute integration tool via MCP protocol.

        Called by AI agents through reasoning engine.
        Delegates to EntitySkillExecutor.execute_integration_skill()
        for governance enforcement.

        Args:
            tool_name: Tool name in format "{connector_id}_{operation_name}"
            arguments: Tool execution arguments
            context: Execution context dict (must contain tenant_id and agent_id)
            db: Optional database session

        Returns:
            Dict with execution result

        CRITICAL: Context must contain tenant_id and agent_id for governance.
        CRITICAL: Delegate ALL execution to EntitySkillExecutor for consistency.
        """
        # Parse tool name: "{connector_id}_{operation_name}"
        if "_" not in tool_name:
            return {
                "status": "error",
                "error": f"Invalid tool name format: {tool_name}. Expected: '{{connector_id}}_{{operation_name}}'"
            }

        # Split on first underscore only
        parts = tool_name.split("_", 1)
        if len(parts) != 2:
            return {
                "status": "error",
                "error": f"Invalid tool name format: {tool_name}. Expected: '{{connector_id}}_{{operation_name}}'"
            }

        connector_id, operation_name = parts

        # Extract tenant_id and agent_id from context
        tenant_id = context.get('tenant_id')
        agent_id = context.get('agent_id')
        workspace_id = context.get('workspace_id')

        if not tenant_id or not agent_id:
            return {
                "status": "error",
                "error": "Context must contain tenant_id and agent_id"
            }

        try:
            # Delegate to the real UniversalIntegrationService. The former
            # `core.entity_skill_executor` import was a phantom module (never
            # existed in the repo), so every call returned
            # {'status': 'error', 'error': 'No module named ...'}.
            from integrations.universal_integration_service import UniversalIntegrationService
            executor = UniversalIntegrationService()

            # Delegate to UniversalIntegrationService for execution
            result = await executor.execute(
                connector_id,
                operation_name,
                arguments,
                context={
                    "user_id": context.get("user_id"),
                    "tenant_id": tenant_id,
                    "workspace_id": workspace_id,
                    "agent_id": agent_id,
                    "registry": context.get("registry"),
                },
            )

            return result

        except Exception as e:
            logger.error(
                f"Failed to execute integration tool '{tool_name}': {e}"
            )
            return {
                "status": "error",
                "error": str(e)
            }

    async def search_tools(self, query: str, limit: int = 5) -> List[Dict[str, Any]]:
        """
        Search for tools based on a query.
        Returns matching tools with name, description AND parameters — the
        agent lazy-loads these results as callable tools, so dropping the
        parameter schema here left discovered tools uncallable without
        guesswork (Aug 2026 awareness gap).

        Matching is TOKEN-scored, not whole-query substring: the agent asks in
        natural language ("ingest an email attachment into memory") and the old
        ``query in name or query in desc`` matched nothing at all for any
        multi-word ask — so capabilities the platform had stayed invisible to
        the very search meant to surface them. Name hits outrank description
        hits; a whole-query substring still dominates.
        """
        all_tools = await self.get_all_tools()
        q = (query or "").lower().strip()
        if not q:
            return []
        tokens = [t for t in re.split(r"[^a-z0-9_.]+", q) if len(t) > 2] or [q]

        scored: List[tuple] = []
        for tool in all_tools:
            name = str(tool.get("name", "")).lower()
            desc = str(tool.get("description", "")).lower()
            score = 0
            if q in name:
                score += 100
            elif q in desc:
                score += 5
            score += 10 * sum(1 for t in tokens if t in name)
            score += sum(1 for t in tokens if t in desc)
            if score <= 0:
                continue
            scored.append((score, tool))

        # Stable sort: equal scores keep catalog order.
        scored.sort(key=lambda pair: -pair[0])
        return [
            {
                "name": tool["name"],
                "description": tool["description"],
                "parameters": tool.get("parameters", {}),
            }
            for _, tool in scored[:limit]
        ]

    async def call_tool(self, tool_name: str, arguments: Dict[str, Any], context: Optional[Dict[str, Any]] = None) -> Any:
        """
        Executes a tool by name, dynamically resolving the server_id.

        Enhanced to handle entity-bound skill execution when context contains entity_id.
        """
        # P2: Agent capability binding gate. Enforces per-agent tool scoping at the
        # dispatch layer so ALL callers (agent loop, workflow engine, meta-agent,
        # fleet) are gated identically — closing the gap that generic_agent.py:249
        # is an agent-loop-only check. Default ('*') capabilities = unrestricted,
        # preserving current behavior for every existing agent. Fail-open on
        # resolution errors so a DB hiccup never breaks the agent loop.
        try:
            from core.capability_resolver import get_agent_for_context, resolve_allowed_tools, is_tool_allowed
            agent = get_agent_for_context(context)
            if agent is not None:
                tier = (context.get("tier_at_issuance") or context.get("tier") or "").lower() or None
                allowed = resolve_allowed_tools(agent, tier=tier)
                if not is_tool_allowed(allowed, tool_name):
                    logger.info(
                        "Capability gate BLOCKED tool %s for agent %s (tier=%s)",
                        tool_name, getattr(agent, "id", "?"), tier,
                    )
                    return {
                        "success": False,
                        "error": f"Tool '{tool_name}' is not allowed for this agent",
                        "blocked_by": "capability_gate",
                    }
        except Exception as cap_err:  # pragma: no cover - defensive fail-open
            logger.debug("capability gate skipped: %s", cap_err)

        # P2b: org-privilege gate (AGENT_ORG_POLITICS_PLAN.md Phase 2).
        # Permission ≠ Privilege — org-state-changing actions additionally
        # require an explicit, default-deny privilege lease. Fail-CLOSED on
        # check errors for privileged actions; flag off = exact prior behavior.
        try:
            from core.org_privileges import check_action_privilege

            privilege_denial = check_action_privilege(tool_name, context)
            if privilege_denial is not None:
                return privilege_denial
        except Exception as priv_err:  # pragma: no cover - defensive
            logger.debug("privilege gate skipped: %s", priv_err)

        # P9: shared sandbox gate. Routes the legacy dispatch (generic agents,
        # fleet, workflow, business agents — everything that goes through this
        # call_tool) through the same sandbox evaluation as atom_meta_agent, so
        # blast radius is bounded deterministically for ALL callers, not just the
        # meta-agent. Returns None when no policy is in scope (master switch off
        # or no run_id/tier in context) -> allowed. Shadow mode by default; the
        # ATOM_SANDBOX_FORCE_ENFORCE kill switch flips enforcement.
        try:
            from core.sandbox_gate import evaluate_tool_call
            sandbox_decision = evaluate_tool_call(tool_name, arguments, context or {})
            if sandbox_decision is not None and getattr(sandbox_decision, "requires_review", False):
                if getattr(sandbox_decision, "enforced", False):
                    return (
                        f"Sandbox {sandbox_decision.decision}: "
                        f"{sandbox_decision.violation_detail}"
                    )
                # Shadow mode — log + audit but proceed.
                logger.info(
                    "sandbox shadow: %s -> %s (%s)",
                    (context or {}).get("agent_id", "legacy_dispatch"),
                    tool_name,
                    getattr(sandbox_decision, "violation_type", "?"),
                )
        except Exception as sandbox_err:  # pragma: no cover - fail-open
            logger.debug("sandbox gate skipped: %s", sandbox_err)

        # NEVER-AUTONOMOUS TASK BASKETS (final fail-closed guard).
        # The topic gate and governance check run before most dispatches, but
        # this shared entry point is the last place every caller (agent loop,
        # workflow, fleet, business agents) converges. A human-approved
        # execution carries a server-only clearance object in context; model
        # args or a JSON body cannot forge it.
        try:
            from core.autonomy_policy import (
                evaluate_never_autonomous,
                has_never_autonomous_clearance,
            )
            from core.task_classification import task_profile_from_context

            profile = task_profile_from_context(context)
            user_id = (
                getattr(profile, "owner_user_id", None) if profile else None
            ) or (context or {}).get("user_id") or (
                context or {}).get("actor_id")
            if user_id:
                from core.database import get_db_session

                with get_db_session() as _never_db:
                    never = evaluate_never_autonomous(
                        _never_db,
                        user_id,
                        profile,
                        tenant_id=(context or {}).get("tenant_id"),
                        workspace_id=(context or {}).get("workspace_id"),
                        action_type=tool_name,
                    )
                if never.get("outcome") == "review" and not (
                        has_never_autonomous_clearance(
                            context,
                            decision=never,
                            task_profile=profile,
                            tenant_id=(context or {}).get("tenant_id"),
                            workspace_id=(context or {}).get("workspace_id"),
                            execution_id=(
                                (context or {}).get("execution_id")
                                or (context or {}).get("run_id")),
                        )):
                    return {
                        "success": False,
                        "status": "BLOCKED",
                        "blocked_by": "never_autonomous",
                        "requires_human_approval": True,
                        "reason": never.get("reason"),
                        "never_autonomous": never,
                        "error": (
                            "Never-autonomous task policy requires "
                            "human approval before this tool may run."),
                    }
        except Exception as never_err:  # noqa: BLE001 — configured policy fails CLOSED
            logger.warning(
                "never-autonomous MCP guard unavailable for %s: %s",
                tool_name, never_err)
            return {
                "success": False,
                "status": "BLOCKED",
                "blocked_by": "never_autonomous",
                "requires_human_approval": True,
                "error": (
                    "Never-autonomous policy could not be evaluated; "
                    "human review is required."),
            }

        # Entity-bound execution is NOT a gate bypass: it only routes to the
        # entity-aware execution path after the capability and sandbox gates have
        # run, so an entity_id in context cannot disable per-agent scoping.
        if context and context.get("entity_id"):
            logger.info(
                f"Entity-bound execution detected: tool={tool_name}, "
                f"entity_id={context.get('entity_id')}, "
                f"entity_type={context.get('entity_type_slug')}"
            )
            return await self.execute_entity_tool(context, tool_name, arguments)

        # Canvas delete/undelete are ToolRegistry tools, not entries in the
        # hardcoded local-tools catalog. Resolve them through the shared
        # verified lifecycle service before the catalog fallback (the
        # capability/privilege/sandbox gates above have already run).
        if tool_name in ("delete_canvas", "restore_deleted_canvas"):
            return await self._execute_canvas_lifecycle_tool(
                tool_name, arguments, context or {})

        # 0. Check Ontology Action Registry first
        from core.action_registry import action_registry
        action = action_registry.get_action(tool_name)
        if action:
             return await action_registry.execute_action(tool_name, arguments, context or {})

        # 1. Look in hardcoded servers
        for server_id in ["google-search", "local-tools"]:
            tools = await self.get_server_tools(server_id)
            if any(t["name"] == tool_name for t in tools):
                return await self.execute_tool(server_id, tool_name, arguments, context)

        # 2. Look in dynamic MCP servers
        for server_id, server_info in self.active_servers.items():
            if any(t["name"] == tool_name for t in server_info.get("tools", [])):
                return await self.execute_tool(server_id, tool_name, arguments, context)

        # 2b. ToolRegistry-backed local tools. get_all_tools advertises these
        # (canvas present_chart/present_markdown/present_form, PDF canvas,
        # etc.) but the hardcoded catalog above does not contain them, so a
        # GenericAgent presentation could otherwise never reach its producer.
        # Registry dispatch is after the hardcoded/dynamic catalogs so their
        # existing special cases keep precedence.
        try:
            if get_tool_registry().get(tool_name):
                return await self.execute_tool(
                    "local-tools", tool_name, arguments, context)
        except Exception as registry_err:  # noqa: BLE001 - lookup must not break
            logger.debug("ToolRegistry lookup failed: %s", registry_err)

        # 3. P6: Look in external MCP servers connected via the revived core hub.
        # These are real external servers registered via POST /api/mcp/servers.
        try:
            from core.mcp_service import mcp_service as core_hub
            for server_id, tools in core_hub.tools_cache.items():
                if server_id in ("google-search", "local-tools", "brightdata"):
                    continue  # handled above
                if any(getattr(t, "name", None) == tool_name for t in tools):
                    return await core_hub.call_external_tool(server_id, tool_name, arguments)
        except Exception as ext_err:
            logger.debug("external MCP tool lookup failed: %s", ext_err)

        return {"error": f"Tool '{tool_name}' not found on any active server."}

    async def _ingest_message_attachment(
        self, arguments: Dict[str, Any], context: Optional[Dict[str, Any]]
    ) -> Dict[str, Any]:
        """Fetch a mailbox message's attachment(s) and index their text into
        memory — the real implementation behind the local-tools
        ``ingest_message_attachment`` action.

        The action used to be a placeholder that returned "Successfully
        ingested … 0 knowledge edges" without touching the attachment. That
        fabricated success is what let an agent report an attachment as
        accessible while memory still had nothing: the Graph webhook path
        fetches messages WITHOUT attachment bytes, so binary attachments that
        arrived on that channel are absent until something pulls them.

        Governance: the per-user ``email_attachment`` autonomy topic gates it
        (same knob as the ``email_attachment_*`` / ``email_ingest_message``
        tools), so an owner who pinned that topic to human approval still gets
        a proposal. Gate lookup failures fail OPEN — this is a reversible
        memory write, not a send, and a DB hiccup must not stop the agent from
        reading mail the user pointed it at.
        """
        user_id = (
            (context or {}).get("user_id")
            or arguments.get("user_id")
            or "default_user"
        )
        agent_id = (context or {}).get("agent_id")
        try:
            from core.database import get_db_session
            from tools.email_attachment_tool import _gate

            with get_db_session() as db:
                gated = _gate(db, user_id, agent_id)
            if gated:
                return gated
        except Exception as gate_err:  # noqa: BLE001 — fail-open (reversible write)
            logger.debug(
                "ingest_message_attachment autonomy gate skipped: %s", gate_err
            )

        from core.email_attachment_ingestion import (
            ingest_message_attachments_on_demand,
        )

        return await ingest_message_attachments_on_demand(
            user_id=user_id,
            message_id=arguments.get("message_id") or arguments.get("id") or "",
            attachment_id=arguments.get("attachment_id") or "",
            platform=arguments.get("platform") or arguments.get("provider") or "",
            filename_hint=arguments.get("file_name") or "",
            workspace_id=(context or {}).get("workspace_id")
            or arguments.get("workspace_id"),
            agent_id=agent_id,
        )

    async def _check_hitl_policy(self, workspace_id: str, tool_name: str, arguments: Dict[str, Any], context: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
        """
        Checks if the action violates tenant governance policies.
        Returns the intervention result dict if paused, or None if allowed to proceed.

        SECURITY: All workspaces (including "default") must undergo governance checks.
        Early returns for "default" or missing workspace/tenant are SECURITY BYPASSES.
        """
        # SECURITY FIX: Remove early return for default workspace - all workspaces need governance
        # if workspace_id == "default": return None  # REMOVED - Security bypass

        try:
            from core.database import SessionLocal
            from core.models import Tenant, Workspace, User
            with SessionLocal() as db:
                workspace = db.query(Workspace).filter(Workspace.id == workspace_id).first()
                # SECURITY FIX: Don't return None for missing workspace - log and raise error
                if not workspace:
                    logger.error(f"Security: Workspace {workspace_id} not found during HITL policy check")
                    raise ValueError(f"Workspace {workspace_id} not found")

                tenant = db.query(Tenant).filter(Tenant.id == workspace.tenant_id).first()
                # SECURITY FIX: Don't return None for missing tenant - log and raise error
                if not tenant:
                    logger.error(f"Security: Tenant not found for workspace {workspace_id} during HITL policy check")
                    raise ValueError(f"Tenant not found for workspace {workspace_id}")
                
                # Check Policy
                gov_config = tenant.metadata_json.get("governance", {}) if tenant.metadata_json else {}
                require_hitl = gov_config.get("require_hitl_external", False)
                allow_autonomous = gov_config.get("allow_autonomous_external", False)
                roles_map = gov_config.get("roles", {})

                # Deterministic email policy (research: guardrails beat smarter
                # models). Pure rules, no LLM — a BLOCK is returned straight to
                # the caller (never overridable by tenant auto-approve flags);
                # an APPROVE forces HITL even when the tenant does not require
                # it and even for AUTONOMOUS agents (policy says ask, so ask).
                email_policy_reason = None
                if tool_name == "send_email":
                    try:
                        from core.email_policy import evaluate_email_action
                        _email_decision = evaluate_email_action(arguments, context)
                        if _email_decision["decision"] == "block":
                            logger.info(
                                "email policy BLOCKED send: %s",
                                _email_decision["reason"],
                            )
                            return {
                                "error": f"Email blocked by deterministic policy: {_email_decision['reason']}",
                                "blocked_by": "email_policy",
                                "status": "BLOCKED",
                            }
                        if _email_decision["decision"] == "approve":
                            email_policy_reason = _email_decision["reason"]
                    except Exception as _policy_err:  # pragma: no cover - defensive
                        # policy must never break dispatch — fail-safe to approval
                        logger.debug("email policy evaluation failed: %s", _policy_err)
                        email_policy_reason = "Email policy unavailable; defaulting to approval"

                if require_hitl or email_policy_reason:
                    # Risk classification
                    risky_tools = ["send_email", "whatsapp_send_message", "whatsapp_send_template", "send_message"]
                    
                    if tool_name in risky_tools:
                         # Phase 45: Check Maturity & Safety Overrides
                         agent_id = context.get("agent_id") if context else None
                         user_id = context.get("user_id") if context else None
                         should_intercept = True
                         
                         # Check User-Level Safety Override & Tenant Context
                         user_force_hitl = False
                         tenant_id = None
                         
                         if user_id:
                             user = db.query(User).filter(User.id == user_id).first()
                             if user:
                                 tenant_id = user.tenant_id
                                 # Legacy-kwarg schema-drift fix: User.preferences was
                                 # renamed to User.notification_preferences when the
                                 # schema was refactored. Use the canonical column.
                                 if user.notification_preferences:
                                     user_force_hitl = user.notification_preferences.get("force_agent_approval", False)
                         
                         if agent_id:
                             from core.models import AgentRegistry
                             query = db.query(AgentRegistry).filter(AgentRegistry.id == agent_id)
                             if tenant_id:
                                 query = query.filter(AgentRegistry.tenant_id == tenant_id)
                             agent = query.first()
                             
                             # Logic: Allow IF (Autonomous maturity) AND (Tenant Allows) AND (User Doesn't Force)
                             # R81e: AgentRegistry.maturity_level is a property
                             # returning the status STRING — `>= 5` always
                             # raised TypeError, which the old swallow-and-
                             # allow catch turned into "auto-approve never
                             # worked + policy silently bypassed". Compare
                             # the tier name instead; auto-approval now
                             # actually works, and HITL-required sends reach
                             # intervention instead of a hard block.
                             if agent and str(
                                 getattr(agent, "status", "") or ""
                             ).strip().lower() == "autonomous":
                                 if allow_autonomous and not user_force_hitl:
                                     should_intercept = False
                                     logger.info(f"Auto-approving external action for Autonomous Agent {agent.name} (Maturity 5)")

                         # Deterministic email policy APPROVE wins over
                         # autonomous auto-approval — policy says ask, so ask.
                         if email_policy_reason:
                             should_intercept = True

                         if should_intercept:
                             from core.intervention_service import intervention_service
                             
                             # Check for specific role requirement
                             required_role = roles_map.get(tool_name)
    
                             # Create a user-friendly reason
                             target = arguments.get("to") or arguments.get("target") or "External Contact"
                             reason = f"Governance Policy: External communication to {target} requires approval."
                             if email_policy_reason:
                                 reason = f"Email policy: {email_policy_reason}"
                             if required_role:
                                 reason += f" Requires verified '{required_role}' role."

                             result = await intervention_service.request_intervention(
                                 # Use tenant_id for multi-tenancy
                                action_type=tool_name,
                                platform="governance_policy",
                                params=arguments,
                                reason=reason,
                                required_role=required_role,
                                user_id=user_id,
                                workspace_id=workspace_id  # Optional workspace context
                            )

                             # R81l P1: shadow trust-calibration assessment
                             # for this ask moment (decision_ref -> the
                             # created HITLAction). Flag-gated, never raises.
                             try:
                                 from core.trust_calibration.gateway import (
                                     TrustCalibrationGateway as _TCG,
                                 )

                                 _TCG(db=db).assess_and_record(
                                     db=db,
                                     action_type=tool_name,
                                     platform=str(
                                         (arguments or {}).get("platform")
                                         or "internal"
                                     ),
                                     agent_id=(context.get("agent_id") if context else None),
                                     source_path="governance_hitl_policy",
                                     decision_ref=(
                                         result.get("action_id")
                                         if isinstance(result, dict) else None
                                     ),
                                 )
                             except Exception as _tc_err:
                                 logger.debug(f"trust calibration skipped: {_tc_err}")

                             return result
        except Exception as e:
            # R81b (G8): fail CLOSED. The previous catch-all returned None
            # (= proceed) on ANY failure — including this method's own
            # security ValueErrors for missing workspace/tenant — so a DB
            # outage silently bypassed the tenant HITL gate on send_email /
            # whatsapp / send_message. Callers treat any truthy return as
            # "do not execute the tool".
            logger.error(f"HITL Policy Check Failed ({type(e).__name__}): {e}")
            return {
                "error": "Governance policy check unavailable; action blocked pending approval",
                "blocked_by": "hitl_policy_error",
                "status": "BLOCKED",
                "requires_approval": True,
            }

    async def _execute_canvas_lifecycle_tool(
        self,
        tool_name: str,
        arguments: Dict[str, Any],
        context: Dict[str, Any],
    ) -> Any:
        """Dispatch delete/undelete through the verified lifecycle service.

        The dispatch CONTEXT is the actor authority; the model-visible
        ``user_id`` / ``tenant_id`` / ``workspace_id`` arguments are stripped
        before the call. If no trusted context actor exists the write is
        refused before effect instead of falling back to model-supplied
        identity.
        """
        from core.canvas_write_service import (
            delete_canvas_verified,
            resolve_actor_scope,
            restore_deleted_canvas_verified,
        )

        actor_id = str(
            context.get("user_id")
            or context.get("actor_id")
            or "").strip()
        if not actor_id:
            return {
                "success": False,
                "status": "refused",
                "error": (
                    "Canvas lifecycle write requires a trusted dispatch user"),
                "verification": {
                    "status": "not_attempted", "effect": "none"},
            }

        args = dict(arguments or {})
        # A model may still send these keys (the tool schema predates the
        # context contract); they must never shape authority.
        for key in ("user_id", "actor_id", "tenant_id", "workspace_id"):
            args.pop(key, None)
        for key in list(args):
            if str(key).startswith("_oracle_expected_"):
                args.pop(key, None)
        canvas_id = str(args.get("canvas_id") or "").strip()
        if not canvas_id:
            return {
                "success": False,
                "status": "refused",
                "error": "canvas_id is required",
                "verification": {
                    "status": "not_attempted", "effect": "none"},
            }

        scope = resolve_actor_scope(
            actor_id,
            context.get("tenant_id"),
            context.get("workspace_id"),
        )
        if not scope.get("ok") or not scope.get("active"):
            return {
                "success": False,
                "status": "refused",
                "http_status": int(scope.get("http_status") or 403),
                "error": (
                    scope.get("error")
                    or "Trusted actor is not active"),
                "verification": {
                    "status": "not_attempted", "effect": "none"},
            }
        operation_id = (
            args.get("operation_id") or context.get("operation_id"))

        if tool_name == "delete_canvas":
            return await delete_canvas_verified(
                user_id=actor_id,
                canvas_id=canvas_id,
                operation_id=operation_id,
                expected_prior_audit_id=args.get(
                    "expected_prior_audit_id"),
                tenant_id=scope.get("tenant_id"),
                workspace_id=scope.get("workspace_id"),
            )
        return await restore_deleted_canvas_verified(
            user_id=actor_id,
            canvas_id=canvas_id,
            operation_id=operation_id,
            tombstone_audit_id=(
                args.get("tombstone_audit_id")
                or args.get("expected_tombstone_audit_id")),
            source_audit_id=(
                args.get("source_audit_id")
                or args.get("expected_source_audit_id")),
            tenant_id=scope.get("tenant_id"),
            workspace_id=scope.get("workspace_id"),
        )

    async def execute_tool(self, server_id: str, tool_name: str, arguments: Dict[str, Any], context: Optional[Dict[str, Any]] = None) -> Any:
        """Executes a tool on a specific MCP server."""
        logger.info(f"Executing MCP tool {tool_name} on server {server_id} with args: {arguments}")
        context = context or {}

        # Canvas delete/undelete: identity comes from the dispatch CONTEXT
        # only. The model-visible user_id is stripped and the shared verified
        # lifecycle service owns scope, idempotency, receipt and readback.
        if (tool_name in ("delete_canvas", "restore_deleted_canvas")
                and server_id in ("local-tools", "google-search")):
            return await self._execute_canvas_lifecycle_tool(
                tool_name, arguments, context)

        # Check if tool exists in registry for google-search and local-tools
        if server_id in ["google-search", "local-tools"] and get_tool_registry().get(tool_name):
            # Get the tool function and execute it
            tool_func = get_tool_registry().get_function(tool_name)
            if tool_func:
                # Execute the tool function with arguments. Context keys are
                # forwarded only when the tool's signature accepts them.
                # Presentation producers additionally take their authority keys
                # (operation + scope) from the trusted context; every other
                # tool keeps explicit arguments authoritative.
                kwargs = dict(arguments)
                # Operator tools: identity comes from the dispatch CONTEXT
                # only. A model-supplied user_id/agent_id argument would
                # otherwise shape run ownership (read/stop another user's
                # operator run) — strip it; the tools themselves deny
                # reads when no context identity exists.
                if tool_name.startswith("operator_"):
                    kwargs.pop("user_id", None)
                    kwargs.pop("agent_id", None)
                try:
                    params = inspect.signature(tool_func).parameters
                    accepts_var_kw = any(
                        p.kind == inspect.Parameter.VAR_KEYWORD
                        for p in params.values()
                    )
                    if tool_name in _CANVAS_PRESENTATION_TOOLS:
                        # The server operation + scope must reach the producer
                        # so its durable CanvasAudit row belongs to this exact
                        # dispatch. A model-supplied authority key cannot
                        # override the trusted context.
                        for _k in _SERVER_SCOPE_KEYS:
                            if _k not in (context or {}):
                                continue
                            _v = context.get(_k)
                            if _v is None or str(_v).strip() == "":
                                continue
                            if accepts_var_kw or _k in params:
                                kwargs[_k] = _v
                    else:
                        for _k, _v in (context or {}).items():
                            if _k not in kwargs and (accepts_var_kw or _k in params):
                                kwargs[_k] = _v
                except (TypeError, ValueError):
                    pass
                if iscoroutinefunction(tool_func):
                    return await tool_func(**kwargs)
                else:
                    return tool_func(**kwargs)
            else:
                raise ValueError(f"Tool {tool_name} not found in registry")
            
        # Local Internal Tools
        if server_id == "local-tools":
            workspace_id = context.get("workspace_id") or arguments.get("workspace_id", "default")
            
            if tool_name == "finance_close_check":
                # The dispatch CONTEXT is the sole workspace authority for the
                # close report. A model-visible arguments["workspace_id"] must
                # never select another workspace, and there is no "default"
                # fallback: missing scope is refused before any DB session is
                # opened.
                workspace_id = str(
                    context.get("workspace_id") or "").strip()
                if not workspace_id:
                    return {
                        "success": False,
                        "status": "refused",
                        "error": (
                            "finance_close_check requires a trusted dispatch "
                            "workspace"),
                        "verification": {
                            "status": "not_attempted", "effect": "none"},
                    }

                from accounting.close_agent import CloseChecklistAgent
                from core.database import SessionLocal

                period = arguments.get(
                    "period",
                    datetime.now(timezone.utc).strftime("%Y-%m"))
                with SessionLocal() as db:
                    agent = CloseChecklistAgent(db)
                    return await agent.run_close_check(workspace_id, period)

            elif tool_name == "b2b_extract_po":
                from ecommerce.b2b_procurement_service import B2BProcurementService
                from core.database import SessionLocal
                with SessionLocal() as db:
                    service = B2BProcurementService(db)
                    return await service.extract_po_from_text(arguments.get("text", ""))

            elif tool_name == "b2b_create_draft_order":
                from ecommerce.b2b_procurement_service import B2BProcurementService
                from core.database import SessionLocal
                with SessionLocal() as db:
                    service = B2BProcurementService(db)
                    return await service.create_draft_order_from_po(
                        workspace_id=arguments.get("workspace_id", workspace_id),
                        customer_email=arguments.get("customer_email"),
                        po_data=arguments.get("po_data")
                    )

            elif tool_name == "b2b_push_to_integrations":
                from ecommerce.b2b_data_push_service import B2BDataPushService
                from core.database import SessionLocal
                with SessionLocal() as db:
                    service = B2BDataPushService(db)
                    return await service.push_draft_order(arguments.get("order_id"))
                    

            elif tool_name == "request_human_intervention":
                from core.intervention_service import intervention_service
                action = arguments.get("action")
                reason = arguments.get("reason")
                params = arguments.get("params") or {}
                workspace_id = context.get("workspace_id", "default")
                tenant_id = context.get("tenant_id", workspace_id)  # Use tenant_id from context

                logger.warning(f"Agent requested HUMAN INTERVENTION: {action} due to {reason}")

                result = await intervention_service.request_intervention(
                     # Use tenant_id for multi-tenancy
                    action_type=action,
                    platform="user", # Explicit agent request
                    params=params,
                    reason=reason,
                    workspace_id=workspace_id  # Optional workspace context
                )
                return result

            elif tool_name == "trigger_workflow":
                from advanced_workflow_orchestrator import get_orchestrator
                from core.workflow_security import (
                    has_critical_step,
                    resolve_orchestrator_steps,
                )
                orchestrator = get_orchestrator()

                wf_id = arguments.get("workflow_id")
                input_data = arguments.get("input_data", {})

                if not wf_id:
                     return {"error": "workflow_id is required"}
                # R69 defense-in-depth: the route already gates trigger_workflow to
                # WORKFLOW_MANAGE. This service-level gate fails closed for target
                # workflows with critical MCP steps (or an unresolvable definition)
                # so non-route callers cannot drive critical execution.
                _steps = resolve_orchestrator_steps(orchestrator, wf_id)
                if _steps is None or has_critical_step(_steps):
                    return {
                        "error": "Workflow has critical MCP actions or could not be resolved; execution refused."
                    }

                # Freeze the authenticated caller's scope into the durable
                # execution inputs; the oracle binds the committed
                # WorkflowExecution row to this exact request and scope.
                from core.workflow_engine import freeze_execution_scope

                tool_context = context or {}
                scope_workspace = str(
                    tool_context.get("workspace_id") or "default")
                scope_tenant = str(tool_context.get("tenant_id") or "default")
                input_data = freeze_execution_scope(
                    input_data,
                    workspace_id=scope_workspace,
                    tenant_id=scope_tenant,
                )
                execution_context = {
                    "workspace_id": scope_workspace,
                    "tenant_id": scope_tenant,
                }
                if tool_context.get("user_id"):
                    execution_context["user_id"] = tool_context["user_id"]

                # Reuse the server-owned durable operation identity as the
                # execution run key. A lost response can then reconcile against
                # the committed WorkflowExecution even though the tool result
                # never arrived. The model-visible arguments cannot supply it.
                durable_operation_id = str(
                    tool_context.get("operation_id") or "").strip()

                # Trigger via execute_workflow (async)
                # Since execute_tool is async, we can await it
                context = await orchestrator.execute_workflow(
                    wf_id, input_data,
                    execution_context=execution_context,
                    execution_id=durable_operation_id or None,
                )

                return {
                    "status": context.status.value,
                    "execution_id": context.workflow_id,
                    "result": context.results,
                    "error": context.error_message
                }

            elif tool_name == "marketing_review_request":
                from core.marketing_agent import MarketingAgent
                from core.database import SessionLocal
                
                with SessionLocal() as db:
                     agent = MarketingAgent(db_session=db)
                     # Assuming customer_id is passed
                     return await agent.trigger_review_request(
                         arguments.get("customer_id"), 
                         arguments.get("workspace_id", "default")
                     )

            elif tool_name == "track_competitor_pricing":
                from operations.automations.competitive_intel import CompetitiveIntelWorkflow
                agent = CompetitiveIntelWorkflow()
                return await agent.track_competitor_pricing(
                    competitors=arguments.get("competitors", []),
                    target_product=arguments.get("product", "")
                )
            elif tool_name == "reconcile_inventory":
                from operations.automations.inventory_reconcile import InventoryReconciliationWorkflow
                agent = InventoryReconciliationWorkflow()
                return await agent.reconcile_inventory(
                    arguments.get("workspace_id", "default")
                )

            elif tool_name == "canvas_tool":
                from core.websockets import get_connection_manager
                manager = get_connection_manager()
                
                # Broadcast event to workspace channel
                workspace_id = context.get("workspace_id", "default")
                channel = f"workspace:{workspace_id}"
                
                event_payload = {
                    "action": arguments.get("action"),
                    "component": arguments.get("component"),
                    "data": arguments.get("data"),
                    "title": arguments.get("title"),
                    "agent_id": context.get("agent_id", "atom")
                }
                
                await manager.broadcast_event(channel, "canvas:update", event_payload)
                return "Canvas update event sent to user dashboard."
            
            # --- Communication Hub Tools ---
            elif tool_name == "analyze_message":
                try:
                    from core.collaboration_hub_service import get_collaboration_hub_service
                except ImportError:
                    return {"status": "error", "error": "Collaboration Hub service not available (analyze_message)"}
                from core.database import SessionLocal
                with SessionLocal() as db:
                    service = get_collaboration_hub_service(db)
                    # For now we just return a success message as the agent's "Thought" process 
                    # usually does the actual analysis. But we can store it.
                    # In this flow, the agent 'thinks' then calls 'update_ai_analysis' via tool.
                    # Wait, our prompt said "analyze_message". 
                    # Let's map this to update_ai_analysis for persistence.
                    return service.update_ai_analysis(
                        arguments.get("message_id"), 
                        arguments.get("analysis", {}) # Agent passes analysis object
                    )

            elif tool_name == "draft_response":
                try:
                    from core.collaboration_hub_service import get_collaboration_hub_service
                except ImportError:
                    return {"status": "error", "error": "Collaboration Hub service not available (draft_response)"}
                from core.database import SessionLocal
                with SessionLocal() as db:
                    service = get_collaboration_hub_service(db)
                    return service.save_draft_response(
                        arguments.get("message_id"),
                        arguments.get("content"),
                        arguments.get("confidence", 0.8)
                    )

            elif tool_name == "approve_draft":
                try:
                    from core.collaboration_hub_service import get_collaboration_hub_service
                except ImportError:
                    return {"status": "error", "error": "Collaboration Hub service not available (approve_draft)"}
                from core.database import SessionLocal
                with SessionLocal() as db:
                    service = get_collaboration_hub_service(db)
                    return await service.approve_draft(
                        arguments.get("message_id"),
                        arguments.get("edited_content")
                    )

            elif tool_name == "ingest_message_attachment":
                return await self._ingest_message_attachment(arguments, context)

            elif tool_name.startswith("shopify_"):
                from integrations.shopify_service import ShopifyService
                from core.database import SessionLocal
                from core.models import EcommerceStore
                
                # Helper to get shop credentials
                def get_shop_creds(ctx_workspace_id):
                    with SessionLocal() as db:
                        store = db.query(EcommerceStore).filter(
                            EcommerceStore.tenant_id == ctx_workspace_id
                        ).first()
                        if not store:
                            return None, None
                        return store.access_token, store.shop_domain

                ws_id = context.get("workspace_id", "default") if context else "default"
                token, shop = get_shop_creds(ws_id)
                
                if not token:
                    return "No Shopify store connected to this workspace."
                    
                service = ShopifyService()
                
                if tool_name == "shopify_create_product":
                    product = await service.create_product(token, shop, product=arguments)
                    return (f"Product created successfully. id={product.get('id')} "
                            f"title={product.get('title')} handle={product.get('handle')}")

                elif tool_name == "shopify_list_blogs":
                    blogs = await service.list_blogs(token, shop)
                    if not blogs:
                        return "No blogs found on this store. Use shopify_create_blog to create one."
                    summary = [f"id={b['id']} title={b.get('title')} handle={b.get('handle')} articles={b.get('articles_count', '?')}" for b in blogs]
                    return "\n".join(summary)

                elif tool_name == "shopify_create_blog":
                    blog = await service.create_blog(token, shop, title=arguments.get("title"), handle=arguments.get("handle"))
                    return f"Blog created successfully. id={blog.get('id')} title={blog.get('title')} handle={blog.get('handle')}"

                elif tool_name == "shopify_create_article":
                    blog_id = arguments.get("blog_id")
                    article = await service.create_article(
                        token, shop,
                        blog_id=blog_id,
                        title=arguments.get("title"),
                        body_html=arguments.get("body_html", ""),
                        author=arguments.get("author"),
                        tags=arguments.get("tags"),
                        published=arguments.get("published", True),
                    )
                    return (f"Article created successfully. id={article.get('id')} "
                            f"title={article.get('title')} blog_id={blog_id} "
                            f"published={article.get('published')} url={article.get('url', '')}")

                elif tool_name == "shopify_update_inventory":
                     # Assuming set availability for simplicity
                     url = f"{service._get_base_url(shop)}/inventory_levels/set.json"
                     headers = service._get_headers(token)
                     payload = {
                         "inventory_item_id": arguments.get("inventory_item_id"),
                         "location_id": arguments.get("location_id"),
                         "available": arguments.get("available")
                     }
                     async with httpx.AsyncClient() as client:
                        resp = await client.post(url, headers=headers, json=payload)
                        if resp.status_code == 200:
                            return "Inventory updated successfully."
                        return f"Failed to update inventory: {resp.text}"

                elif tool_name == "shopify_get_orders":
                    limit = arguments.get("limit", 10)
                    orders = await service.get_orders(token, shop, limit=limit)
                    # Summary
                    summary = [f"Order #{o['order_number']}: {o['total_price']} {o['currency']} ({o.get('financial_status')})" for o in orders]
                    return "\n".join(summary) if summary else "No orders found."

                elif tool_name == "shopify_get_fulfillments":
                    order_id = arguments.get("order_id")
                    if not order_id:
                        return "order_id is required."
                    fulfillments = await service.get_fulfillments(token, shop, order_id=order_id)
                    if not fulfillments:
                        return f"No fulfillments found for order {order_id}."
                    return "\n".join(
                        f"Fulfillment {f.get('id')}: status={f.get('status')} "
                        f"tracking={f.get('tracking_number') or 'none'}"
                        f" ({f.get('tracking_company') or 'no carrier'})"
                        for f in fulfillments
                    )

                elif tool_name == "shopify_create_fulfillment":
                    order_id = arguments.get("order_id")
                    if not order_id:
                        return "order_id is required."
                    fulfillment = await service.create_fulfillment(
                        token, shop,
                        order_id=order_id,
                        location_id=arguments.get("location_id"),
                        tracking_number=arguments.get("tracking_number"),
                        tracking_company=arguments.get("tracking_company"),
                        notify_customer=arguments.get("notify_customer", True),
                    )
                    return (f"Fulfillment created successfully. id={fulfillment.get('id')} "
                            f"status={fulfillment.get('status')} "
                            f"tracking={fulfillment.get('tracking_number') or 'none'}")

            elif tool_name == "reconcile_payroll":
                from finance.automations.payroll_guardian import PayrollReconciliationWorkflow
                agent = PayrollReconciliationWorkflow()
                return await agent.reconcile_payroll(
                    period=arguments.get("period", "")
                )
            
            # --- Specialty Agent & Workflow Tools ---
            elif tool_name == "list_agents":
                from core.atom_meta_agent import SpecialtyAgentTemplate
                from core.database import SessionLocal
                from core.models import AgentRegistry

                # Get registered agents from database
                with SessionLocal() as db:
                    registered_agents = db.query(AgentRegistry).all()
                    registered_list = [
                        {
                            "id": agent.id,
                            "name": agent.name,
                            "description": agent.description,
                            "category": agent.category
                        }
                        for agent in registered_agents
                    ]

                return {
                    "templates": SpecialtyAgentTemplate.TEMPLATES,
                    "registered": registered_list
                }

            elif tool_name == "spawn_agent":
                ctx = context or {}
                from core.personal_scope import (
                    resolve_tenant_id as _scope_tenant,
                    resolve_workspace_id as _scope_workspace,
                )

                template_name = arguments.get("template")
                custom_params = arguments.get("custom_params")
                persist = bool(arguments.get("persist", False))
                ctx_workspace = ctx.get("workspace_id")
                ctx_tenant = ctx.get("tenant_id")
                user_id = ctx.get("user_id")
                user = None
                if user_id:
                    from core.database import SessionLocal
                    from core.models import User as _User

                    with SessionLocal() as lookup_db:
                        user = (
                            lookup_db.query(_User)
                            .filter(_User.id == str(user_id))
                            .first()
                        )
                    if user is None:
                        return {
                            "error": "Authenticated user required for spawn",
                            "persisted": False,
                        }

                if user is not None:
                    authoritative_workspace = _scope_workspace(user)
                    authoritative_tenant = _scope_tenant(user)
                    if (
                        (ctx_workspace
                         and str(ctx_workspace) != authoritative_workspace)
                        or (ctx_tenant
                            and str(ctx_tenant) != authoritative_tenant)
                    ):
                        return {
                            "error": (
                                "Spawn context contradicts the current "
                                "user's authoritative workspace/tenant"),
                            "persisted": False,
                        }
                    effective_workspace = authoritative_workspace
                    effective_tenant = authoritative_tenant
                else:
                    effective_workspace = (
                        str(ctx_workspace) if ctx_workspace
                        else _scope_workspace())
                    effective_tenant = (
                        str(ctx_tenant) if ctx_tenant
                        else _scope_tenant())

                if persist and user is None:
                    return {
                        "error": (
                            "Authenticated user required for persistent "
                            "spawn"),
                        "persisted": False,
                    }

                from core.atom_meta_agent import get_scoped_atom_agent

                atom = get_scoped_atom_agent(
                    effective_workspace, effective_tenant, user)
                if persist:
                    from core.database import SessionLocal

                    with SessionLocal() as db:
                        result = await atom.spawn_agent_decision(
                            template_name=template_name,
                            custom_params=custom_params,
                            actor=user,
                            db=db,
                            operation_id=arguments.get("operation_id"),
                        )
                        if result.get("status") in (
                                "verified", "already_applied"):
                            data = dict(result.get("data") or {})
                            data["persisted"] = True
                            data["operation_id"] = result.get("operation_id")
                            data["audit_id"] = result.get("audit_id")
                            data["verification"] = (
                                data.get("verification")
                                or result.get("verification"))
                            return data
                        return {
                            "error": (
                                result.get("error")
                                or result.get("status")),
                            "persisted": False,
                            "verification": result.get("verification"),
                        }

                return await atom.spawn_agent(
                    template_name=template_name,
                    custom_params=custom_params,
                    persist=False,
                )
            elif tool_name == "list_workflows":
                try:
                    import json
                    workflows = []
                    storage_dir = "workflow_states"
                    if not os.path.exists(storage_dir): return []
                    for filename in os.listdir(storage_dir):
                        if filename.endswith(".json"):
                            try:
                                with open(os.path.join(storage_dir, filename), 'r') as f:
                                    data = json.load(f)
                                    workflows.append({
                                        "id": data.get("workflow_id"),
                                        "name": data.get("name"),
                                        "description": data.get("description"),
                                        "trigger": data.get("trigger")
                                    })
                            except Exception as e:
                                logger.warning(f"Failed to process workflow data: {e}", exc_info=True)
                    return workflows
                except Exception as e:
                    logger.error(f"Failed to fetch workflows: {e}", exc_info=True)
                    return []

            elif tool_name == "bridge_agent_delegate":
                from integrations.universal_webhook_bridge import universal_webhook_bridge

                target_agent = arguments.get("target_agent")
                message = arguments.get("message")

                if not target_agent or not message:
                    return {
                        "status": "error",
                        "error": "Both target_agent and message are required"
                    }

                # Prepare the payload for the bridge
                payload = {
                    "target_id": target_agent,
                    "agent_id": context.get("agent_id", "unknown"),
                    "message": message,
                    "source_platform": "agent"
                }

                # Call the bridge with platform="agent"
                result = await universal_webhook_bridge.process_incoming_message("agent", payload)

                return result

            # --- Legacy browser tools → governed Playwright delegation ---
            # (2026-09-12) The old dual-mode dispatch was retired: the cloud
            # branch imported core.cloud_browser_service (module no longer
            # exists) and the desktop branch called a notification_manager
            # method that isn't implemented — with a "[SIMULATION] ..." fake-
            # success fallback that let agents record navigations that never
            # happened. Legacy names now execute on the REAL governed path
            # (SSRF guard, BrowserAudit, selector-confidence) through
            # core/operator/legacy_bridge.py, or return an explicit
            # retirement error. Never simulation.
            elif tool_name in LEGACY_BROWSER_TOOL_NAMES:
                from core.operator.legacy_bridge import (
                    dispatch_legacy_browser_tool)
                return await dispatch_legacy_browser_tool(
                    tool_name, arguments, context)

            # --- CRM & Sales ---
            elif tool_name == "search_contacts":
                from integrations.universal_integration_service import UniversalIntegrationService
                service = UniversalIntegrationService()
                platform = arguments.get("platform")
                query = arguments.get("query")
                if platform: return await service.search(platform, query, context=context)
                else:
                    results = {}
                    for p in ["salesforce", "hubspot", "zoho_crm", "intercom"]:
                        try: results[p] = await service.search(p, query, context=context)
                        except Exception as _e:
                            logger.debug("provider %s failed: %s", p, _e, exc_info=True)
                            continue
                    return results

            elif tool_name == "create_crm_lead":
                from integrations.universal_integration_service import UniversalIntegrationService
                service = UniversalIntegrationService()
                platform = arguments.get("platform")
                if not platform: return {"error": "platform is required"}
                params = {"first_name": arguments.get("first_name"), "last_name": arguments.get("last_name"), "email": arguments.get("email"), "company": arguments.get("company")}
                return await service.execute(platform, "create", {"data": params}, context=context)


            
            elif tool_name == "get_sales_pipeline":
                from integrations.universal_integration_service import UniversalIntegrationService
                service = UniversalIntegrationService()
                user_id = context.get("user_id", "default_user")
                platform = arguments.get("platform", "").lower()
                pipeline = []
                # Salesforce
                if not platform or platform == "salesforce":
                    try:
                        res = await service.execute("salesforce", "list", {"entity": "opportunity"}, context={"user_id": user_id})
                        if res.get("status") == "success":
                            for op in res.get("data", []):
                                pipeline.append({"deal": op.get("Name"), "value": op.get("Amount", 0), "status": op.get("StageName"), "platform": "salesforce"})
                    except Exception as e:
                        logger.warning(f"Failed to fetch Salesforce opportunities: {e}", exc_info=True)
                # HubSpot
                if not platform or platform == "hubspot":
                    try:
                        res = await service.execute("hubspot", "list", {"entity": "deal"}, context={"user_id": user_id})
                        if res.get("status") == "success":
                            for deal in res.get("data", []):
                                props = deal.get("properties", {})
                                pipeline.append({"deal": props.get("dealname"), "value": float(props.get("amount") or 0), "status": props.get("dealstage"), "platform": "hubspot"})
                    except Exception as e:
                        logger.warning(f"Failed to fetch HubSpot deals: {e}", exc_info=True)
                return pipeline

            # --- Project Management ---
            elif tool_name == "get_tasks":
                from integrations.universal_integration_service import UniversalIntegrationService
                service = UniversalIntegrationService()
                platform = arguments.get("platform")
                if platform: return await service.execute(platform, "list", arguments, context=context)
                else:
                    results = {}
                    for p in ["jira", "asana", "linear", "monday"]:
                        try: results[p] = await service.execute(p, "list", {}, context=context)
                        except Exception as _e:
                            logger.debug("provider %s failed: %s", p, _e, exc_info=True)
                            continue
                    return results

            elif tool_name == "search_tasks":
                from integrations.universal_integration_service import UniversalIntegrationService
                service = UniversalIntegrationService()
                platform = arguments.get("platform")
                query = arguments.get("query")
                if platform: return await service.search(platform, query, context=context)
                else:
                    results = {}
                    for p in ["jira", "asana", "linear", "monday"]:
                        try: results[p] = await service.search(p, query, context=context)
                        except Exception as _e:
                            logger.debug("provider %s failed: %s", p, _e, exc_info=True)
                            continue
                    return results

            elif tool_name == "create_task":
                from integrations.universal_integration_service import UniversalIntegrationService
                service = UniversalIntegrationService()
                platform = arguments.get("platform")
                if not platform:
                    from core.connection_service import ConnectionService
                    conn_service = ConnectionService()
                    connections = await conn_service.list_connections(user_id=context.get("user_id"))
                    pm_pieces = ["jira", "asana", "linear", "monday", "trello"]
                    platform = next((c.piece_name for c in connections if c.piece_name in pm_pieces), None)
                if not platform: return {"error": "No project management platform connected."}
                return await service.execute(platform, "create", arguments, context=context)

            elif tool_name == "list_projects":
                from integrations.universal_integration_service import UniversalIntegrationService
                service = UniversalIntegrationService()
                platform = arguments.get("platform")
                if not platform: return {"error": "platform is required"}
                return await service.execute(platform, "list_projects", arguments, context=context)

            # --- Communication & Collaboration ---
            elif tool_name == "send_message":
                # Policy Check
                workspace_id = context.get("workspace_id", "default")
                hitl_result = await self._check_hitl_policy(workspace_id, tool_name, arguments)
                if hitl_result: return hitl_result

                from core.connection_service import ConnectionService
                user_id = context.get("user_id", "default_user")
                platform = arguments.get("platform")
                target = arguments.get("target")
                message = arguments.get("message")
                conn_service = ConnectionService()
                connections = await conn_service.list_connections(user_id=user_id)
                active_conn = next((c for c in connections if c.piece_name == platform), None) if platform else next((c for c in connections if c.piece_name in ["slack", "teams", "discord"]), None)
                if not active_conn: return {"error": "No communication platform connected."}
                from integrations.universal_integration_service import UniversalIntegrationService
                service = UniversalIntegrationService()
                return await service.execute(active_conn.piece_name, "send_message", {"target": target, "message": message}, context=context)

            elif tool_name == "post_channel_message":
                # Policy Check
                workspace_id = context.get("workspace_id", "default")
                hitl_result = await self._check_hitl_policy(workspace_id, tool_name, arguments, context)
                if hitl_result: return hitl_result

                from integrations.universal_integration_service import UniversalIntegrationService
                service = UniversalIntegrationService()
                platform = arguments.get("platform")
                channel = arguments.get("channel")
                message = arguments.get("message")
                if not platform: return {"error": "platform is required"}
                return await service.execute(platform, "send_message", {"target": channel, "message": message}, context=context)

            elif tool_name == "send_email":
                 # Policy Check
                 workspace_id = context.get("workspace_id", "default")
                 hitl_result = await self._check_hitl_policy(workspace_id, tool_name, arguments, context)
                 if hitl_result: return hitl_result

                 from integrations.universal_integration_service import UniversalIntegrationService
                 service = UniversalIntegrationService()
                 platform = arguments.get("platform") or "gmail"
                 return await service.execute(platform, "send_message", arguments, context=context)

            elif tool_name == "search_emails":
                from integrations.universal_integration_service import UniversalIntegrationService
                service = UniversalIntegrationService()
                platform = arguments.get("platform")
                query = arguments.get("query")
                if platform:
                    return await service.execute(platform, "list_messages", {"query": query}, context=context)
                # No platform => search EVERY connected mail provider, matching
                # the tool description ("across Gmail, Outlook, and Zoho Mail").
                # The gmail-only default silently missed mail that lived in
                # Outlook (live 2026-09-08: agent searched gmail, the Forrester
                # email sat in Outlook, and the reply draft never happened).
                # Per-provider failures are SURFACED, not swallowed, so the
                # agent can tell "no results" apart from "not connected".
                results = {}
                for _p in ("gmail", "outlook", "zoho_mail"):
                    try:
                        results[_p] = await service.execute(
                            _p, "list_messages", {"query": query}, context=context
                        )
                    except Exception as _se:
                        logger.debug("search_emails %s failed: %s", _p, _se, exc_info=True)
                        results[_p] = {"status": "error", "error": str(_se)[:300]}
                return results

            elif tool_name == "unified_communication_search":
                from integrations.universal_integration_service import UniversalIntegrationService
                service = UniversalIntegrationService()
                query = arguments.get("query")
                platforms = arguments.get("platforms") or ["slack", "google_chat", "telegram", "whatsapp", "gmail"]
                results = {}
                for p in platforms:
                    try: results[p] = await service.search(p, query, context=context)
                    except Exception as _e:
                            logger.debug("provider %s failed: %s", p, _e, exc_info=True)
                            continue
                return results

            elif tool_name == "list_calendar_events":
                from integrations.universal_integration_service import UniversalIntegrationService
                service = UniversalIntegrationService()
                platform = arguments.get("platform") or "google_calendar"
                return await service.execute(platform, "list", arguments, context=context)

            elif tool_name == "create_calendar_event":
                from integrations.universal_integration_service import UniversalIntegrationService
                service = UniversalIntegrationService()
                platform = arguments.get("platform") or "google_calendar"
                return await service.execute(platform, "create", {"data": arguments}, context=context)

            # --- Storage & Knowledge ---
            elif tool_name == "search_files":
                from integrations.universal_integration_service import UniversalIntegrationService
                service = UniversalIntegrationService()
                platform = arguments.get("platform")
                query = arguments.get("query")
                if platform: return await service.search(platform, query, context=context)
                else:
                    results = {}
                    for p in ["google_drive", "dropbox", "notion", "zoho_workdrive"]:
                        try: results[p] = await service.search(p, query, context=context)
                        except Exception as _e:
                            logger.debug("provider %s failed: %s", p, _e, exc_info=True)
                            continue
                    return results

            elif tool_name == "list_files":
                from integrations.universal_integration_service import UniversalIntegrationService
                service = UniversalIntegrationService()
                platform = arguments.get("platform")
                if not platform: return {"error": "platform is required"}
                return await service.execute(platform, "list", arguments, context=context)

            elif tool_name == "create_folder":
                from integrations.universal_integration_service import UniversalIntegrationService
                service = UniversalIntegrationService()
                platform = arguments.get("platform")
                if not platform: return {"error": "platform is required"}
                return await service.execute(platform, "create_folder", arguments, context=context)

            elif tool_name == "unified_knowledge_search":
                from ai.data_intelligence import DataIntelligenceEngine
                engine = DataIntelligenceEngine()
                query = arguments.get("query", "").lower()
                results = []
                for entity in engine.entity_registry.values():
                    if query and query not in entity.canonical_name.lower(): continue
                    results.append({
                        "id": entity.entity_id, "name": entity.canonical_name, "type": entity.entity_type.value,
                        "platform": [p.value for p in entity.source_platforms][0] if entity.source_platforms else "unknown",
                        "modified_at": entity.updated_at.isoformat()
                    })
                return results

            elif tool_name == "save_business_fact":
                from core.agent_world_model import WorldModelService, BusinessFact
                import uuid
                
                wm = WorldModelService(context.get("workspace_id", "default"))
                fact_obj = BusinessFact(
                    id=str(uuid.uuid4()),
                    fact=arguments.get("fact"),
                    citations=arguments.get("citations", []),
                    reason=arguments.get("reason"),
                    source_agent_id=context.get("agent_id", "unknown"),
                    created_at=datetime.now(timezone.utc),
                    last_verified=datetime.now(timezone.utc),
                    verification_status="verified", # Implicitly verified upon creation by agent
                    metadata={"source": arguments.get("source")}
                )
                success = await wm.record_business_fact(fact_obj)
                return f"Fact saved: {fact_obj.fact}" if success else "Failed to save fact."

            elif tool_name == "verify_citation":
                path = arguments.get("path")
                if not path: return "Error: Path required"

                # Security check (Phase 41 + BUG-033): Don't allow agents to read
                # arbitrary system files. The old whitelist included "/Users"
                # (every home dir), allowing reads of ~/.ssh/id_rsa, .env, etc.
                # Now restricted to /tmp only — sensitive home/app dirs are denied.
                if not path.startswith("/tmp/"):
                    return "Error: Access denied. Citation verification is restricted to /tmp paths."

                # Check existence
                if os.path.exists(path):
                    try:
                        # Read first 500 chars to confirm context
                        with open(path, 'r') as f:
                            snippet = f.read(500)
                        return f"Verified: '{path}' exists.\nSnippet: {snippet}..."
                    except Exception as e:
                         return f"Verified existence, but failed to read: {e}"
                else:
                    return f"Error: Citation '{path}' NOT found."

            # --- Support & Customer Success ---
            elif tool_name == "search_tickets":
                from integrations.universal_integration_service import UniversalIntegrationService
                service = UniversalIntegrationService()
                platform = arguments.get("platform")
                query = arguments.get("query")
                if platform: return await service.search(platform, query, context=context)
                else:
                    results = {}
                    for p in ["zendesk", "freshdesk", "intercom"]:
                        try: results[p] = await service.search(p, query, context=context)
                        except Exception as _e:
                            logger.debug("provider %s failed: %s", p, _e, exc_info=True)
                            continue
                    return results

            elif tool_name == "create_ticket":
                from integrations.universal_integration_service import UniversalIntegrationService
                service = UniversalIntegrationService()
                platform = arguments.get("platform")
                if not platform: return {"error": "platform is required"}
                return await service.execute(platform, "create", arguments, context=context)

            # --- Development & Design ---
            elif tool_name == "search_repositories":
                from integrations.universal_integration_service import UniversalIntegrationService
                service = UniversalIntegrationService()
                platform = arguments.get("platform")
                query = arguments.get("query")
                if platform: return await service.search(platform, query, context=context)
                else:
                    results = {}
                    for p in ["github", "gitlab"]:
                        try: results[p] = await service.search(p, query, context=context)
                        except Exception as _e:
                            logger.debug("provider %s failed: %s", p, _e, exc_info=True)
                            continue
                    return results

            elif tool_name == "search_designs":
                from integrations.universal_integration_service import UniversalIntegrationService
                service = UniversalIntegrationService()
                return await service.search("figma", arguments.get("query"), context=context)

            # --- Finance & Accounting ---
            elif tool_name == "query_financial_metrics":
                from integrations.universal_integration_service import UniversalIntegrationService
                service = UniversalIntegrationService()
                return await service.execute("stripe", "get_metrics", arguments, context=context)

            elif tool_name == "list_finance_invoices":
                from integrations.universal_integration_service import UniversalIntegrationService
                service = UniversalIntegrationService()
                platform = arguments.get("platform")
                if platform: return await service.execute(platform, "list", {"entity": "invoice"}, context=context)
                else:
                    results = {}
                    for p in ["stripe", "quickbooks", "xero", "zoho_books"]:
                        try: results[p] = await service.execute(p, "list", {"entity": "invoice"}, context=context)
                        except Exception as _e:
                            logger.debug("provider %s failed: %s", p, _e, exc_info=True)
                            continue
                    return results

            # --- Specialty Tools ---
            elif tool_name == "get_inventory_levels":
                from core.connection_service import ConnectionService
                user_id = context.get("user_id", "default_user")
                platform = arguments.get("platform", "").lower()
                conn_service = ConnectionService()
                connections = await conn_service.list_connections(user_id=user_id)
                results = []
                if platform == "shopify" or not platform:
                    conn = next((c for c in connections if c.piece_name == "shopify"), None)
                    if conn:
                        from integrations.shopify_service import ShopifyService
                        shopify_service = ShopifyService(tenant_id=context.get("tenant_id", "default"))
                        results.extend(await shopify_service.get_inventory_levels(access_token=conn.credentials.get("access_token"), shop=conn.connection_metadata.get("shop_url")))
                if platform == "zoho" or not platform:
                    conn = next((c for c in connections if c.piece_name == "zoho_inventory"), None)
                    if conn:
                        from integrations.zoho_inventory_service import zoho_inventory_service
                        results.extend(await zoho_inventory_service.get_inventory_levels(token=conn.credentials.get("access_token"), organization_id=conn.connection_metadata.get("organization_id")))
                return results

            elif tool_name == "search_dashboards":
                from integrations.universal_integration_service import UniversalIntegrationService
                service = UniversalIntegrationService()
                platform = arguments.get("platform")
                query = arguments.get("query")
                if platform: return await service.search(platform, query, context=context)
                else:
                    results = {}
                    for p in ["tableau", "google_analytics"]:
                        try: results[p] = await service.search(p, query, context=context)
                        except Exception as _e:
                            logger.debug("provider %s failed: %s", p, _e, exc_info=True)
                            continue
                    return results

            elif tool_name == "whatsapp_send_message":
                # Policy Check
                workspace_id = context.get("workspace_id", "default")
                hitl_result = await self._check_hitl_policy(workspace_id, tool_name, arguments, context)
                if hitl_result: return hitl_result

                try:
                    from integrations.whatsapp_service_manager import whatsapp_service_manager
                    if whatsapp_service_manager.status != "connected":
                        await whatsapp_service_manager.initialize_service()
                    
                    if whatsapp_service_manager.status != "connected" and whatsapp_service_manager.status != "initialized":
                         return {"error": f"WhatsApp Service unavailable: {whatsapp_service_manager.status}"}

                    target = arguments.get("to") or arguments.get("target")
                    message = arguments.get("message")
                    
                    # Attempt to send via integration
                    if hasattr(whatsapp_service_manager.integration, "send_message"):
                         return await whatsapp_service_manager.integration.send_message(target, message)
                    else:
                         return {"error": "WhatsApp integration method 'send_message' not found."}
                except ImportError:
                     return {"error": "WhatsApp Service modules not found."}
                except Exception as e:
                     return {"error": f"WhatsApp Send Failed: {str(e)}"}

            elif tool_name == "create_zoom_meeting":
                from integrations.zoom_service import ZoomService
                zoom_service = ZoomService(tenant_id=context.get("tenant_id", "default"))
                from core.connection_service import ConnectionService
                conn_service = ConnectionService()
                connections = await conn_service.list_connections(user_id=context.get("user_id", "default_user"))
                conn = next((c for c in connections if c.piece_name == "zoom"), None)
                if not conn: return {"error": "Zoom not connected"}
                return await zoom_service.create_meeting(topic=arguments.get("topic", "Meeting"), duration=arguments.get("duration", 60), start_time=arguments.get("start_time"), access_token=conn.credentials.get("access_token"))

            # --- System & Health ---
            elif tool_name == "get_system_health":
                from core.circuit_breaker import circuit_breaker
                from core.analytics_engine import get_analytics_engine
                analyzer = get_analytics_engine()
                service = arguments.get("service")
                if service:
                    stats = circuit_breaker.get_stats(service)
                    drift = analyzer.analyze_service_drift(service)
                    return {"stats": stats, "drift": drift}
                else:
                    return {
                        "circuit_breaker": circuit_breaker.get_all_stats(),
                        "global_report": analyzer.get_global_performance_report()
                    }

            # --- Utilities ---
            elif tool_name == "generate_pdf_report":
                from fpdf import FPDF
                pdf = FPDF(); pdf.add_page(); pdf.set_font("Arial", size=12)
                # BUG FIX: fpdf2 >= 2.7.6 rejects multi_cell(w=0) ("Not enough
                # horizontal space"), making this tool always raise. Use the
                # effective printable width instead.
                _w = pdf.w - pdf.l_margin - pdf.r_margin
                for line in arguments.get("content", "").split('\n'): pdf.multi_cell(_w, 10, txt=line)
                # Sanitize filename to its basename to prevent path traversal
                # (BUG-034): os.path.join("/tmp", "/etc/x") == "/etc/x" because
                # an absolute second arg discards the base. Take only the name.
                raw_filename = arguments.get("filename", "report.pdf")
                safe_filename = os.path.basename(raw_filename) or "report.pdf"
                if not safe_filename.endswith(".pdf"):
                    safe_filename += ".pdf"
                target_path = os.path.join("/tmp", safe_filename)
                pdf.output(target_path)
                return {"status": "success", "file_path": target_path}

            # --- Marketing Tools ---
            elif tool_name == "manage_reviews":
                from core.marketing_agent import MarketingAgent
                agent = MarketingAgent()
                return await agent.manage_google_reviews(workspace_id)
                
            elif tool_name == "request_testimonial":
                from core.marketing_agent import MarketingAgent
                agent = MarketingAgent()
                return await agent.request_testimonial(arguments.get("customer_id"), workspace_id, arguments.get("platform", "email"))
                
            elif tool_name == "analyze_ads_performance":
                from core.marketing_agent import MarketingAgent
                agent = MarketingAgent()
                return await agent.run_ads_check(arguments.get("service"), workspace_id)

            # --- Sales & Lead Intelligence ---
            elif tool_name == "score_lead":
                try:
                    from core.sales_agent import SalesAgent
                except ImportError:
                    return {"status": "error", "error": "Sales agent service not available (score_lead)"}
                agent = SalesAgent()
                return await agent.score_lead(workspace_id, arguments.get("lead_data", {}))
            
            elif tool_name == "draft_sales_outreach":
                try:
                    from core.sales_agent import SalesAgent
                except ImportError:
                    return {"status": "error", "error": "Sales agent service not available (draft_sales_outreach)"}
                agent = SalesAgent()
                return await agent.prepare_outreach(workspace_id, arguments.get("lead_id"), arguments.get("context"))
            
            elif tool_name == "monitor_pipeline_health":
                try:
                    from core.sales_agent import SalesAgent
                except ImportError:
                    return {"status": "error", "error": "Sales agent service not available (monitor_pipeline_health)"}
                agent = SalesAgent()
                return await agent.audit_pipeline(workspace_id)

            # --- Shipping & Logistics ---
            elif tool_name in ["create_shipment", "get_shipping_rates", "create_shipping_label", "track_shipment", "validate_address"]:
                from integrations.universal_integration_service import UniversalIntegrationService
                service = UniversalIntegrationService()
                platform = arguments.get("platform", "").lower()
                
                # Shipping action mapping
                shipping_actions = {
                    "create_shipment": "create_shipment",
                    "get_shipping_rates": "get_rates",
                    "create_shipping_label": "create_label",
                    "track_shipment": "track",
                    "validate_address": "validate_address"
                }
                action = shipping_actions.get(tool_name, tool_name)
                
                # If no platform specified, try all connected shipping platforms
                if not platform:
                    from core.connection_service import ConnectionService
                    conn_service = ConnectionService()
                    connections = await conn_service.list_connections(user_id=context.get("user_id"))
                    shipping_platforms = ["shippo", "easypost", "ups", "fedex", "purolator", "freightcom", "shipstation"]
                    platform = next((c.piece_name for c in connections if c.piece_name in shipping_platforms), None)
                
                if not platform:
                    return {"error": "No shipping platform connected. Please connect Shippo, EasyPost, UPS, FedEx, or another shipping service."}
                
                return await service.execute(platform, action, arguments, context=context)

            # --- Cloud Providers ---
            elif tool_name in ["s3_upload", "s3_download", "lambda_invoke", "sqs_send", "sns_publish"]:
                from integrations.universal_integration_service import UniversalIntegrationService
                service = UniversalIntegrationService()
                action_map = {
                    "s3_upload": "s3_upload",
                    "s3_download": "s3_download",
                    "lambda_invoke": "lambda_invoke",
                    "sqs_send": "sqs_send",
                    "sns_publish": "sns_publish"
                }
                return await service.execute("aws", action_map[tool_name], arguments, context=context)

            elif tool_name in ["azure_blob_upload", "azure_blob_download", "azure_function_invoke"]:
                from integrations.universal_integration_service import UniversalIntegrationService
                service = UniversalIntegrationService()
                action_map = {
                    "azure_blob_upload": "blob_upload",
                    "azure_blob_download": "blob_download",
                    "azure_function_invoke": "function_invoke"
                }
                return await service.execute("azure", action_map[tool_name], arguments, context=context)

            elif tool_name in ["gcs_upload", "gcs_download", "cloud_function_invoke", "pubsub_publish"]:
                from integrations.universal_integration_service import UniversalIntegrationService
                service = UniversalIntegrationService()
                action_map = {
                    "gcs_upload": "storage_upload",
                    "gcs_download": "storage_download",
                    "cloud_function_invoke": "function_invoke",
                    "pubsub_publish": "pubsub_publish"
                }
                return await service.execute("gcp", action_map[tool_name], arguments, context=context)

            # --- Knowledge & Memory Tools (Phase 18) ---
            elif tool_name == "ingest_knowledge_from_text":
                from core.knowledge_ingestion import get_knowledge_ingestion
                ingestion_manager = get_knowledge_ingestion()
                
                text = arguments.get("text")
                doc_id = arguments.get("doc_id", f"agent_text_{datetime.now(timezone.utc).timestamp()}")
                source = arguments.get("source", "agent_provided_text")
                workspace_id = context.get("workspace_id") if context else "default"
                user_id = context.get("user_id") if context else "default_user"
                
                if not text: return {"error": "Text content is required"}
                
                result = await ingestion_manager.process_document(
                    text=text,
                    doc_id=doc_id,
                    source=source,
                    user_id=user_id,
                    workspace_id=workspace_id
                )
                return {"success": True, "stats": result}

            elif tool_name == "ingest_knowledge_from_file":
                from core.docling_processor import get_docling_processor
                from core.knowledge_ingestion import get_knowledge_ingestion
                
                processor = get_docling_processor()
                ingestion_manager = get_knowledge_ingestion()
                
                file_path = arguments.get("file_path")
                file_type = arguments.get("file_type")
                workspace_id = context.get("workspace_id") if context else "default"
                user_id = context.get("user_id") if context else "default_user"
                
                if not file_path: return {"error": "File path is required"}
                if not os.path.exists(file_path): return {"error": f"File not found: {file_path}"}
                
                # 1. Parse file with Docling
                parse_result = await processor.process_document(
                    source=file_path,
                    file_type=file_type,
                    file_name=os.path.basename(file_path)
                )
                
                if not parse_result.get("success"):
                    return {"error": f"File parsing failed: {parse_result.get('error')}"}
                
                # --- Formula Extraction (Phase 19) ---
                formula_stats = []
                ext = os.path.splitext(file_path)[1].lower()
                if ext in [".xlsx", ".xls", ".csv", ".ods"]:
                    try:
                        from core.formula_extractor import get_formula_extractor
                        extractor = get_formula_extractor(workspace_id)
                        extracted_formulas = extractor.extract_from_file(
                            file_path=file_path,
                            user_id=user_id,
                            auto_store=True
                        )
                        formula_stats = [
                            {"name": f["name"], "expression": f["expression"], "domain": f["domain"]}
                            for f in extracted_formulas
                        ]
                        logger.info(f"Extracted {len(formula_stats)} formulas from {file_path}")
                    except Exception as fe:
                        logger.warning(f"Formula extraction failed for {file_path}: {fe}")

                # 2. Extract and store knowledge
                text_content = parse_result.get("content", "")
                if not text_content: return {"error": "No content extracted from file"}
                
                doc_id = f"agent_file_{os.path.basename(file_path)}_{datetime.now(timezone.utc).timestamp()}"
                source = f"agent_file:{os.path.basename(file_path)}"
                
                result = await ingestion_manager.process_document(
                    text=text_content,
                    doc_id=doc_id,
                    source=source,
                    user_id=user_id,
                    workspace_id=workspace_id
                )
                
                return {
                    "success": True, 
                    "file_stats": {
                        "pages": parse_result.get("page_count"),
                        "chars": parse_result.get("total_chars"),
                        "tables_found": len(parse_result.get("tables", [])),
                        "formulas_extracted": len(formula_stats)
                    },
                    "extracted_formulas": formula_stats,
                    "knowledge_stats": result
                }

            elif tool_name == "search_formulas":
                from core.formula_memory import get_formula_manager
                manager = get_formula_manager(workspace_id=context.get("workspace_id", "default"))
                
                query = arguments.get("query")
                domain = arguments.get("domain")
                user_id = context.get("user_id", "default_user")
                
                if not query: return {"error": "Search query is required"}
                
                results = await asyncio.to_thread(
                    manager.search_formulas,
                    query=query,
                    domain=domain,
                    user_id=user_id
                )
                return {"results": results}

            elif tool_name == "query_knowledge_graph":
                from core.knowledge_ingestion import get_knowledge_ingestion
                ingestion_manager = get_knowledge_ingestion()
                
                query = arguments.get("query")
                mode = arguments.get("mode", "auto")
                user_id = context.get("user_id") if context else "default_user"
                
                if not query: return {"error": "Search query is required"}
                
                result = ingestion_manager.query_graphrag(
                    user_id=user_id,
                    query=query,
                    mode=mode
                )
                return result

            # --- Standardized & Granular Integration Tools ---
            elif tool_name in [
                "update_crm_lead", "create_crm_deal", "update_crm_deal", "update_task", 
                "create_invoice", "push_to_integration", "create_support_ticket", 
                "update_support_ticket", "create_ecommerce_order", "upload_file_to_storage",
                "create_storage_folder", "add_marketing_subscriber", "create_record", "update_record"
            ]:
                from integrations.universal_integration_service import universal_integration_service
                
                if tool_name == "update_crm_lead":
                    platform = arguments.get("platform")
                    record_id = arguments.get("id")
                    data = arguments.get("data", {})
                    return await universal_integration_service.execute(platform, "update", {"entity": "lead", "id": record_id, "data": data}, context=context)
                
                elif tool_name == "create_crm_deal":
                    platform = arguments.get("platform")
                    data = arguments.get("data", arguments)
                    return await universal_integration_service.execute(platform, "create", {"entity": "deal", "data": data}, context=context)
                    
                elif tool_name == "update_crm_deal":
                    platform = arguments.get("platform")
                    record_id = arguments.get("id")
                    data = arguments.get("data", {})
                    return await universal_integration_service.execute(platform, "update", {"entity": "deal", "id": record_id, "data": data}, context=context)
                
                elif tool_name == "update_task":
                    platform = arguments.get("platform")
                    record_id = arguments.get("id")
                    data = arguments.get("data", {})
                    return await universal_integration_service.execute(platform, "update", {"id": record_id, "data": data}, context=context)

                elif tool_name == "create_support_ticket":
                    platform = arguments.get("platform")
                    return await universal_integration_service.execute(platform, "create", {"data": arguments}, context=context)
                
                elif tool_name == "update_support_ticket":
                    platform = arguments.get("platform")
                    record_id = arguments.get("id")
                    return await universal_integration_service.execute(platform, "update", {"id": record_id, "data": arguments.get("data", {})}, context=context)
                
                elif tool_name == "create_ecommerce_order":
                    platform = arguments.get("platform")
                    return await universal_integration_service.execute(platform, "create_order", arguments, context=context)
                
                elif tool_name == "upload_file_to_storage":
                    platform = arguments.get("platform")
                    return await universal_integration_service.execute(platform, "upload_file", arguments, context=context)
                
                elif tool_name == "create_storage_folder":
                    platform = arguments.get("platform")
                    return await universal_integration_service.execute(platform, "create_folder", arguments, context=context)
                
                elif tool_name == "add_marketing_subscriber":
                    platform = arguments.get("platform")
                    return await universal_integration_service.execute(platform, "add_subscriber", arguments, context=context)

                elif tool_name == "create_invoice":
                    platform = arguments.get("platform")
                    return await universal_integration_service.execute(platform, "create_invoice", arguments, context=context)
                
                elif tool_name == "create_record":
                    return await universal_integration_service.execute(arguments.get("service"), "create", {"entity": arguments.get("entity"), "data": arguments.get("data", {})}, context=context)
                
                elif tool_name == "update_record":
                    return await universal_integration_service.execute(arguments.get("service"), "update", {"entity": arguments.get("entity"), "id": arguments.get("id"), "data": arguments.get("data", {})}, context=context)
                
                elif tool_name == "push_to_integration":
                    return await universal_integration_service.execute(arguments.get("service"), arguments.get("action"), arguments.get("params", {}), context=context)

            elif tool_name == "discover_connections":
                from core.connection_service import connection_service
                user_id = context.get("user_id") if context else "default_user"
                conns = connection_service.get_connections(user_id)
                # Filter for active ones and return platform names
                return {"active_integrations": [c["integration_id"] for c in conns if c.get("status") == "active"]}

            elif tool_name == "global_search":
                from integrations.universal_integration_service import universal_integration_service
                query = arguments.get("query")
                platforms = arguments.get("platforms")
                
                if not platforms:
                    from core.connection_service import connection_service
                    user_id = context.get("user_id") if context else "default_user"
                    conns = connection_service.get_connections(user_id)
                    platforms = [c["integration_id"] for c in conns if c.get("status") == "active"]
                
                results = {}

                async def search_task(p):
                    try:
                        return p, await universal_integration_service.search(p, query, context=context)
                    except Exception as e:
                        return p, {"status": "error", "message": str(e)}

                search_results = await asyncio.gather(*[search_task(p) for p in platforms])
                for platform, res in search_results:
                    results[platform] = res
                
                return results


            elif tool_name == "whatsapp_send_template":
                """Send a WhatsApp template message. Useful for marketing and notifications."""
                from core.connection_service import ConnectionService
                conn_service = ConnectionService()
                user_id = context.get("user_id", "default_user")
                
                connections = await conn_service.list_connections(user_id=user_id)
                whatsapp_conn = next((c for c in connections if c.integration_id == "whatsapp"), None)
                
                if not whatsapp_conn:
                    return {"error": "WhatsApp Business not connected."}
                
                creds = whatsapp_conn.credentials or {}
                access_token = creds.get("access_token")
                phone_number_id = creds.get("phone_number_id")
                
                if not access_token or not phone_number_id:
                    return {"error": "WhatsApp credentials incomplete."}
                
                to_number = arguments.get("to")
                template_name = arguments.get("template_name")
                language_code = arguments.get("language", "en")
                components = arguments.get("components", [])
                
                if not to_number or not template_name:
                    return {"error": "Both 'to' and 'template_name' are required."}
                
                try:
                    async with httpx.AsyncClient() as client:
                        response = await client.post(
                            f"https://graph.facebook.com/v18.0/{phone_number_id}/messages",
                            headers={
                                "Authorization": f"Bearer {access_token}",
                                "Content-Type": "application/json"
                            },
                            json={
                                "messaging_product": "whatsapp",
                                "to": to_number,
                                "type": "template",
                                "template": {
                                    "name": template_name,
                                    "language": {"code": language_code},
                                    "components": components
                                }
                            }
                        )
                        
                        if response.status_code == 200:
                            result = response.json()
                            return {"success": True, "message_id": result.get("messages", [{}])[0].get("id")}
                        else:
                            return {"error": f"WhatsApp API error: {response.text}"}
                except Exception as e:
                    return {"error": f"Failed to send WhatsApp template: {str(e)}"}

            elif tool_name == "whatsapp_list_templates":
                """List available WhatsApp message templates for this business."""
                from core.connection_service import ConnectionService
                conn_service = ConnectionService()
                user_id = context.get("user_id", "default_user")
                
                connections = await conn_service.list_connections(user_id=user_id)
                whatsapp_conn = next((c for c in connections if c.integration_id == "whatsapp"), None)
                
                if not whatsapp_conn:
                    return {"error": "WhatsApp Business not connected."}
                
                creds = whatsapp_conn.credentials or {}
                access_token = creds.get("access_token")
                waba_id = creds.get("waba_id")
                
                if not access_token or not waba_id:
                    return {"error": "WhatsApp credentials incomplete."}
                
                try:
                    async with httpx.AsyncClient() as client:
                        response = await client.get(
                            f"https://graph.facebook.com/v18.0/{waba_id}/message_templates",
                            params={"access_token": access_token}
                        )
                        
                        if response.status_code == 200:
                            data = response.json()
                            templates = [
                                {"name": t.get("name"), "status": t.get("status"), "category": t.get("category")}
                                for t in data.get("data", [])
                            ]
                            return {"templates": templates}
                        else:
                            return {"error": f"WhatsApp API error: {response.text}"}
                except Exception as e:
                    return {"error": f"Failed to list WhatsApp templates: {str(e)}"}

            # --- Fallbacks & Discovery ---
            elif tool_name == "call_integration":
                from integrations.universal_integration_service import universal_integration_service
                return await universal_integration_service.execute(arguments.get("service"), arguments.get("action"), arguments.get("params", {}), context=context)

            elif tool_name == "list_integrations":
                from integrations.universal_integration_service import NATIVE_INTEGRATIONS
                return {"native_integrations": sorted(list(NATIVE_INTEGRATIONS)), "native_count": len(NATIVE_INTEGRATIONS)}

        # Unknown MCP server - fail explicitly. External servers registered
        # through the real P6 client live in core.mcp_service; dispatch there
        # before declaring the tool unimplemented (the two registries used to
        # be disconnected, so a successfully registered external tool could be
        # discovered but never executed).
        if server_id:
            try:
                from core.mcp_service import mcp_service as core_mcp

                if server_id in core_mcp.external_clients:
                    return await core_mcp.call_external_tool(
                        server_id, tool_name, arguments)
            except Exception as exc:  # noqa: BLE001
                logger.error("External MCP tool %s/%s failed: %s",
                             server_id, tool_name, exc)
                return {"error": f"External MCP tool failed: {exc}",
                        "status": "error"}
        return {"error": f"Tool '{tool_name}' on server '{server_id}' is not implemented.", "status": "not_implemented"}

    async def execute_entity_tool(
        self,
        entity_context: Dict[str, Any],
        skill_name: str,
        arguments: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        Execute tool with entity context.

        Entity-aware wrapper that injects entity data into arguments
        and calls execute_tool() with augmented context.

        Args:
            entity_context: Dict with entity_id, entity_type_slug, tenant_id, agent_id, entity_data
            skill_name: Tool/skill name to execute
            arguments: Tool execution arguments

        Returns:
            Dict with result and entity metadata
        """
        from dataclasses import dataclass, field
        from typing import Optional

        @dataclass
        class EntityContext:
            """Type-safe entity context dataclass."""
            entity_id: str
            entity_type_slug: str
            tenant_id: str
            agent_id: str
            entity_data: Dict[str, Any] = field(default_factory=dict)
            workspace_id: Optional[str] = None

            def to_dict(self) -> Dict[str, Any]:
                """Convert to dictionary for API passing."""
                return {
                    "entity_id": self.entity_id,
                    "entity_type_slug": self.entity_type_slug,
                    "tenant_id": self.tenant_id,
                    "agent_id": self.agent_id,
                    "entity_data": self.entity_data,
                    "workspace_id": self.workspace_id
                }

        # Validate required fields
        try:
            entity_ctx = EntityContext(
                entity_id=entity_context["entity_id"],
                entity_type_slug=entity_context["entity_type_slug"],
                tenant_id=entity_context["tenant_id"],
                agent_id=entity_context.get("agent_id", ""),
                entity_data=entity_context.get("entity_data", {}),
                workspace_id=entity_context.get("workspace_id")
            )
        except KeyError as e:
            logger.error(f"Missing required field in entity_context: {e}")
            return {
                "error": f"Invalid entity context: missing {e}",
                "status": "error"
            }

        # Inject entity data into arguments (entity.{field} references)
        augmented_arguments = self._inject_entity_context(
            arguments, entity_ctx
        )

        # Build context for execution
        execution_context = entity_ctx.to_dict()
        execution_context["is_entity_bound"] = True

        # Route to local-tools server for entity-bound skills
        try:
            result = await self.execute_tool(
                "local-tools",
                skill_name,
                augmented_arguments,
                execution_context
            )

            logger.info(
                f"Entity-bound tool executed: {skill_name} on "
                f"entity {entity_ctx.entity_id} (type: {entity_ctx.entity_type_slug})"
            )

            return {
                "result": result,
                "entity_id": entity_ctx.entity_id,
                "entity_type": entity_ctx.entity_type_slug,
                "status": "success"
            }

        except Exception as e:
            logger.error(
                f"Entity-bound tool execution failed: {skill_name} on "
                f"entity {entity_ctx.entity_id}: {e}"
            )
            return {
                "error": str(e),
                "entity_id": entity_ctx.entity_id,
                "entity_type": entity_ctx.entity_type_slug,
                "status": "error"
            }

    def check_entity_skill_permission(
        self,
        tenant_id: str,
        entity_type: str,
        skill_id: str
    ) -> Dict[str, Any]:
        """
        Check if skill is allowed on entity type.

        Delegates to EntitySkillService.check_skill_permission()
        with 5-minute TTL caching for performance.

        Args:
            tenant_id: Tenant UUID
            entity_type: Entity type slug (e.g., "vendor", "invoice")
            skill_id: Skill UUID

        Returns:
            Dict with allowed (bool), reason (str), skill_name (str)
        """
        import time
        from core.entity_skill_service import get_entity_skill_service

        # Cache key
        cache_key = f"entity_skill_perm:{tenant_id}:{entity_type}:{skill_id}"

        # Check cache (5-minute TTL)
        if hasattr(self, '_permission_cache'):
            cached = self._permission_cache.get(cache_key)
            if cached:
                timestamp, result = cached
                if time.time() - timestamp < 300:  # 5 minutes
                    logger.debug(f"Cache hit for {cache_key}")
                    return result

        # Delegate to EntitySkillService
        try:
            skill_service = get_entity_skill_service()
            permission = skill_service.check_skill_permission(
                tenant_id, entity_type, skill_id
            )

            # Add skill_name if available
            from core.database import SessionLocal
            from core.models import Skill

            with SessionLocal() as db:
                skill = db.query(Skill).filter(Skill.id == skill_id).first()
                if skill:
                    permission["skill_name"] = skill.name

            # Cache result
            if not hasattr(self, '_permission_cache'):
                self._permission_cache = {}

            self._permission_cache[cache_key] = (time.time(), permission)

            return permission

        except Exception as e:
            logger.error(f"Failed to check entity skill permission: {e}")
            return {
                "allowed": False,
                "reason": f"Permission check failed: {str(e)}",
                "skill_name": None
            }

    def _inject_entity_context(
        self,
        arguments: Dict[str, Any],
        entity_context: Any
    ) -> Dict[str, Any]:
        """
        Inject entity data into arguments.

        Replaces entity.{field} references with actual entity data.

        Args:
            arguments: Original tool arguments
            entity_context: EntityContext object with entity_data

        Returns:
            Augmented arguments with entity data injected
        """
        augmented = {}

        for key, value in arguments.items():
            if isinstance(value, str) and value.startswith("entity."):
                # Extract field path (e.g., "entity.email" -> "email")
                field_path = value[7:]  # Remove "entity." prefix

                # Fetch from entity_data using dot notation
                field_value = self._get_nested_field(
                    entity_context.entity_data, field_path
                )

                augmented[key] = field_value
            else:
                augmented[key] = value

        return augmented

    def _get_nested_field(
        self,
        data: Dict[str, Any],
        field_path: str
    ) -> Any:
        """
        Get nested field from dictionary using dot notation.

        Args:
            data: Source dictionary
            field_path: Dot-separated field path (e.g., "properties.email")

        Returns:
            Field value or None if not found
        """
        keys = field_path.split(".")
        value = data

        for key in keys:
            if isinstance(value, dict):
                value = value.get(key)
            else:
                return None

        return value

    async def web_search(
        self,
        query: str = None,
        tenant_id: Optional[str] = None,
        *,
        evidence_only: bool = False,
        include_domains: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """
        Performs a web search using available search APIs or MCP servers.
        Supports BYOK - checks tenant-specific Tavily key first, then falls back to env var.

        Keyword-only ``evidence_only`` requests a source-grounded Tavily
        payload (no synthesized answer, published dates, bounded result set)
        and keeps the query out of logs. ``include_domains`` narrows that
        search to a caller-validated, bounded domain allowlist.
        """
        if evidence_only:
            logger.info(f"Performing evidence-only web search (tenant: {tenant_id})")
        else:
            logger.info(f"Performing web search for: {query} (tenant: {tenant_id})")
        
        # Priority 1: Check for tenant-specific BYOK Tavily key
        tavily_api_key = None
        if tenant_id:
            try:
                byok_manager = get_byok_manager()
                tavily_api_key = byok_manager.get_tenant_api_key(tenant_id, "tavily")
                if tavily_api_key:
                    logger.info(f"Using BYOK Tavily key for tenant {tenant_id}")
            except Exception as e:
                logger.warning(f"Failed to get BYOK Tavily key: {e}")
        
        # Priority 2: Fall back to environment variable (platform-wide key)
        if not tavily_api_key:
            tavily_api_key = os.getenv("TAVILY_API_KEY")
        
        # If we have a Tavily API key, use it
        if tavily_api_key:
            unavailable = {
                "query": query,
                "results": [],
                "answer": None,
                "error": "Web search is temporarily unavailable. Please try again later.",
            }
            try:
                async with httpx.AsyncClient() as client:
                    if evidence_only:
                        search_payload = {
                            "query": query,
                            "include_answer": False,
                            "include_published_date": True,
                            "max_results": 5,
                        }
                        if include_domains:
                            search_payload["include_domains"] = list(include_domains)
                            search_payload["include_domains_mode"] = "restrict"
                        request_kwargs = {
                            "json": search_payload,
                            "headers": {"Authorization": f"Bearer {tavily_api_key}"},
                            "timeout": 10.0,
                        }
                    else:
                        search_payload = {
                            "api_key": tavily_api_key,
                            "query": query,
                            "include_answer": True
                        }
                        request_kwargs = {
                            "json": search_payload,
                            "timeout": 10.0,
                        }
                    response = await client.post(
                        "https://api.tavily.com/search",
                        **request_kwargs,
                    )
                    if response.status_code == 200:
                        return response.json()
                    if response.status_code in (401, 403):
                        # A key that is PRESENT but rejected must not read as
                        # "not configured" — that sent live debugging (and
                        # the agent's own error reporting) down the wrong
                        # path while every search silently returned nothing.
                        logger.error(
                            f"Tavily rejected the API key (HTTP {response.status_code}) "
                            "- key is invalid or expired"
                        )
                        return {
                            "query": query,
                            "results": [],
                            "answer": None,
                            "error": (
                                f"Tavily rejected the configured API key "
                                f"(HTTP {response.status_code}) - the key is "
                                "invalid or expired."
                            ),
                        }
                    if evidence_only:
                        logger.error(
                            "Tavily evidence-only search failed (HTTP %s)",
                            response.status_code,
                        )
                        return unavailable
            except Exception as e:
                if evidence_only:
                    logger.error("Tavily evidence-only search failed")
                    return unavailable
                logger.error(f"Tavily search failed: {e}")

        # No search API key configured - return empty results with error
        logger.warning("No search API key (TAVILY_API_KEY) configured. Search unavailable.")
        return {
            "query": query,
            "results": [],
            "answer": None,
            "error": "Web search is not configured. Please add a Tavily API key in Settings > AI Intelligence (BYOK)."
        }

    async def web_fetch(self, query: str = None, tenant_id: Optional[str] = None) -> Dict[str, Any]:
        """
        Read the content of a specific website URL — the lightweight
        "browser leg" for chat/agents that need to check a page (a lead's
        website, a docs page) without the full maturity-gated Playwright
        browser_tool. Extracts the first URL from the query, pulls readable
        content via Tavily Extract (same BYOK/env key as web_search), and
        falls back to a direct HTTP fetch + tag strip when Tavily fails or
        no key is configured.
        """
        url = _extract_first_url(query or "")
        if not url:
            return {
                "query": query,
                "url": None,
                "content": "",
                "error": "No URL found in the request — provide the full website address (https://...).",
            }
        logger.info(f"Fetching website content for: {url} (tenant: {tenant_id})")

        # Same key resolution order as web_search: tenant BYOK, then env.
        tavily_api_key = None
        if tenant_id:
            try:
                byok_manager = get_byok_manager()
                tavily_api_key = byok_manager.get_tenant_api_key(tenant_id, "tavily")
            except Exception as e:
                logger.warning(f"Failed to get BYOK Tavily key: {e}")
        if not tavily_api_key:
            tavily_api_key = os.getenv("TAVILY_API_KEY")

        if tavily_api_key:
            try:
                async with httpx.AsyncClient() as client:
                    response = await client.post(
                        "https://api.tavily.com/extract",
                        json={"api_key": tavily_api_key, "urls": [url]},
                        timeout=12.0,
                    )
                    if response.status_code == 200:
                        payload = response.json() or {}
                        results = payload.get("results") or []
                        first = (results[0] if results
                                 and isinstance(results[0], dict) else {})
                        content = str(first.get("raw_content") or "").strip()
                        # The provider reports the URL it actually extracted
                        # from. Preserve THAT source (never relabel it with the
                        # requested URL) so callers can reject a wrong page.
                        extracted_url = str(first.get("url") or "").strip()
                        if content and extracted_url:
                            return {
                                "url": extracted_url,
                                "content": content[:20000],
                                "source": "tavily_extract",
                            }
                        if content:
                            logger.warning(
                                "Tavily extract returned content without a "
                                "source URL for %s; refusing unattributed "
                                "page evidence", url)
                        else:
                            failed = payload.get("failed_results") or []
                            logger.warning(f"Tavily extract returned no content for {url}: {failed[:1]}")
            except Exception as e:
                logger.warning(f"Tavily extract failed for {url}: {e}")

        # Fallback: direct fetch + naive readable-text extraction. Enough for
        # server-rendered sites (most company websites); JS-only sites will
        # come back thin — callers see the truncation, not a fake success.
        try:
            async with httpx.AsyncClient(
                follow_redirects=True,
                headers={"User-Agent": "Mozilla/5.0 (compatible; AtomAgent/1.0)"},
                timeout=12.0,
            ) as client:
                response = await client.get(url)
                response.raise_for_status()
                content_type = response.headers.get("content-type", "")
                if "html" in content_type or "text" in content_type or not content_type:
                    text = _html_to_text(response.text)
                    # _html_to_text strips <a href> — without this the model
                    # reads a search-results page's TEXT but never sees the
                    # result URLs, and had to invent one (live 2026-09-08:
                    # fabricated /products/<model-number> straight into a
                    # customer quote email). Links ride along as a list.
                    links = _extract_page_links(response.text, str(response.url))
                    if links:
                        text = (
                            text[:16000]
                            + "\n\nLinks on this page:\n"
                            + "\n".join(f"- {l}" for l in links)
                        )
                    return {
                        "url": str(response.url),
                        "content": text[:20000],
                        "source": "direct_fetch",
                    }
                return {
                    "url": url,
                    "content": "",
                    "source": "direct_fetch",
                    "error": f"Unsupported content type: {content_type}",
                }
        except Exception as e:
            logger.warning(f"Direct fetch failed for {url}: {e}")
            return {"url": url, "content": "", "error": f"Could not fetch {url}: {e}"}


_URL_RE = re.compile(r"https?://[^\s\"'<>)\]]+|(?<![\w@.])[a-z0-9-]+\.(?:com|ca|org|net|io|co|ai|dev|info|biz|us|uk|de|fr|au|in)(?:/[^\s\"'<>)\]]*)?", re.IGNORECASE)


def _extract_first_url(text: str) -> Optional[str]:
    """First URL in free text. Bare domains (wfsltd.ca) get https:// added —
    the chat planner passes queries like 'check the website wfsltd.ca'."""
    m = _URL_RE.search(text or "")
    if not m:
        return None
    url = m.group(0).rstrip(".,;:!?")
    if not url.lower().startswith(("http://", "https://")):
        url = f"https://{url}"
    return url


def _html_to_text(html: str) -> str:
    """Crude but bounded HTML → text: drop script/style blocks and tags,
    collapse whitespace. Only for prompt injection — never for display."""
    text = re.sub(r"(?is)<(script|style|noscript|svg|head)[^>]*>.*?</\1>", " ", html or "")
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = (
        text.replace("&nbsp;", " ")
        .replace("&amp;", "&")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&quot;", '"')
        .replace("&#39;", "'")
    )
    return re.sub(r"\s+", " ", text).strip()


_PAGE_LINK_RE = re.compile(
    r'<a\b[^>]*?href=["\']([^"\']+)["\'][^>]*>(.*?)</a>',
    re.IGNORECASE | re.DOTALL,
)


def _extract_page_links(html: str, base_url: str, limit: int = 40) -> List[str]:
    """Absolute hrefs (with anchor text) from an HTML page, de-duplicated,
    order-stable. Bounded for prompt injection."""
    from urllib.parse import urljoin

    links: List[str] = []
    seen = set()
    for m in _PAGE_LINK_RE.finditer(html or ""):
        href = (m.group(1) or "").strip()
        if not href or href.startswith(("mailto:", "tel:", "javascript:", "#")):
            continue
        try:
            absolute = urljoin(base_url, href)
        except Exception:  # noqa: BLE001 — a malformed href is not fatal
            continue
        if absolute in seen:
            continue
        seen.add(absolute)
        anchor = re.sub(r"(?s)<[^>]+>", " ", m.group(2) or "")
        anchor = re.sub(r"\s+", " ", anchor).strip()[:80]
        links.append(f"{absolute}" + (f" - {anchor}" if anchor else ""))
        if len(links) >= limit:
            break
    return links


# Singleton instance
mcp_service = MCPService()
