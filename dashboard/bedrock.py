"""Bounded Bedrock client and public failure codes. Never expose service messages."""

from datetime import datetime, timezone
import os
import sqlite3
from pathlib import Path


APPROVED_MODEL = "us.amazon.nova-2-lite-v1:0"


class ModelDisabled(ValueError):
    pass


class UnsupportedModel(ValueError):
    pass


class InvalidResponse(ValueError):
    pass


def require_model():
    model = os.environ.get("BEDROCK_MODEL_ID", "").strip()
    if not model:
        raise ModelDisabled()
    if model != APPROVED_MODEL:
        raise UnsupportedModel()
    return model


def reserve_request(path, limit=300):
    """Count attempts before a billable request, across all local dashboard sessions."""
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    db = sqlite3.connect(path, timeout=3)
    try:
        with db:
            db.execute("CREATE TABLE IF NOT EXISTS usage(month TEXT PRIMARY KEY, calls INTEGER NOT NULL)")
            db.execute("INSERT OR IGNORE INTO usage VALUES (?,0)", (month,))
            row = db.execute("UPDATE usage SET calls=calls+1 WHERE month=? AND calls<?", (month, limit))
            if row.rowcount != 1:
                raise RuntimeError("Monthly pilot request limit reached")
    finally:
        db.close()


def runtime_client():
    """Create a one-attempt client only after checking the persistent monthly cap."""
    require_model()
    import boto3
    from botocore.config import Config

    reserve_request(Path.home() / ".cs2-model-requests.sqlite")
    return boto3.client("bedrock-runtime", region_name="us-east-1", config=Config(
        connect_timeout=5, read_timeout=20, retries={"total_max_attempts": 1}))


def failure_reason(exc):
    """Return only a fixed category, even if AWS includes a prompt or account details."""
    if isinstance(exc, ModelDisabled):
        return "disabled"
    if isinstance(exc, UnsupportedModel):
        return "unsupported_model"
    if isinstance(exc, InvalidResponse):
        return "invalid_response"
    response = getattr(exc, "response", None)
    error = response.get("Error") if isinstance(response, dict) else None
    error = error if isinstance(error, dict) else {}
    code = str(error.get("Code") or type(exc).__name__)
    message = str(error.get("Message") or exc).casefold()
    # The account eligibility denial can arrive as ValidationException.
    if "corporate customer" in message or "account verification" in message:
        return "account_verification"
    if code in ("AccessDenied", "AccessDeniedException", "UnauthorizedException",
                "NoCredentialsError", "ExpiredTokenException", "UnrecognizedClientException"):
        return "iam"
    if code in ("ThrottlingException", "TooManyRequestsException"):
        return "throttled"
    if code == "ServiceQuotaExceededException" or message == "monthly pilot request limit reached":
        return "quota"
    if code in ("ValidationException", "ParamValidationError", "ResourceNotFoundException"):
        return "invalid_request"
    if isinstance(exc, (TimeoutError, ConnectionError)) or code in (
            "ServiceUnavailableException", "ModelNotReadyException", "ModelTimeoutException",
            "InternalServerException", "ReadTimeoutError", "EndpointConnectionError", "ConnectTimeoutError"):
        return "unavailable"
    return "unknown"
