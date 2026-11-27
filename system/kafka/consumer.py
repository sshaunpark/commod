"""Consume continuously, persisting each batch before committing its offsets."""

from abc import ABC, abstractmethod
import logging
from pathlib import Path
from time import monotonic
from typing import ClassVar

from confluent_kafka import Consumer, KafkaException, Message, TopicPartition
import pandas as pd
import yaml

from database.database import upsert


logger = logging.getLogger(__name__)


class BaseKafkaConsumer(ABC):
    config_path: ClassVar[Path]

    def __init__(self, *, consumer=None):
        self.config = yaml.safe_load(self.config_path.read_text(encoding="utf-8"))
        self.consumer = consumer if consumer is not None else Consumer({
            **self.kafka_config(),
            "enable.auto.commit": False,
            "enable.auto.offset.store": False,
            "allow.auto.create.topics": False,
        })
        self._pending: list[Message] = []
        self._running = True
        self.rows_written = 0

    @abstractmethod
    def kafka_config(self) -> dict:
        """Return the source's connection and authentication settings."""
        raise NotImplementedError

    @abstractmethod
    def process_messages(self, messages: list[Message]) -> pd.DataFrame:
        """Convert a batch into the destination table's columns."""
        raise NotImplementedError

    def flush(self) -> None:
        if not self._pending:
            return
        data = self.process_messages(self._pending)
        rows = upsert(data, table_name=self.config["table_name"])
        offsets = {}
        for message in self._pending:
            key = (message.topic(), message.partition())
            offsets[key] = max(offsets.get(key, 0), message.offset() + 1)
        committed = self.consumer.commit(
            offsets=[TopicPartition(topic, partition, offset) for (topic, partition), offset in offsets.items()],
            asynchronous=False,
        )
        for partition in committed:
            if partition.error:
                raise KafkaException(partition.error)
        self._pending.clear()
        self.rows_written += rows
        logger.info("Saved %s messages to %s", rows, self.config["table_name"])

    def _on_revoke(self, consumer, partitions) -> None:
        self.flush()

    def _on_lost(self, consumer, partitions) -> None:
        # Lost partitions belong to another consumer; leave their offsets uncommitted for replay.
        lost = {(partition.topic, partition.partition) for partition in partitions}
        self._pending = [m for m in self._pending if (m.topic(), m.partition()) not in lost]

    def stop(self) -> None:
        self._running = False

    def run(self, *, max_messages: int | None = None, duration: float | None = None) -> int:
        """Run until stopped; optional limits also allow short local checks."""
        started = last_flush = monotonic()
        received = 0
        try:
            self.consumer.subscribe(
                [self.config["topic"]], on_revoke=self._on_revoke, on_lost=self._on_lost,
            )
            while (self._running
                   and (max_messages is None or received < max_messages)
                   and (duration is None or monotonic() - started < duration)):
                message = self.consumer.poll(1)
                if message is not None:
                    if message.error():
                        raise KafkaException(message.error())
                    self._pending.append(message)
                    received += 1
                now = monotonic()
                if (len(self._pending) >= self.config["batch_size"]
                        or now - last_flush >= self.config["flush_interval_seconds"]):
                    self.flush()
                    last_flush = now
            self.flush()
        except KeyboardInterrupt:
            self.flush()
        finally:
            # On failure, close without acknowledging the failed batch; a restart can replay it.
            self._pending.clear()
            self.consumer.close()
        return self.rows_written
