"""Streaming adapters.

TWO DISTINCT MODES - never conflated:

* LOCAL SIMULATED streaming (default, mode "local-simulated"): events go through an in-process
  buffer and are consumed in-process. NOT connected to Condense.
* CONDENSE (mode "condense-kafka"): Condense (Zeliot) is a Kafka-native managed streaming
  platform, so this adapter uses a standard Kafka client (`confluent-kafka`). No Condense-specific
  Python SDK is used or assumed. Bootstrap servers / credentials / topic come ONLY from the
  environment (taken from your Condense workspace). This path has NOT been verified against a live
  Condense workspace by the author - if the broker cannot be reached or anything is missing the
  adapter falls back to local simulation and /health says so.
"""
from __future__ import annotations

import json
import threading
from collections import deque
from typing import Optional

from app.core.config import get_settings

LOCAL_MODE = "local-simulated"
CONDENSE_MODE = "condense-kafka"


class LocalStreamAdapter:
    mode = LOCAL_MODE

    def __init__(self, requested: str = "local", note: str = ""):
        self.requested = requested
        self.note = note or "Local simulated stream (in-process). NOT connected to Condense."
        self._buf: deque = deque(maxlen=1000)
        self._lock = threading.Lock()
        self.published = 0

    def publish(self, key: str, value: bytes) -> None:
        with self._lock:
            self._buf.append(json.loads(value))
            self.published += 1

    def recent(self, limit: int = 50) -> list:
        with self._lock:
            return list(self._buf)[-limit:][::-1]

    def status(self) -> dict:
        return {
            "requested": self.requested,
            "activeMode": self.mode,
            "isCondense": self.mode == CONDENSE_MODE,
            "messagesPublished": self.published,
            "note": self.note,
        }

    def close(self) -> None:  # pragma: no cover
        pass


class CondenseKafkaAdapter(LocalStreamAdapter):
    mode = CONDENSE_MODE

    def __init__(self, settings):
        super().__init__(requested="condense")
        from confluent_kafka import Producer  # imported lazily: optional dependency

        self.topic = settings.condense_topic
        self.delivered = 0
        self.delivery_errors = 0
        self.last_error: Optional[str] = None
        conf = {
            "bootstrap.servers": settings.condense_bootstrap_servers,
            "security.protocol": settings.condense_security_protocol,
            "client.id": "loadloop-backend",
            "socket.timeout.ms": 5000,
            "message.timeout.ms": 10000,
        }
        if settings.condense_security_protocol.upper().startswith("SASL"):
            conf.update(
                {
                    "sasl.mechanism": settings.condense_sasl_mechanism,
                    "sasl.username": settings.condense_sasl_username,
                    "sasl.password": settings.condense_sasl_password,
                }
            )
        if settings.condense_ssl_ca_location:
            conf["ssl.ca.location"] = settings.condense_ssl_ca_location
        self.producer = Producer(conf)
        self.producer.list_topics(timeout=5)  # raises if the broker is unreachable / auth fails
        self.note = (
            f"Mirroring events to Kafka topic '{self.topic}' via the standard Kafka protocol. "
            "Condense connectivity is UNVERIFIED by the developer - confirm in your Condense workspace."
        )

    def _on_delivery(self, err, _msg) -> None:
        if err is not None:
            self.delivery_errors += 1
            self.last_error = str(err)
        else:
            self.delivered += 1

    def publish(self, key: str, value: bytes) -> None:
        super().publish(key, value)
        try:
            self.producer.produce(self.topic, key=key, value=value, callback=self._on_delivery)
            self.producer.poll(0)
        except Exception as exc:  # never break business flows because of streaming
            self.delivery_errors += 1
            self.last_error = str(exc)

    def status(self) -> dict:
        s = super().status()
        s.update({"topic": self.topic, "delivered": self.delivered, "deliveryErrors": self.delivery_errors, "lastError": self.last_error})
        return s

    def close(self) -> None:  # pragma: no cover
        try:
            self.producer.flush(5)
        except Exception:
            pass


_adapter: Optional[LocalStreamAdapter] = None
_lock = threading.Lock()


def _build() -> LocalStreamAdapter:
    s = get_settings()
    if s.stream_provider != "condense":
        return LocalStreamAdapter("local")
    fallback = lambda why: LocalStreamAdapter(  # noqa: E731
        "condense", f"STREAM_PROVIDER=condense but {why}. Fell back to LOCAL SIMULATED streaming (NOT connected to Condense)."
    )
    if not s.condense_bootstrap_servers:
        return fallback("CONDENSE_BOOTSTRAP_SERVERS is empty")
    if s.condense_security_protocol.upper().startswith("SASL") and not (s.condense_sasl_username and s.condense_sasl_password):
        return fallback("SASL credentials are missing")
    try:
        import confluent_kafka  # noqa: F401
    except ImportError:
        return fallback("the optional 'confluent-kafka' package is not installed")
    try:
        return CondenseKafkaAdapter(s)
    except Exception as exc:
        return fallback(f"the Kafka connection failed ({type(exc).__name__})")


def get_adapter() -> LocalStreamAdapter:
    global _adapter
    if _adapter is None:
        with _lock:
            if _adapter is None:
                _adapter = _build()
    return _adapter


def reset_adapter() -> None:
    global _adapter
    with _lock:
        if _adapter is not None:
            _adapter.close()
        _adapter = None
