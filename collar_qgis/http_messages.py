"""Pure HTTP timeout constants and user-facing Collar error copy."""

GET_TIMEOUT_MS = 120_000
WRITE_TIMEOUT_MS = 45_000


def format_http_error(status, message):
    """Turn common Collar HTTP failures into actionable plugin copy."""
    if status == 401:
        return 'Session expired. Connect to Collar again.'
    if status == 429:
        return (
            message
            if message and message != 'Request rejected'
            else 'Too many requests. Wait a moment and try again.'
        )
    if status == 413:
        return (
            message
            if message and message != 'Request rejected'
            else 'This project layer is too large to load in one request. '
            'Narrow the category in Collar, or contact support if the project keeps timing out.'
        )
    if status == 408 or status == 504:
        return (
            message
            if message and message != 'Request rejected'
            else 'Collar took too long to respond. Try Refresh layers again when the connection is stable.'
        )
    return message or 'Request rejected'
