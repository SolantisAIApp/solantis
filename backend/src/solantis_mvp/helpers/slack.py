"""Posting a text to a Slack incoming webhook."""

import json
import urllib.request

# a slow Slack must never hold up its caller for long
SLACK_POST_TIMEOUT_SECONDS = 5


def post_to_slack(webhook_url: str, text: str) -> None:
    """Post one text to a Slack incoming webhook.

    Args:
        webhook_url: The webhook's address, which is a secret.
        text: What the message says. It must not hold user data.

    Raises:
        OSError: If Slack refuses the message or can't be reached in time.
    """
    request = urllib.request.Request(
        webhook_url,
        data=json.dumps({'text': text}).encode(),
        headers={'Content-Type': 'application/json'},
        method='POST',
    )
    with urllib.request.urlopen(request, timeout=SLACK_POST_TIMEOUT_SECONDS):
        pass
