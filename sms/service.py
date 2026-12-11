import logging
from enum import Enum

import requests
from django.conf import settings
from tenacity import retry, stop_after_attempt, wait_fixed

from sms.models import SMSCategory, SMSMessage
from tenants.models import Location

logger = logging.getLogger(__name__)

HOSPITAL_MODE_BLOCKED_CATEGORIES = frozenset(
    {
        SMSCategory.RESULTS_LINK,
        SMSCategory.REMINDER,
        SMSCategory.VERIFICATION_CODE,
    }
)


class SMSUpStatus(Enum):
    OK = 1
    AUTH_ERROR = -1
    XML_ERROR = -2
    NOT_ENOUGH_CREDITS = -3
    INCORRECT_DATE_DELAY = -4
    RESOURCE_NOT_FOUND = -5
    JSON_ERROR = -6
    DATA_ERROR = -7
    MODERATION = -8
    UNKNOWN_ERROR = -99


class SMSError(Exception):
    """Raised when SMS Up did not accept or send the message."""


@retry(stop=stop_after_attempt(3), wait=wait_fixed(1))
def _send_sms(to: str, body: str):
    headers = {
        "Authorization": f"Bearer {settings.SMSUP_API_TOKEN}",
        "Accept": "application/json",
    }

    to = to.removeprefix("+")

    params = {
        "to": to,
        "text": body,
        "pushtype": "alert",
        "sender": "SURE",
    }

    if settings.SIMULATE_SMS:
        print(f"Simulating SMS send to {to}: {body}")

    response = requests.get(
        "https://api.smsup.ch/send/simulate"
        if settings.SIMULATE_SMS
        else "https://api.smsup.ch/send",
        headers=headers,
        params=params,
        timeout=10,
    )

    response.raise_for_status()
    data = response.json()
    status_code = data.get("status", SMSUpStatus.UNKNOWN_ERROR.value)

    if status_code not in [SMSUpStatus.OK.value, SMSUpStatus.MODERATION.value]:
        raise SMSError(f"Failed to send SMS: {data}")

    if data.get("sent") != 1:
        raise SMSError(f"SMS not sent: {data}")

    return data


def send_sms(to: str, body: str, location: Location, category: SMSCategory) -> None:
    """Send an SMS message via SMS Up, uses settings from Django settings.

    Location and category are recorded so the usage can be billed per tenant.
    """
    if location.hospital_mode and category in HOSPITAL_MODE_BLOCKED_CATEGORIES:
        logger.warning(
            "Refusing to send %s SMS for hospital-mode location %s (id=%s)",
            category,
            location.name,
            location.pk,
        )
        return

    data = _send_sms(to, body)

    SMSMessage.objects.create(
        to=to,
        response=data,
        tenant=location.tenant,
        location=location,
        category=category,
    )
