import hashlib
import hmac
import json
import time
import uuid
from datetime import datetime
from typing import Any, Dict, Text

import requests
import urllib3
from loguru import logger

from kairon.exceptions import AppException
from kairon.shared.utils import Utility


class CRMLeadPublisher:
    """
    Posts a lead event to the tenant's kairon_connector on the shared Bench frontend. The tenant is chosen by the `Host`
    header, and the request is signed with the tenant's secret over "<timestamp>." + raw body.
    """

    @staticmethod
    def calculate_signature(secret: Text, timestamp: Text, body: bytes) -> Text:
        return hmac.new(secret.encode("utf-8"), f"{timestamp}.".encode("utf-8") + body, hashlib.sha256).hexdigest()

    @staticmethod
    def publish(target_url: Text, secret: Text, site_name: Text, event_type: Text, event_id: Text,
                payload: Dict[Text, Any]) -> Dict[Text, Any]:
        correlation_id = f"corr_{uuid.uuid4().hex}"
        body = json.dumps({"event_type": event_type, "event_version": "1.0", "event_id": event_id,
                           "correlation_id": correlation_id, "timestamp": f"{datetime.utcnow().isoformat()}Z", "payload": payload},
                          separators=(",", ":")).encode("utf-8")
        timestamp = str(int(time.time()))
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Host": site_name,
            "X-Kairon-Signature": f"sha256={CRMLeadPublisher.calculate_signature(secret, timestamp, body)}",
            "X-Kairon-Timestamp": timestamp,
            "X-Kairon-Event-ID": event_id,
            "X-Correlation-ID": correlation_id,
        }
        verify = Utility.environment["crm"]["bench"]["ssl_verify"]
        if not verify:
            urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
        try:
            timeout = int(Utility.environment["crm"]["lead_analysis"]["dispatch_timeout_seconds"])
            response = requests.post(target_url, data=body, headers=headers, verify=verify, timeout=timeout)
        except requests.RequestException as e:
            logger.error(f"[CRMLeadPublisher] {event_id} failed: {type(e).__name__}")    # the text can echo the URL
            raise AppException(f"Webhook dispatch failed: {type(e).__name__}")
        logger.info(f"[CRMLeadPublisher] {event_type} ({event_id}) -> {response.status_code}")
        return {"status_code": response.status_code, "success": response.status_code in (200, 201, 202)}
