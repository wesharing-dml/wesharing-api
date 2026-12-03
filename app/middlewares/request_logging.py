import asyncio
import logging
import time
from fastapi import Request

logger = logging.getLogger(__name__)

MAX_LOGGED_REQUEST_BODY_BYTES = 64 * 1024
MAX_LOGGED_ERROR_RESPONSE_BYTES = 256 * 1024

SENSITIVE_BODY_KEYS = {
    "authorization_code",
    "qr_token",
    "qr_content",
    "token",
    "access_token",
    "refresh_token",
    "access",
    "refresh",
    "id_token",
    "identity_token",
    "fcm_token",
    "nonce",
    "code_verifier",
    "state",
    "authorization",
    "password",
    "secret",
    "account_number",
    "account_ciphertext",
    "account_holder",
    "registration_number",
    "representative_name",
    "document_key",
    "download_url",
    "reason",
    "internal_reason",
    "public_reason",
    "snapshot",
}

SENSITIVE_QUERY_KEYS = {
    "qr_token",
    "token",
    "fcm_token",
    "code",
    "state",
    "access_token",
    "refresh_token",
    "id_token",
    "error_description",
    # Current-device coordinates are personal location data. Search and
    # recommendation endpoints use these query keys, so never retain them in
    # application logs.
    "latitude",
    "longitude",
    "lat",
    "lng",
    "sw_lat",
    "sw_lng",
    "ne_lat",
    "ne_lng",
}


def _sanitize_body(value):
    if isinstance(value, dict):
        return {
            key: "***" if str(key).lower() in SENSITIVE_BODY_KEYS else _sanitize_body(child)
            for key, child in value.items()
        }
    if isinstance(value, list):
        return [_sanitize_body(child) for child in value]
    return value


def _sanitize_query_string(request: Request) -> str:
    return "&".join(
        f"{key}=***" if key.lower() in SENSITIVE_QUERY_KEYS else f"{key}={value}"
        for key, value in request.query_params.multi_items()
    )


class RequestLoggingMiddleware:
    """Observe ASGI completion without reading/buffering request or response bodies."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)
        from app.services.request_diagnostics import current, new_state, report, measure
        started = time.perf_counter()
        state = new_state()
        token = current.set(state)
        scope.setdefault('state', {})['request_id'] = state['request_id']
        status, header_ms, response_bytes, error = 500, 0.0, 0, None
        response_started = False
        if scope['method'] in {'POST', 'PUT', 'PATCH'}:
            logger.info('[REQUEST BODY] omitted')

        async def observed_send(message):
            nonlocal status, header_ms, response_bytes, response_started
            if message['type'] == 'http.response.start':
                response_started = True
                status = message['status']
                header_ms = (time.perf_counter() - started) * 1000
                # Preserve the existing no-store contract on private operations.
                if any(marker in scope.get('path', '') for marker in ('/runtime/qr', '/entry/check-in', '/operating-', '/food-policy-notice', '/serious-confirmation', '/operating-fact-status', '/rule-change/proposals', '/rule-submissions')):
                    message['headers'] = [(k, v) for k, v in message.get('headers', []) if k.lower() != b'cache-control'] + [(b'cache-control', b'no-store')]
            elif message['type'] == 'http.response.body':
                response_bytes += len(message.get('body', b''))
            with measure('response_send'):
                await send(message)
        try:
            await self.app(scope, receive, observed_send)
        except BaseException as exc:
            error = exc
            status = 499 if isinstance(exc, asyncio.CancelledError) else 500
            if status == 499:
                logger.info('Request cancelled')
            else:
                logger.warning('Request failed error_type=%s', type(exc).__name__)
            raise
        finally:
            elapsed_ms = (time.perf_counter() - started) * 1000
            route = getattr(scope.get('route'), 'path', 'unmatched')
            try:
                logger.info('[REQUEST COMPLETED] %s %s status=%s elapsed_ms=%.2f',
                            scope['method'], route, status if response_started else 'exception', elapsed_ms)
                report(state, route=route, method=scope['method'], status=status,
                       elapsed_ms=elapsed_ms, header_ms=header_ms, response_bytes=response_bytes, exc=error)
            finally:
                current.reset(token)
