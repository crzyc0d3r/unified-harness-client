from uhp.errors import (
    AuthenticationError,
    InvalidRequestError,
    RateLimitError,
    ServerError,
    error_from_response,
)


def envelope(type_, code, message="boom", param=None):
    import json
    return json.dumps(
        {"error": {"type": type_, "code": code, "message": message,
                   "param": param, "detail": None}}
    ).encode()


def test_maps_type_to_exception_class():
    err = error_from_response(404, envelope("invalid_request_error", "harness_not_found"))
    assert isinstance(err, InvalidRequestError)
    assert err.code == "harness_not_found"
    assert err.status == 404


def test_authentication_error_is_not_retryable():
    err = error_from_response(401, envelope("authentication_error", "invalid_credential"))
    assert isinstance(err, AuthenticationError)
    assert err.retryable is False


def test_server_error_is_retryable():
    err = error_from_response(503, envelope("server_error", "harness_unavailable"))
    assert isinstance(err, ServerError)
    assert err.retryable is True


def test_rate_limit_is_retryable_but_exhausted_quota_is_not():
    limited = error_from_response(429, envelope("rate_limit_error", "rate_limited"))
    exhausted = error_from_response(429, envelope("rate_limit_error", "quota_exhausted"))
    assert isinstance(limited, RateLimitError)
    assert limited.retryable is True
    assert exhausted.retryable is False


def test_retry_after_header_is_read():
    err = error_from_response(
        429, envelope("rate_limit_error", "rate_limited"), {"Retry-After": "2.5"}
    )
    assert err.retry_after == 2.5


def test_unparsable_body_degrades_to_a_status_derived_error():
    err = error_from_response(502, b"<html>bad gateway</html>")
    assert isinstance(err, ServerError)
    assert err.retryable is True
    assert "502" in err.message


def test_param_is_preserved_for_field_level_failures():
    err = error_from_response(
        409, envelope("invalid_request_error", "harness_mismatch", param="metadata.harness_id")
    )
    assert err.param == "metadata.harness_id"
