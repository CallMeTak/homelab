"""MCP tool registrations for Pixieset Studio and Gallery APIs."""

from __future__ import annotations

import json
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from pixieset_mcp.client import (
    ApiSurface,
    PixiesetClient,
    PixiesetError,
    validate_currency,
    validate_custom_path,
    validate_date,
    validate_numeric_id,
    validate_prefixed_id,
    validate_safe_id,
    validate_timezone,
    validate_year_month,
)

READ_ONLY_ANNOTATIONS = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=True,
)

WRITE_ANNOTATIONS = ToolAnnotations(
    readOnlyHint=False,
    destructiveHint=False,
    idempotentHint=False,
    openWorldHint=True,
)

DESTRUCTIVE_ANNOTATIONS = ToolAnnotations(
    readOnlyHint=False,
    destructiveHint=True,
    idempotentHint=False,
    openWorldHint=True,
)

TEMPLATE_PREFIXES: dict[str, str] = {
    "emails": "et_",
    "contracts": "ct_",
    "invoices": "itp_",
    "questionnaires": "qt_",
    "quotes": "qp_",
}


async def _call(coro: Any) -> dict[str, Any]:
    """Run a Pixieset client coroutine and normalize errors into structured dicts."""
    try:
        result = await coro
        if isinstance(result, dict):
            return result
        return {"data": result}
    except PixiesetError as exc:
        return exc.to_dict()


def register_tools(
    mcp: MCPServer,
    client: PixiesetClient,
    *,
    allow_writes: bool,
    allow_custom_requests: bool = True,
) -> None:
    """Register Pixieset Studio and Gallery MCP tools on the server."""

    # ------------------------------------------------------------------
    # Authentication & System
    # ------------------------------------------------------------------

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def verify_pixieset_auth() -> dict[str, Any]:
        """Verify active Pixieset session authentication for both Studio and Gallery APIs."""
        studio_ok = False
        gallery_ok = False
        studio_error: dict[str, Any] | None = None
        gallery_error: dict[str, Any] | None = None

        try:
            await client.request("studio", "GET", "/notifications/all")
            studio_ok = True
        except PixiesetError as exc:
            studio_error = exc.to_dict()

        try:
            await client.request("gallery", "GET", "/data/bootstrap")
            gallery_ok = True
        except PixiesetError as exc:
            gallery_error = exc.to_dict()

        result: dict[str, Any] = {
            "studio_authenticated": studio_ok,
            "gallery_authenticated": gallery_ok,
            "studio_error": studio_error,
            "gallery_error": gallery_error,
            "writes_enabled": allow_writes,
            "session": client.get_session_summary(),
        }
        if not (studio_ok and gallery_ok):
            result["session_login_url"] = client._settings.session_login_url
        return result

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def get_studio_notifications() -> dict[str, Any]:
        """Get all Pixieset Studio notifications (GET /notifications/all)."""
        return await _call(client.request("studio", "GET", "/notifications/all"))

    if allow_custom_requests:

        @mcp.tool(annotations=WRITE_ANNOTATIONS if allow_writes else READ_ONLY_ANNOTATIONS)
        async def pixieset_custom_request(
            surface: ApiSurface,
            path: str,
            method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"] = "GET",
            params: dict[str, Any] | None = None,
            json_body: dict[str, Any] | None = None,
        ) -> dict[str, Any]:
            """Send a custom authenticated request to the Pixieset Studio or Gallery API.

            Use this tool to test newly discovered or undocumented Pixieset endpoints
            before dedicated tools exist. Paths starting with '/api/' resolve against the
            surface origin; all other paths resolve under '/api/v1'.

            Args:
                surface: Target API surface ('studio' or 'gallery').
                path: Relative API path starting with '/' (for example '/collections/123/galleries' or '/api/v2/...').
                method: HTTP method ('GET', 'POST', 'PUT', 'PATCH', 'DELETE'). Non-GET methods require PIXIESET_ALLOW_WRITES=true.
                params: Optional query parameters.
                json_body: Optional JSON request body for write methods.
            """
            method_upper = method.upper()
            if method_upper != "GET" and not allow_writes:
                return {
                    "ok": False,
                    "error": "writes_disabled",
                    "message": "Write methods are disabled (PIXIESET_ALLOW_WRITES=false).",
                }
            try:
                safe_path = validate_custom_path(path)
            except PixiesetError as exc:
                return exc.to_dict()
            return await _call(
                client.request(
                    surface,
                    method_upper,
                    safe_path,
                    params=params,
                    json_body=json_body,
                )
            )

    # ------------------------------------------------------------------
    # Studio API: Clients & CRM
    # ------------------------------------------------------------------

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def list_clients(
        page: int = 1,
        per_page: int = 25,
        types: str | None = None,
    ) -> dict[str, Any]:
        """List Pixieset Studio clients and leads.

        Args:
            page: 1-indexed page number.
            per_page: Number of clients per page (1-100).
            types: Optional comma-separated filter such as 'client', 'lead', or 'client,lead'.
        """
        return await _call(
            client.request(
                "studio",
                "GET",
                "/clients/",
                params={"page": page, "per_page": per_page, "types": types},
            )
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def get_client(client_id: str) -> dict[str, Any]:
        """Get detailed information for a single client by ID (prefix 'cl_')."""
        try:
            cid = validate_prefixed_id(client_id, "cl_", "client_id")
        except PixiesetError as exc:
            return exc.to_dict()
        return await _call(client.request("studio", "GET", f"/clients/{cid}"))

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def search_clients(
        query: str,
        types: Literal["all", "client", "lead"] = "all",
        page: int = 1,
        page_size: int = 25,
    ) -> dict[str, Any]:
        """Search Pixieset Studio clients and leads by name, email, or keyword."""
        return await _call(
            client.request(
                "studio",
                "GET",
                "/clients/search",
                params={"q": query, "types": types, "page": page, "pageSize": page_size},
            )
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def get_client_collections(
        client_id: str,
        page: int = 1,
        page_size: int = 25,
    ) -> dict[str, Any]:
        """Get gallery collections associated with a specific client (prefix 'cl_')."""
        try:
            cid = validate_prefixed_id(client_id, "cl_", "client_id")
        except PixiesetError as exc:
            return exc.to_dict()
        return await _call(
            client.request(
                "studio",
                "GET",
                f"/clients/{cid}/cgCollections/",
                params={"page": page, "page_size": page_size},
            )
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def get_client_documents(
        client_id: str,
        expand: str | None = None,
        page: int = 1,
    ) -> dict[str, Any]:
        """Get all Studio documents (contracts, invoices, questionnaires) for a client."""
        try:
            cid = validate_prefixed_id(client_id, "cl_", "client_id")
        except PixiesetError as exc:
            return exc.to_dict()
        return await _call(
            client.request(
                "studio",
                "GET",
                f"/clients/{cid}/documents",
                params={"expand": expand, "page": page},
            )
        )

    # ------------------------------------------------------------------
    # Studio API: Sessions & Booking
    # ------------------------------------------------------------------

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def list_session_types() -> dict[str, Any]:
        """List all photography session types with pricing, scheduling, and template config."""
        return await _call(client.request("studio", "GET", "/session_types/"))

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def get_session_type(session_type_id: str) -> dict[str, Any]:
        """Get details for a specific session type (prefix 'set_')."""
        try:
            stid = validate_prefixed_id(session_type_id, "set_", "session_type_id")
        except PixiesetError as exc:
            return exc.to_dict()
        return await _call(client.request("studio", "GET", f"/session_types/{stid}"))

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def check_day_availability(
        session_type_id: str,
        date: str,
        timezone: str,
    ) -> dict[str, Any]:
        """Check booking availability for a session type on a specific day.

        Args:
            session_type_id: Session type ID (prefix 'set_').
            date: Date in YYYY-MM-DD (or YYYY-M-D) format.
            timezone: IANA timezone such as 'America/New_York' or 'Europe/London'.
        """
        try:
            stid = validate_prefixed_id(session_type_id, "set_", "session_type_id")
            d = validate_date(date)
            tz = validate_timezone(timezone)
        except PixiesetError as exc:
            return exc.to_dict()
        return await _call(
            client.request("studio", "GET", f"/session_types/{stid}/check-day-avail/{d}-{tz}")
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def check_month_availability(
        session_type_id: str,
        year_month: str,
        timezone: str,
    ) -> dict[str, Any]:
        """Check booking availability for a session type across a month.

        Args:
            session_type_id: Session type ID (prefix 'set_').
            year_month: Month in YYYY-MM (or YYYY-M) format.
            timezone: IANA timezone such as 'America/New_York' or 'Europe/London'.
        """
        try:
            stid = validate_prefixed_id(session_type_id, "set_", "session_type_id")
            ym = validate_year_month(year_month)
            tz = validate_timezone(timezone)
        except PixiesetError as exc:
            return exc.to_dict()
        return await _call(
            client.request("studio", "GET", f"/session_types/{stid}/check-month-avail/{ym}-{tz}")
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def list_session_type_schedules() -> dict[str, Any]:
        """List all session type availability schedules."""
        return await _call(client.request("studio", "GET", "/session_type_schedules/"))

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def get_schedule_interval_overrides(
        schedule_id: str,
        as_list: bool = False,
    ) -> dict[str, Any]:
        """Get interval overrides for a schedule (prefix 'sch_')."""
        try:
            sid = validate_prefixed_id(schedule_id, "sch_", "schedule_id")
        except PixiesetError as exc:
            return exc.to_dict()
        suffix = "interval_overrides_list/" if as_list else "interval_overrides/"
        return await _call(client.request("studio", "GET", f"/session_type_schedules/{sid}/{suffix}"))

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def list_sessions() -> dict[str, Any]:
        """List all booked sessions with client and session type information."""
        return await _call(client.request("studio", "GET", "/sessions"))

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def get_session_inquiry_count() -> dict[str, Any]:
        """Get the count of pending session inquiries."""
        return await _call(client.request("studio", "GET", "/sessions/inquiry/count"))

    # ------------------------------------------------------------------
    # Studio API: Invoices & Payments
    # ------------------------------------------------------------------

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def list_invoices(
        page: int = 1,
        per_page: int = 25,
        expand: str | None = None,
        timeframe_filter: str | None = None,
        to: str | None = None,
        currency: str | None = None,
        payment_type: Literal["all", "paid", "unpaid", "overdue"] | None = None,
    ) -> dict[str, Any]:
        """List invoices with optional filtering and pagination.

        Note: Monetary amounts in responses are in the smallest currency unit (e.g. cents/pence).
        """
        cur = None
        if currency is not None:
            try:
                cur = validate_currency(currency)
            except PixiesetError as exc:
                return exc.to_dict()
        return await _call(
            client.request(
                "studio",
                "GET",
                "/invoices/",
                params={
                    "page": page,
                    "per_page": per_page,
                    "expand": expand,
                    "timeframe_filter": timeframe_filter,
                    "to": to,
                    "currency": cur,
                    "payment_type": payment_type,
                },
            )
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def get_invoice(
        invoice_id: str,
        expand: str | None = "all",
    ) -> dict[str, Any]:
        """Get details for a specific invoice (prefix 'in_'). Amounts are in smallest currency unit."""
        try:
            iid = validate_prefixed_id(invoice_id, "in_", "invoice_id")
        except PixiesetError as exc:
            return exc.to_dict()
        return await _call(
            client.request("studio", "GET", f"/invoices/{iid}", params={"expand": expand})
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def get_invoice_summary(
        timeframe_filter: str | None = None,
        to: str | None = None,
        currency: str | None = None,
        payment_type: Literal["all", "paid", "unpaid", "overdue"] | None = None,
    ) -> dict[str, Any]:
        """Get aggregate invoice summary statistics for a timeframe and currency."""
        cur = None
        if currency is not None:
            try:
                cur = validate_currency(currency)
            except PixiesetError as exc:
                return exc.to_dict()
        return await _call(
            client.request(
                "studio",
                "GET",
                "/invoices/invoice_summary",
                params={
                    "timeframe_filter": timeframe_filter,
                    "to": to,
                    "currency": cur,
                    "payment_type": payment_type,
                },
            )
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def list_invoice_currencies() -> dict[str, Any]:
        """List all currencies supported for Pixieset Studio invoicing."""
        return await _call(client.request("studio", "GET", "/invoices/currencies/list"))

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def list_payments(
        page: int = 1,
        page_size: int = 25,
        expand: str | None = None,
        client_id: str | None = None,
        timeframe_filter: str | None = None,
        to: str | None = None,
        transaction_date_to: str | None = None,
    ) -> dict[str, Any]:
        """List invoice payments across the studio, optionally filtered by client_id ('cl_')."""
        cid = None
        if client_id is not None:
            try:
                cid = validate_prefixed_id(client_id, "cl_", "client_id")
            except PixiesetError as exc:
                return exc.to_dict()
        return await _call(
            client.request(
                "studio",
                "GET",
                "/invoices/payments/list/",
                params={
                    "page": page,
                    "page_size": page_size,
                    "expand": expand,
                    "client_id": cid,
                    "timeframe_filter": timeframe_filter,
                    "to": to,
                    "transaction_date_to": transaction_date_to,
                },
            )
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def get_payment(
        invoice_id: str,
        payment_id: str,
        expand: str | None = "client",
    ) -> dict[str, Any]:
        """Get details for a specific payment ('ip_') on an invoice ('in_')."""
        try:
            iid = validate_prefixed_id(invoice_id, "in_", "invoice_id")
            pid = validate_prefixed_id(payment_id, "ip_", "payment_id")
        except PixiesetError as exc:
            return exc.to_dict()
        return await _call(
            client.request(
                "studio",
                "GET",
                f"/invoices/{iid}/payments/{pid}/",
                params={"expand": expand},
            )
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def get_disputed_payments_count() -> dict[str, Any]:
        """Get the count and total amount of disputed payments that need a response."""
        return await _call(
            client.request("studio", "GET", "/invoices/payments/disputed,needs-response/count")
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def get_client_invoice_currencies(client_id: str) -> dict[str, Any]:
        """List currencies used in invoices for a specific client ('cl_')."""
        try:
            cid = validate_prefixed_id(client_id, "cl_", "client_id")
        except PixiesetError as exc:
            return exc.to_dict()
        return await _call(
            client.request("studio", "GET", "/invoices_summary/currencies", params={"client_id": cid})
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def get_client_invoice_totals(currency: str, client_id: str) -> dict[str, Any]:
        """Get invoice totals (paid, unpaid, overdue) for a client in a specific currency."""
        try:
            cur = validate_currency(currency)
            cid = validate_prefixed_id(client_id, "cl_", "client_id")
        except PixiesetError as exc:
            return exc.to_dict()
        return await _call(
            client.request(
                "studio",
                "GET",
                f"/invoices_summary/totals/{cur}",
                params={"client_id": cid},
            )
        )

    # ------------------------------------------------------------------
    # Studio API: Contracts & Questionnaires
    # ------------------------------------------------------------------

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def list_contracts(
        page: int = 1,
        per_page: int = 25,
        expand: str | None = None,
    ) -> dict[str, Any]:
        """List client contracts (expand may be 'client' or 'all')."""
        return await _call(
            client.request(
                "studio",
                "GET",
                "/contracts/",
                params={"page": page, "per_page": per_page, "expand": expand},
            )
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def get_contract(contract_id: str, expand: str | None = "all") -> dict[str, Any]:
        """Get details, rendered HTML, and signatures for a contract (prefix 'co_')."""
        try:
            cid = validate_prefixed_id(contract_id, "co_", "contract_id")
        except PixiesetError as exc:
            return exc.to_dict()
        return await _call(
            client.request("studio", "GET", f"/contracts/{cid}", params={"expand": expand})
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def list_questionnaires(
        expand: str | None = "client",
        page: int = 1,
        per_page: int = 25,
    ) -> dict[str, Any]:
        """List client questionnaires."""
        return await _call(
            client.request(
                "studio",
                "GET",
                "/questionnaires/",
                params={"expand": expand, "page": page, "per_page": per_page},
            )
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def get_questionnaire(questionnaire_id: str) -> dict[str, Any]:
        """Get details and client responses for a questionnaire (prefix 'qu_')."""
        try:
            qid = validate_prefixed_id(questionnaire_id, "qu_", "questionnaire_id")
        except PixiesetError as exc:
            return exc.to_dict()
        return await _call(client.request("studio", "GET", f"/questionnaires/{qid}"))

    # ------------------------------------------------------------------
    # Studio API: Conversations & Messaging
    # ------------------------------------------------------------------

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def list_conversations(
        client_id: str | None = None,
        page: int = 1,
        page_size: int = 25,
        include_messages: bool | None = None,
        message_status: str | None = None,
    ) -> dict[str, Any]:
        """List client conversations, optionally filtered by client_id ('cl_') or message_status."""
        cid = None
        if client_id is not None:
            try:
                cid = validate_prefixed_id(client_id, "cl_", "client_id")
            except PixiesetError as exc:
                return exc.to_dict()
        params: dict[str, Any] = {
            "client_id": cid,
            "page": page,
            "page_size": page_size,
            "message_status": message_status,
        }
        if include_messages is not None:
            params["message"] = "true" if include_messages else "false"
        return await _call(client.request("studio", "GET", "/conversations/", params=params))

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def get_conversation(
        conversation_id: str,
        include_messages: bool = True,
    ) -> dict[str, Any]:
        """Get details and message history for a specific conversation."""
        try:
            cid = validate_safe_id(conversation_id, "conversation_id")
        except PixiesetError as exc:
            return exc.to_dict()
        return await _call(
            client.request(
                "studio",
                "GET",
                f"/conversations/{cid}/",
                params={"messages": "true" if include_messages else "false"},
            )
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def get_unread_messages_count() -> dict[str, Any]:
        """Get the total number of unread messages across all conversations."""
        return await _call(client.request("studio", "GET", "/conversations/unread/count"))

    # ------------------------------------------------------------------
    # Studio API: Coupons & Gift Cards
    # ------------------------------------------------------------------

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def list_coupons(
        page: int = 1,
        status_filter: Literal["all", "active", "disabled", "expired"] = "all",
    ) -> dict[str, Any]:
        """List discount coupons with optional status filter."""
        return await _call(
            client.request(
                "studio",
                "GET",
                "/coupons",
                params={"page": page, "filter": status_filter},
            )
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def get_coupon(coupon_id: str) -> dict[str, Any]:
        """Get details for a specific coupon (prefix 'cou_')."""
        try:
            cid = validate_prefixed_id(coupon_id, "cou_", "coupon_id")
        except PixiesetError as exc:
            return exc.to_dict()
        return await _call(client.request("studio", "GET", f"/coupons/{cid}/"))

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def get_coupon_activity(
        coupon_id: str,
        page: int = 1,
        per_page: int = 25,
    ) -> dict[str, Any]:
        """Get usage history and discount totals for a coupon (prefix 'cou_')."""
        try:
            cid = validate_prefixed_id(coupon_id, "cou_", "coupon_id")
        except PixiesetError as exc:
            return exc.to_dict()
        return await _call(
            client.request(
                "studio",
                "GET",
                f"/coupons/{cid}/activity",
                params={"page": page, "per_page": per_page},
            )
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def list_gift_cards(
        page: int = 1,
        per_page: int = 25,
        status: Literal["all", "active", "redeemed", "expired"] = "all",
    ) -> dict[str, Any]:
        """List studio gift cards."""
        return await _call(
            client.request(
                "studio",
                "GET",
                "/gift_cards",
                params={"page": page, "per_page": per_page, "status": status},
            )
        )

    # ------------------------------------------------------------------
    # Studio API: Templates
    # ------------------------------------------------------------------

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def list_templates(
        template_type: Literal["emails", "contracts", "invoices", "questionnaires", "quotes"],
        page: int = 1,
        per_page: int = 25,
        status: Literal["active", "archived"] | None = None,
    ) -> dict[str, Any]:
        """List Studio templates by type (emails, contracts, invoices, questionnaires, quotes)."""
        return await _call(
            client.request(
                "studio",
                "GET",
                f"/templates/{template_type}",
                params={"page": page, "per_page": per_page, "status": status},
            )
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def get_template(
        template_type: Literal["emails", "contracts", "invoices", "questionnaires", "quotes"],
        template_id: str,
    ) -> dict[str, Any]:
        """Get full details for a Studio template (prefixes: et_, ct_, itp_, qt_, qp_)."""
        expected_prefix = TEMPLATE_PREFIXES[template_type]
        try:
            tid = validate_prefixed_id(template_id, expected_prefix, f"{template_type} template_id")
        except PixiesetError as exc:
            return exc.to_dict()
        return await _call(client.request("studio", "GET", f"/templates/{template_type}/{tid}"))

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def render_email_template(
        template_id: str,
        variables: dict[str, Any] | None = None,
        format: Literal["both", "html", "text"] = "both",
    ) -> dict[str, Any]:
        """Fetch rendered content for an email template (prefix 'et_') with variable values."""
        try:
            tid = validate_prefixed_id(template_id, "et_", "email template_id")
        except PixiesetError as exc:
            return exc.to_dict()
        params: dict[str, Any] = {"format": format}
        if variables is not None:
            params["variables"] = json.dumps(variables, separators=(",", ":"))
        return await _call(
            client.request("studio", "GET", f"/templates/emails/{tid}/fetch_content", params=params)
        )

    # ------------------------------------------------------------------
    # Gallery API: Bootstrap, Collections, Downloads & Favorites
    # ------------------------------------------------------------------

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def get_gallery_bootstrap() -> dict[str, Any]:
        """Get Pixieset Gallery bootstrap configuration, account info, and workspace settings."""
        return await _call(client.request("gallery", "GET", "/data/bootstrap"))

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def list_collections(limit: int = 30, offset: int = 0) -> dict[str, Any]:
        """List Pixieset Gallery collections using limit/offset pagination."""
        return await _call(
            client.request(
                "gallery",
                "GET",
                "/collections",
                params={"limit": limit, "offset": offset},
            )
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def get_collection(
        collection_id: str,
        expand: str | None = None,
    ) -> dict[str, Any]:
        """Get details for a Gallery collection by numeric ID (optional expand='video_cover')."""
        try:
            cid = validate_numeric_id(collection_id, "collection_id")
        except PixiesetError as exc:
            return exc.to_dict()
        return await _call(
            client.request("gallery", "GET", f"/collections/{cid}", params={"expand": expand})
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def get_collection_edit_data(collection_id: str) -> dict[str, Any]:
        """Get editable settings, tags, expiry reminders, and watermark config for a collection."""
        try:
            cid = validate_numeric_id(collection_id, "collection_id")
        except PixiesetError as exc:
            return exc.to_dict()
        return await _call(client.request("gallery", "GET", f"/collections/{cid}/edit"))

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def get_collection_galleries(collection_id: str) -> dict[str, Any]:
        """List all photo/video galleries inside a collection."""
        try:
            cid = validate_numeric_id(collection_id, "collection_id")
        except PixiesetError as exc:
            return exc.to_dict()
        return await _call(client.request("gallery", "GET", f"/collections/{cid}/galleries"))

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def check_collection_before_hooks(
        collection_id: str,
        hook: Literal["before_show", "before_download_settings"] = "before_show",
    ) -> dict[str, Any]:
        """Run a Gallery collection pre-action validation hook (before_show or before_download_settings)."""
        try:
            cid = validate_numeric_id(collection_id, "collection_id")
        except PixiesetError as exc:
            return exc.to_dict()
        return await _call(client.request("gallery", "GET", f"/collections/{cid}/{hook}"))

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def get_collection_clients(collection_id: str) -> dict[str, Any]:
        """Get clients who have access to a Gallery collection."""
        try:
            cid = validate_numeric_id(collection_id, "collection_id")
        except PixiesetError as exc:
            return exc.to_dict()
        return await _call(client.request("gallery", "GET", f"/collections/{cid}/clients"))

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def get_collection_visitor_emails(collection_id: str) -> dict[str, Any]:
        """Get visitor email addresses collected for a Gallery collection."""
        try:
            cid = validate_numeric_id(collection_id, "collection_id")
        except PixiesetError as exc:
            return exc.to_dict()
        return await _call(client.request("gallery", "GET", f"/collections/{cid}/visitor_emails"))

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def get_collection_downloads(
        collection_id: str,
        download_type: Literal["all", "photos", "videos"] = "all",
    ) -> dict[str, Any]:
        """Get download activity for a Gallery collection ('all', 'photos', or 'videos')."""
        try:
            cid = validate_numeric_id(collection_id, "collection_id")
        except PixiesetError as exc:
            return exc.to_dict()
        suffix_map = {
            "all": "downloads/",
            "photos": "photo_downloads",
            "videos": "gallery_video_downloads",
        }
        return await _call(
            client.request("gallery", "GET", f"/collections/{cid}/{suffix_map[download_type]}")
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def get_collection_photo_sharing_links(collection_id: str) -> dict[str, Any]:
        """Get shareable photo links for a Gallery collection."""
        try:
            cid = validate_numeric_id(collection_id, "collection_id")
        except PixiesetError as exc:
            return exc.to_dict()
        return await _call(
            client.request("gallery", "GET", f"/collections/{cid}/photo_sharing_links")
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def get_collection_favorites(collection_id: str) -> dict[str, Any]:
        """Get client favorite selections for a Gallery collection."""
        try:
            cid = validate_numeric_id(collection_id, "collection_id")
        except PixiesetError as exc:
            return exc.to_dict()
        return await _call(client.request("gallery", "GET", f"/collections/{cid}/favorites"))

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def get_starred_photos() -> dict[str, Any]:
        """Get all starred/favorited photos across all Gallery collections."""
        return await _call(client.request("gallery", "GET", "/photos/starred"))

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def list_collections_summary(
        page: int = 1,
        expand: str | None = "photo_count",
    ) -> dict[str, Any]:
        """List lightweight Gallery collection summaries (id, name, status, url_key, photo_count)."""
        return await _call(
            client.request(
                "gallery",
                "GET",
                "/api/web/collections",
                params={"page": page, "expand": expand},
            )
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def get_gallery_set(
        gallery_id: str,
        expand: str | None = None,
    ) -> dict[str, Any]:
        """Get a specific set (gallery) inside a collection, including its photos and videos."""
        try:
            gid = validate_numeric_id(gallery_id, "gallery_id")
        except PixiesetError as exc:
            return exc.to_dict()
        return await _call(
            client.request("gallery", "GET", f"/api/web/galleries/{gid}", params={"expand": expand})
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def list_collection_photos(
        collection_id: str,
        page: int = 1,
    ) -> dict[str, Any]:
        """List photos inside a Gallery collection with set IDs, dimensions, and URLs."""
        try:
            cid = validate_numeric_id(collection_id, "collection_id")
        except PixiesetError as exc:
            return exc.to_dict()
        return await _call(
            client.request("gallery", "GET", f"/collections/{cid}/photos", params={"page": page})
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def get_photos_by_ids(photo_ids: list[str]) -> dict[str, Any]:
        """Get Gallery photo metadata for one or more numeric photo IDs."""
        try:
            validated = [validate_numeric_id(pid, "photo_id") for pid in photo_ids]
        except PixiesetError as exc:
            return exc.to_dict()
        if not validated:
            return {"ok": False, "error": "invalid_arguments", "message": "Provide at least one photo_id."}
        return await _call(
            client.request("gallery", "GET", "/photos", params={"filters[id]": ",".join(validated)})
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def list_watermarks() -> dict[str, Any]:
        """List all configured Gallery watermarks and their IDs."""
        return await _call(client.request("gallery", "GET", "/watermarks"))

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def list_cover_templates() -> dict[str, Any]:
        """List all available Gallery collection cover templates and their IDs."""
        return await _call(client.request("gallery", "GET", "/cover_templates"))

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def get_collection_store_activity(
        collection_id: str,
        page: int = 1,
    ) -> dict[str, Any]:
        """Get store/order activity for a Gallery collection."""
        try:
            cid = validate_numeric_id(collection_id, "collection_id")
        except PixiesetError as exc:
            return exc.to_dict()
        return await _call(
            client.request(
                "gallery",
                "GET",
                f"/collections/{cid}/get_store_activity/",
                params={"page": page},
            )
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def list_gallery_marketing_contacts(
        collection_id: str | None = None,
        page: int = 1,
    ) -> dict[str, Any]:
        """List Gallery marketing contacts, optionally filtered by numeric collection_id."""
        cid = None
        if collection_id is not None:
            try:
                cid = validate_numeric_id(collection_id, "collection_id")
            except PixiesetError as exc:
                return exc.to_dict()
        return await _call(
            client.request(
                "gallery",
                "GET",
                "/marketing/contacts",
                params={"collection_id": cid, "page": page},
            )
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def search_gallery_clients(query: str) -> dict[str, Any]:
        """Search clients in the Pixieset Gallery API."""
        return await _call(
            client.request("gallery", "GET", "/clients/search", params={"query": query})
        )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def get_trash_reclaimable_storage() -> dict[str, Any]:
        """Check whether deleted Gallery collections have reclaimable photo storage."""
        return await _call(
            client.request("gallery", "GET", "/api/web/collections/trash/reclaimable_storage")
        )

    # ------------------------------------------------------------------
    # Write tools (registered only when PIXIESET_ALLOW_WRITES=true)
    # ------------------------------------------------------------------

    if not allow_writes:
        return

    @mcp.tool(annotations=WRITE_ANNOTATIONS)
    async def create_client(
        first_name: str,
        last_name: str,
        email: str,
        phone: str | None = None,
        company: str | None = None,
        job_title: str | None = None,
        address_info: dict[str, Any] | None = None,
        notes: str | None = None,
        client_type: Literal["client", "lead", "other"] | None = None,
    ) -> dict[str, Any]:
        """Create a new client or lead in Pixieset Studio."""
        payload: dict[str, Any] = {
            "first_name": first_name,
            "last_name": last_name,
            "email": email,
        }
        optional = {
            "phone": phone,
            "company": company,
            "job_title": job_title,
            "address_info": address_info,
            "notes": notes,
            "type": client_type,
        }
        payload.update({k: v for k, v in optional.items() if v is not None})
        return await _call(client.request("studio", "POST", "/clients/", json_body=payload))

    @mcp.tool(annotations=WRITE_ANNOTATIONS)
    async def update_client(client_id: str, updates: dict[str, Any]) -> dict[str, Any]:
        """Update an existing Pixieset Studio client (prefix 'cl_')."""
        try:
            cid = validate_prefixed_id(client_id, "cl_", "client_id")
        except PixiesetError as exc:
            return exc.to_dict()
        return await _call(client.request("studio", "PUT", f"/clients/{cid}", json_body=updates))

    @mcp.tool(annotations=WRITE_ANNOTATIONS)
    async def create_session_type(payload: dict[str, Any]) -> dict[str, Any]:
        """Create a new photography session type (amounts in smallest currency unit)."""
        return await _call(client.request("studio", "POST", "/session_types", json_body=payload))

    @mcp.tool(annotations=WRITE_ANNOTATIONS)
    async def update_session_type(session_type_id: str, updates: dict[str, Any]) -> dict[str, Any]:
        """Update an existing session type (prefix 'set_')."""
        try:
            stid = validate_prefixed_id(session_type_id, "set_", "session_type_id")
        except PixiesetError as exc:
            return exc.to_dict()
        return await _call(
            client.request("studio", "PUT", f"/session_types/{stid}", json_body=updates)
        )

    @mcp.tool(annotations=DESTRUCTIVE_ANNOTATIONS)
    async def delete_session_type(session_type_id: str) -> dict[str, Any]:
        """Delete a photography session type (prefix 'set_')."""
        try:
            stid = validate_prefixed_id(session_type_id, "set_", "session_type_id")
        except PixiesetError as exc:
            return exc.to_dict()
        return await _call(client.request("studio", "DELETE", f"/session_types/{stid}"))

    @mcp.tool(annotations=WRITE_ANNOTATIONS)
    async def update_session_type_status(
        session_type_id: str,
        status: Literal["published", "draft"],
    ) -> dict[str, Any]:
        """Update the publication status ('published' or 'draft') of a session type."""
        try:
            stid = validate_prefixed_id(session_type_id, "set_", "session_type_id")
        except PixiesetError as exc:
            return exc.to_dict()
        return await _call(
            client.request(
                "studio",
                "PUT",
                f"/session_types/{stid}/update_status",
                json_body={"status": status},
            )
        )

    @mcp.tool(annotations=WRITE_ANNOTATIONS)
    async def update_schedule_interval(
        schedule_id: str,
        interval_id: str,
        updates: dict[str, Any],
    ) -> dict[str, Any]:
        """Update a schedule interval ('sa_') on a session type schedule ('sch_')."""
        try:
            sid = validate_prefixed_id(schedule_id, "sch_", "schedule_id")
            iid = validate_prefixed_id(interval_id, "sa_", "interval_id")
        except PixiesetError as exc:
            return exc.to_dict()
        return await _call(
            client.request(
                "studio",
                "PUT",
                f"/session_type_schedules/{sid}/session_type_schedule_intervals/{iid}",
                json_body=updates,
            )
        )

    @mcp.tool(annotations=WRITE_ANNOTATIONS)
    async def associate_session_type_template(
        session_type_id: str,
        template_type: Literal["contract", "questionnaire"],
        template_id: str,
    ) -> dict[str, Any]:
        """Associate a contract ('ct_') or questionnaire ('qt_') template with a session type."""
        prefix = "ct_" if template_type == "contract" else "qt_"
        try:
            stid = validate_prefixed_id(session_type_id, "set_", "session_type_id")
            tid = validate_prefixed_id(template_id, prefix, f"{template_type} template_id")
        except PixiesetError as exc:
            return exc.to_dict()
        return await _call(
            client.request(
                "studio",
                "PUT",
                f"/session_types/{stid}/templates/{template_type}/{tid}",
            )
        )

    @mcp.tool(annotations=WRITE_ANNOTATIONS)
    async def manage_session_type_taxes(
        session_type_id: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        """Configure taxes for a session type (prefix 'set_')."""
        try:
            stid = validate_prefixed_id(session_type_id, "set_", "session_type_id")
        except PixiesetError as exc:
            return exc.to_dict()
        return await _call(
            client.request("studio", "POST", f"/session_types/{stid}/taxes", json_body=payload)
        )

    @mcp.tool(annotations=WRITE_ANNOTATIONS)
    async def create_conversation_message(
        conversation_id: str,
        content: str,
        attachment_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        """Send a message to a client conversation."""
        try:
            cid = validate_safe_id(conversation_id, "conversation_id")
        except PixiesetError as exc:
            return exc.to_dict()
        payload: dict[str, Any] = {
            "conversation_id": cid,
            "content": content,
            "attachment_ids": attachment_ids or [],
        }
        return await _call(
            client.request("studio", "POST", "/conversation_messages", json_body=payload)
        )

    @mcp.tool(annotations=WRITE_ANNOTATIONS)
    async def get_attachment_upload_url(
        filename: str,
        content_type: str,
        file_size: int,
    ) -> dict[str, Any]:
        """Request a signed upload URL for a conversation message attachment."""
        return await _call(
            client.request(
                "studio",
                "GET",
                "/conversation_message_attachments/upload_url",
                params={
                    "filename": filename,
                    "content_type": content_type,
                    "file_size": file_size,
                },
            )
        )

    @mcp.tool(annotations=WRITE_ANNOTATIONS)
    async def create_coupon(
        code: str,
        discount_type: Literal["percentage", "fixed_amount"],
        discount_value: int,
        usage_limit: int | None = None,
        expires_at: str | None = None,
        minimum_order_amount: int | None = None,
        description: str | None = None,
    ) -> dict[str, Any]:
        """Create a discount coupon. Fixed amounts are in smallest currency unit (cents/pence)."""
        payload: dict[str, Any] = {
            "code": code,
            "discount_type": discount_type,
            "discount_value": discount_value,
        }
        optional = {
            "usage_limit": usage_limit,
            "expires_at": expires_at,
            "minimum_order_amount": minimum_order_amount,
            "description": description,
        }
        payload.update({k: v for k, v in optional.items() if v is not None})
        return await _call(client.request("studio", "POST", "/coupons", json_body=payload))

    @mcp.tool(annotations=WRITE_ANNOTATIONS)
    async def update_coupon(coupon_id: str, updates: dict[str, Any]) -> dict[str, Any]:
        """Update an existing coupon (prefix 'cou_')."""
        try:
            cid = validate_prefixed_id(coupon_id, "cou_", "coupon_id")
        except PixiesetError as exc:
            return exc.to_dict()
        return await _call(client.request("studio", "PUT", f"/coupons/{cid}", json_body=updates))

    @mcp.tool(annotations=WRITE_ANNOTATIONS)
    async def disable_coupon(coupon_id: str) -> dict[str, Any]:
        """Disable an active coupon without deleting its usage history (prefix 'cou_')."""
        try:
            cid = validate_prefixed_id(coupon_id, "cou_", "coupon_id")
        except PixiesetError as exc:
            return exc.to_dict()
        return await _call(client.request("studio", "PUT", f"/coupons/{cid}/disable"))

    @mcp.tool(annotations=DESTRUCTIVE_ANNOTATIONS)
    async def delete_coupon(coupon_id: str) -> dict[str, Any]:
        """Permanently delete a coupon (prefix 'cou_'). Cannot be undone."""
        try:
            cid = validate_prefixed_id(coupon_id, "cou_", "coupon_id")
        except PixiesetError as exc:
            return exc.to_dict()
        return await _call(client.request("studio", "DELETE", f"/coupons/{cid}"))

    @mcp.tool(annotations=WRITE_ANNOTATIONS)
    async def update_contract_template(
        template_id: str,
        updates: dict[str, Any],
    ) -> dict[str, Any]:
        """Update an existing contract template (prefix 'ct_')."""
        try:
            tid = validate_prefixed_id(template_id, "ct_", "contract template_id")
        except PixiesetError as exc:
            return exc.to_dict()
        return await _call(
            client.request("studio", "PUT", f"/templates/contracts/{tid}", json_body=updates)
        )

    @mcp.tool(annotations=WRITE_ANNOTATIONS)
    async def update_collection(collection_id: str, updates: dict[str, Any]) -> dict[str, Any]:
        """Update properties and design settings of a Gallery collection by numeric ID.

        Common fields include: name, theme, fontset, gallery_layout, thumbnail_size,
        grid_spacing, navigation_style, cover_focal_x, cover_focal_y, slideshow_control,
        sharing, gallery_assist, email_registration, tags.
        """
        try:
            cid = validate_numeric_id(collection_id, "collection_id")
        except PixiesetError as exc:
            return exc.to_dict()
        payload = {"id": int(cid), **updates}
        return await _call(
            client.request("gallery", "PUT", f"/collections/{cid}", json_body=payload)
        )

    @mcp.tool(annotations=WRITE_ANNOTATIONS)
    async def create_collection_set(
        collection_id: str,
        name: str,
        description: str = "",
    ) -> dict[str, Any]:
        """Create a new photo set (gallery) inside a Gallery collection."""
        try:
            cid = validate_numeric_id(collection_id, "collection_id")
        except PixiesetError as exc:
            return exc.to_dict()
        return await _call(
            client.request(
                "gallery",
                "POST",
                f"/collections/{cid}/galleries",
                json_body={"name": name, "description": description},
            )
        )

    @mcp.tool(annotations=WRITE_ANNOTATIONS)
    async def update_gallery_set(
        gallery_id: str,
        name: str,
        description: str | None = None,
    ) -> dict[str, Any]:
        """Rename or update the description of an existing set (gallery) by numeric gallery_id."""
        try:
            gid = validate_numeric_id(gallery_id, "gallery_id")
        except PixiesetError as exc:
            return exc.to_dict()
        payload: dict[str, Any] = {"id": int(gid), "name": name}
        if description is not None:
            payload["description"] = description
        return await _call(
            client.request("gallery", "PUT", f"/galleries/{gid}", json_body=payload)
        )

    @mcp.tool(annotations=DESTRUCTIVE_ANNOTATIONS)
    async def delete_gallery_set(gallery_id: str) -> dict[str, Any]:
        """Delete a photo set (gallery) by numeric gallery_id. Cannot be undone."""
        try:
            gid = validate_numeric_id(gallery_id, "gallery_id")
        except PixiesetError as exc:
            return exc.to_dict()
        return await _call(client.request("gallery", "DELETE", f"/galleries/{gid}"))

    @mcp.tool(annotations=WRITE_ANNOTATIONS)
    async def set_collection_cover_photo(collection_id: str, photo_id: str) -> dict[str, Any]:
        """Set the cover photo of a Gallery collection using a numeric photo_id."""
        try:
            cid = validate_numeric_id(collection_id, "collection_id")
            pid = validate_numeric_id(photo_id, "photo_id")
        except PixiesetError as exc:
            return exc.to_dict()
        return await _call(
            client.request(
                "gallery",
                "POST",
                f"/collections/{cid}/set_cover_photo",
                json_body={"id": int(cid), "photo_id": int(pid)},
            )
        )

    @mcp.tool(annotations=WRITE_ANNOTATIONS)
    async def update_collection_cover_template(
        collection_id: str,
        cover_template_id: int,
    ) -> dict[str, Any]:
        """Change the cover template of a Gallery collection (use list_cover_templates for IDs)."""
        try:
            cid = validate_numeric_id(collection_id, "collection_id")
        except PixiesetError as exc:
            return exc.to_dict()
        return await _call(
            client.request(
                "gallery",
                "PUT",
                f"/collections/{cid}/update_cover_template",
                json_body={"cover_template_id": cover_template_id},
            )
        )

    @mcp.tool(annotations=WRITE_ANNOTATIONS)
    async def update_collection_auto_expiry(
        collection_id: str,
        expire_at: str | None = None,
    ) -> dict[str, Any]:
        """Set or clear the auto-expiry date (YYYY-MM-DD, or null to clear) on a collection."""
        try:
            cid = validate_numeric_id(collection_id, "collection_id")
            expiry = validate_date(expire_at) if expire_at else None
        except PixiesetError as exc:
            return exc.to_dict()
        return await _call(
            client.request(
                "gallery",
                "PATCH",
                f"/collections/{cid}/update_auto_expiry",
                json_body={"expire_at": expiry},
            )
        )

    @mcp.tool(annotations=WRITE_ANNOTATIONS)
    async def reprocess_collection_photos_watermark(
        collection_id: str,
        watermark_id: int,
        photo_ids: list[str] | None = None,
        apply_to_collection: bool = False,
    ) -> dict[str, Any]:
        """Apply or remove a watermark (watermark_id=0 removes watermark) on photos or a full collection."""
        try:
            cid = validate_numeric_id(collection_id, "collection_id")
            pids = [int(validate_numeric_id(pid, "photo_id")) for pid in (photo_ids or [])]
        except PixiesetError as exc:
            return exc.to_dict()
        return await _call(
            client.request(
                "gallery",
                "POST",
                f"/collections/{cid}/photos/reprocess",
                json_body={
                    "applyToCollection": apply_to_collection,
                    "photoIds": pids,
                    "watermarkId": watermark_id,
                },
            )
        )

    @mcp.tool(annotations=WRITE_ANNOTATIONS)
    async def rename_photo(photo_id: str, name: str) -> dict[str, Any]:
        """Rename a photo inside a Gallery collection by numeric photo_id."""
        try:
            pid = validate_numeric_id(photo_id, "photo_id")
        except PixiesetError as exc:
            return exc.to_dict()
        return await _call(
            client.request(
                "gallery",
                "PUT",
                f"/photos/{pid}",
                json_body={"id": int(pid), "name": name},
            )
        )

    @mcp.tool(annotations=WRITE_ANNOTATIONS)
    async def reorder_gallery_photos(
        gallery_id: str,
        photo_ids: list[str | int],
    ) -> dict[str, Any]:
        """Set the display order (rank) of photos inside a set (gallery) using an ordered list of photo IDs."""
        try:
            gid = validate_numeric_id(gallery_id, "gallery_id")
            pids = [int(validate_numeric_id(pid, "photo_id")) for pid in photo_ids]
        except PixiesetError as exc:
            return exc.to_dict()
        if not pids:
            return {"ok": False, "error": "invalid_arguments", "message": "Provide at least one photo_id."}
        return await _call(
            client.request(
                "gallery",
                "POST",
                f"/galleries/{gid}/photos/sort_by_rank",
                json_body={"ids": pids},
            )
        )

    @mcp.tool(annotations=WRITE_ANNOTATIONS)
    async def move_photos_to_gallery(
        source_gallery_id: str,
        target_gallery_id: str,
        photo_ids: list[str | int],
    ) -> dict[str, Any]:
        """Move one or more photos from source_gallery_id to target_gallery_id (within or across collections)."""
        try:
            src_gid = validate_numeric_id(source_gallery_id, "source_gallery_id")
            dst_gid = validate_numeric_id(target_gallery_id, "target_gallery_id")
            pids = [int(validate_numeric_id(pid, "photo_id")) for pid in photo_ids]
        except PixiesetError as exc:
            return exc.to_dict()
        if not pids:
            return {"ok": False, "error": "invalid_arguments", "message": "Provide at least one photo_id."}
        return await _call(
            client.request(
                "gallery",
                "POST",
                f"/galleries/{src_gid}/photos/move_to_collection",
                json_body={"gallery_id": int(dst_gid), "photos": pids},
            )
        )

    @mcp.tool(annotations=WRITE_ANNOTATIONS)
    async def copy_photos_to_gallery(
        target_gallery_id: str,
        photo_ids: list[str | int],
    ) -> dict[str, Any]:
        """Copy one or more photos into target_gallery_id (within or across collections)."""
        try:
            dst_gid = validate_numeric_id(target_gallery_id, "target_gallery_id")
            pids = [int(validate_numeric_id(pid, "photo_id")) for pid in photo_ids]
        except PixiesetError as exc:
            return exc.to_dict()
        if not pids:
            return {"ok": False, "error": "invalid_arguments", "message": "Provide at least one photo_id."}
        return await _call(
            client.request(
                "gallery",
                "POST",
                "/photos/bulk_copy_to_gallery",
                json_body={"gallery_id": int(dst_gid), "photos": pids},
            )
        )

    @mcp.tool(annotations=WRITE_ANNOTATIONS)
    async def star_photos(photo_ids: list[str | int]) -> dict[str, Any]:
        """Star (favorite) one or more Gallery photos by numeric photo ID."""
        try:
            pids = [int(validate_numeric_id(pid, "photo_id")) for pid in photo_ids]
        except PixiesetError as exc:
            return exc.to_dict()
        if not pids:
            return {"ok": False, "error": "invalid_arguments", "message": "Provide at least one photo_id."}
        return await _call(
            client.request(
                "gallery",
                "POST",
                "/photos/star/bulk_store",
                json_body={"photo_ids": pids},
            )
        )

    @mcp.tool(annotations=WRITE_ANNOTATIONS)
    async def unstar_photos(photo_ids: list[str | int]) -> dict[str, Any]:
        """Remove stars from one or more Gallery photos by numeric photo ID."""
        try:
            pids = [int(validate_numeric_id(pid, "photo_id")) for pid in photo_ids]
        except PixiesetError as exc:
            return exc.to_dict()
        if not pids:
            return {"ok": False, "error": "invalid_arguments", "message": "Provide at least one photo_id."}
        return await _call(
            client.request(
                "gallery",
                "POST",
                "/photos/star/bulk_destroy",
                json_body={"photo_ids": pids},
            )
        )

    @mcp.tool(annotations=WRITE_ANNOTATIONS)
    async def create_photo_sharing_link(
        photo_ids: list[str | int],
        download_allowed: bool = True,
    ) -> dict[str, Any]:
        """Create a direct shareable link for one or more Gallery photos."""
        try:
            pids = [int(validate_numeric_id(pid, "photo_id")) for pid in photo_ids]
        except PixiesetError as exc:
            return exc.to_dict()
        if not pids:
            return {"ok": False, "error": "invalid_arguments", "message": "Provide at least one photo_id."}
        return await _call(
            client.request(
                "gallery",
                "POST",
                "/photo_sharing_links",
                json_body={"photo_ids": pids, "download_allowed": download_allowed},
            )
        )

    @mcp.tool(annotations=WRITE_ANNOTATIONS)
    async def update_photo_sharing_link(
        link_id: str,
        updates: dict[str, Any],
    ) -> dict[str, Any]:
        """Update a photo sharing link (for example toggling download_allowed) by numeric link_id."""
        try:
            lid = validate_numeric_id(link_id, "link_id")
        except PixiesetError as exc:
            return exc.to_dict()
        payload = {"id": int(lid), **updates}
        return await _call(
            client.request("gallery", "PUT", f"/photo_sharing_links/{lid}", json_body=payload)
        )

    @mcp.tool(annotations=DESTRUCTIVE_ANNOTATIONS)
    async def delete_gallery_photos(
        gallery_id: str,
        photo_ids: list[str | int],
    ) -> dict[str, Any]:
        """Permanently delete one or more photos from a set (gallery). Cannot be undone."""
        try:
            gid = validate_numeric_id(gallery_id, "gallery_id")
            pids = [int(validate_numeric_id(pid, "photo_id")) for pid in photo_ids]
        except PixiesetError as exc:
            return exc.to_dict()
        if not pids:
            return {"ok": False, "error": "invalid_arguments", "message": "Provide at least one photo_id."}
        return await _call(
            client.request(
                "gallery",
                "POST",
                f"/galleries/{gid}/photos/bulk_destroy",
                json_body={"ids": pids},
            )
        )
