"""HTTP credential names shared by dashboard clients, servers and relays."""

SESSION_TOKEN_HEADER = "X-Hgnull-Session-Token"
INTERNAL_TOKEN_HEADER = "X-Hgnull-Internal-Token"
WINDOW_TICKET_HEADER = "X-Hgnull-Window-Ticket"
GATEWAY_TICKET_HEADER = "X-Hgnull-Gateway-Ticket"
LOOPBACK_COOKIE_NAME = "hgnull_loopback_session"

# Exclude credentials from forwarded requests and logs, including those from
# older clients. Only the current names are used for authentication.
DASHBOARD_CREDENTIAL_HEADERS = frozenset({
    SESSION_TOKEN_HEADER.lower(),
    INTERNAL_TOKEN_HEADER.lower(),
    WINDOW_TICKET_HEADER.lower(),
    GATEWAY_TICKET_HEADER.lower(),
    "x-hermes-session-token",
    "x-hermes-window-ticket",
    "x-hermes-gateway-ticket",
})
