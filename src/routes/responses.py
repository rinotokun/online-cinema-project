UNAUTHORIZED_RESPONSE = {
    "description": (
        "The access token is missing, malformed, invalid or expired, "
        "or the user does not exist or is inactive."
    ),
    "content": {
        "application/json": {
            "examples": {
                "missing_header": {
                    "summary": "Missing Authorization header",
                    "value": {"detail": "Authorization header is missing"},
                },
                "invalid_header": {
                    "summary": "Malformed Authorization header",
                    "value": {
                        "detail": (
                            "Invalid Authorization header "
                            "format. Expected 'Bearer <token>'"
                        )
                    },
                },
                "expired_token": {
                    "summary": "Expired access token",
                    "value": {"detail": "Token has expired."},
                },
                "invalid_token": {
                    "summary": "Invalid access token",
                    "value": {"detail": "Invalid token."},
                },
                "failed_credentials": {
                    "summary": "User does not exist or is inactive",
                    "value": {"detail": "Failed to confirm credentials."},
                },
            }
        }
    },
}

FORBIDDEN_RESPONSE = {
    "description": "The user's group has no access to this endpoint.",
    "content": {
        "application/json": {
            "examples": {
                "group_denied": {
                    "summary": "Insufficient permissions",
                    "value": {"detail": "Access is denied for your group."},
                }
            }
        }
    },
}
