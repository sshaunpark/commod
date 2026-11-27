"""Receive NASA GCN test heartbeats and store them in SQLite."""

import argparse
import base64
import json
import logging
import os
from pathlib import Path
import signal
import ssl
import time
from urllib.request import Request, urlopen

from confluent_kafka import Message
from dotenv import load_dotenv
import pandas as pd

from database.schema import initialize_database
from system.kafka.consumer import BaseKafkaConsumer


class HeartbeatConsumer(BaseKafkaConsumer):
    config_path = Path(__file__).with_name("config.yaml")

    def kafka_config(self) -> dict:
        load_dotenv(Path(__file__).resolve().parents[4] / ".env")
        self._client_id = os.environ["GCN_CLIENT_ID"]
        self._client_secret = os.environ["GCN_CLIENT_SECRET"]
        certificates = ssl.get_default_verify_paths()
        return {
            **self.config["kafka"],
            "security.protocol": "SASL_SSL",
            "sasl.mechanism": "OAUTHBEARER",
            "ssl.ca.location": certificates.cafile or certificates.capath,
            "oauth_cb": self._oauth_token,
        }

    def _oauth_token(self, _config):
        credentials = base64.b64encode(f"{self._client_id}:{self._client_secret}".encode()).decode()
        request = Request(
            self.config["auth_url"], data=b"grant_type=client_credentials",
            headers={"Authorization": f"Basic {credentials}",
                     "Content-Type": "application/x-www-form-urlencoded"},
        )
        with urlopen(request, timeout=15) as response:
            token = json.load(response)
        return token["access_token"], time.time() + token["expires_in"]

    def process_messages(self, messages: list[Message]) -> pd.DataFrame:
        data = pd.DataFrame([{
            "alert_datetime": json.loads(message.value())["alert_datetime"],
            "kafka_partition": message.partition(),
            "kafka_offset": message.offset(),
        } for message in messages])
        data["alert_datetime"] = pd.to_datetime(data["alert_datetime"], utc=True)
        return data


def main(*, max_messages: int | None = None, duration: float | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    initialize_database(HeartbeatConsumer.config_path)
    consumer = HeartbeatConsumer()
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, lambda *_: consumer.stop())
    logging.info("Listening to %s", consumer.config["topic"])
    consumer.run(max_messages=max_messages, duration=duration)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Store NASA GCN heartbeat messages in SQLite.")
    parser.add_argument("--max-messages", type=int, help="Stop after this many messages.")
    parser.add_argument("--duration", type=float, help="Stop after this many seconds.")
    args = parser.parse_args()
    main(max_messages=args.max_messages, duration=args.duration)
