"""Exercise batch writes, offset ownership, and replay without a Kafka broker."""

from collections import deque
from io import BytesIO
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace

from confluent_kafka import KafkaError, KafkaException, TopicPartition
import pytest
import yaml

from data.nasa.gcn.heartbeat import consume as provider
from database.database import read_query
from database.schema import initialize_database
from system.kafka import consumer as base


class Clock:
    now = 0

    def __call__(self):
        return self.now


class FakeMessage:
    def __init__(self, offset, *, partition=0, value=None):
        self._offset = offset
        self._partition = partition
        self._value = value if value is not None else json.dumps({
            "alert_datetime": "2026-11-27T00:15:03.988443Z",
        }).encode()

    def topic(self):
        return "gcn.heartbeat"

    def partition(self):
        return self._partition

    def offset(self):
        return self._offset

    def value(self):
        return self._value

    def error(self):
        return None


class FakeConsumer:
    def __init__(self, clock, messages=()):
        self.clock = clock
        self.messages = deque(messages)
        self.commits = []
        self.closed = False
        self.before_commit = lambda: None

    def subscribe(self, topics, *, on_revoke, on_lost):
        self.topics = topics
        self.on_revoke = on_revoke
        self.on_lost = on_lost

    def poll(self, timeout):
        self.clock.now += timeout
        message = self.messages.popleft() if self.messages else None
        if isinstance(message, BaseException):
            raise message
        return message() if callable(message) else message

    def commit(self, *, offsets, asynchronous):
        assert asynchronous is False
        self.before_commit()
        self.commits.append({(p.topic, p.partition): p.offset for p in offsets})
        return offsets

    def close(self):
        # A real close can invoke on_revoke, including after a failed write.
        self.on_revoke(self, [TopicPartition("gcn.heartbeat", 0)])
        self.closed = True


@pytest.fixture
def storage(tmp_path, monkeypatch):
    settings = {"DB_PATH": tmp_path / "main.db"}
    monkeypatch.setattr("database.database.read_config", lambda: settings)
    monkeypatch.setattr("database.schema.read_config", lambda: settings)
    config = yaml.safe_load(provider.HeartbeatConsumer.config_path.read_text())
    config.update(batch_size=2, flush_interval_seconds=10)
    config_path = tmp_path / "heartbeat.yaml"
    config_path.write_text(yaml.safe_dump(config, sort_keys=False))
    monkeypatch.setattr(provider.HeartbeatConsumer, "config_path", config_path)
    initialize_database(config_path)
    clock = Clock()
    monkeypatch.setattr(base, "monotonic", clock)
    return SimpleNamespace(clock=clock, config=config)


def stored():
    return read_query("SELECT * FROM nasa_gcn_heartbeat ORDER BY kafka_partition, kafka_offset")


def test_size_batches_are_in_sqlite_before_offsets_are_committed(storage):
    client = FakeConsumer(storage.clock, [FakeMessage(i) for i in (100, 101, 102)])
    visible_at_commit = []
    client.before_commit = lambda: visible_at_commit.append(len(stored()))
    consumer = provider.HeartbeatConsumer(consumer=client)

    assert consumer.run(max_messages=3) == 3
    assert visible_at_commit == [2, 3]
    assert client.commits == [
        {("gcn.heartbeat", 0): 102}, {("gcn.heartbeat", 0): 103},
    ]
    assert client.topics == ["gcn.heartbeat"]
    assert client.closed
    data = stored()
    assert list(data.columns) == ["alert_datetime", "kafka_partition", "kafka_offset"]
    assert data["alert_datetime"].eq("2026-11-27T00:15:03.988443+00:00").all()


def test_small_batch_flushes_on_timer_even_without_new_messages(storage):
    client = FakeConsumer(storage.clock, [FakeMessage(100)])
    consumer = provider.HeartbeatConsumer(consumer=client)
    commit_times = []
    client.before_commit = lambda: commit_times.append(storage.clock.now)

    assert consumer.run(duration=12) == 1
    assert commit_times == [10]
    assert len(stored()) == 1


def test_failed_database_write_does_not_commit_or_retry_during_close(storage, monkeypatch):
    client = FakeConsumer(storage.clock, [FakeMessage(100)])
    consumer = provider.HeartbeatConsumer(consumer=client)
    attempts = []

    def fail_write(*args, **kwargs):
        attempts.append(1)
        raise sqlite3.OperationalError("disk full")

    monkeypatch.setattr(base, "upsert", fail_write)
    with pytest.raises(sqlite3.OperationalError, match="disk full"):
        consumer.run(max_messages=1)

    assert len(attempts) == 1
    assert client.commits == []
    assert stored().empty
    assert client.closed


def test_restart_replays_written_but_uncommitted_message_without_duplicates(storage):
    first = FakeConsumer(storage.clock, [FakeMessage(100)])

    def fail_commit():
        raise KafkaException(KafkaError(KafkaError._TIMED_OUT))

    first.before_commit = fail_commit
    with pytest.raises(KafkaException):
        provider.HeartbeatConsumer(consumer=first).run(max_messages=1)
    assert len(stored()) == 1
    assert first.commits == []
    assert first.closed

    restarted = FakeConsumer(storage.clock, [FakeMessage(100), FakeMessage(101)])
    provider.HeartbeatConsumer(consumer=restarted).run(max_messages=2)

    assert stored()["kafka_offset"].tolist() == [100, 101]
    assert restarted.commits == [{("gcn.heartbeat", 0): 102}]


def test_offsets_are_committed_separately_for_each_partition(storage):
    client = FakeConsumer(storage.clock, [
        FakeMessage(100, partition=0), FakeMessage(100, partition=1),
    ])
    provider.HeartbeatConsumer(consumer=client).run(max_messages=2)

    assert len(stored()) == 2
    assert client.commits == [{("gcn.heartbeat", 0): 101, ("gcn.heartbeat", 1): 101}]


@pytest.mark.parametrize("stop_method", ["stop", "interrupt"])
def test_stop_flushes_partial_batch_and_closes_client(storage, stop_method):
    client = FakeConsumer(storage.clock)
    consumer = provider.HeartbeatConsumer(consumer=client)
    stop = consumer.stop if stop_method == "stop" else KeyboardInterrupt()
    client.messages.extend([FakeMessage(100), stop])

    assert consumer.run() == 1
    assert len(stored()) == 1
    assert client.commits == [{("gcn.heartbeat", 0): 101}]
    assert client.closed


def test_rebalance_saves_pending_batch_before_handoff(storage):
    client = FakeConsumer(storage.clock)
    client.messages.extend([
        FakeMessage(100),
        lambda: client.on_revoke(client, [TopicPartition("gcn.heartbeat", 0)]),
    ])
    provider.HeartbeatConsumer(consumer=client).run(duration=3)

    assert len(stored()) == 1
    assert client.commits == [{("gcn.heartbeat", 0): 101}]


def test_lost_partition_is_left_for_replay_without_dropping_owned_partition(storage):
    client = FakeConsumer(storage.clock)
    consumer = provider.HeartbeatConsumer(consumer=client)
    consumer.config["batch_size"] = 100
    client.messages.extend([
        FakeMessage(100, partition=0), FakeMessage(100, partition=1),
        lambda: client.on_lost(client, [TopicPartition("gcn.heartbeat", 0)]),
        FakeMessage(101, partition=1),
    ])
    consumer.run(max_messages=3)

    assert stored()["kafka_partition"].tolist() == [1, 1]
    assert client.commits == [{("gcn.heartbeat", 1): 102}]


@pytest.mark.parametrize("payload", [b"not JSON", b'{"alert_datetime": "not a date"}'])
def test_invalid_payload_is_not_acknowledged(storage, payload):
    client = FakeConsumer(storage.clock, [FakeMessage(100, value=payload)])
    with pytest.raises(ValueError):
        provider.HeartbeatConsumer(consumer=client).run(max_messages=1)
    assert client.commits == []
    assert stored().empty
    assert client.closed


def test_connection_uses_stable_group_and_manual_commits(storage, monkeypatch):
    captured = {}
    monkeypatch.setenv("GCN_CLIENT_ID", "test-client")
    monkeypatch.setenv("GCN_CLIENT_SECRET", "test-secret")
    monkeypatch.setattr(base, "Consumer", lambda config: captured.update(config))

    provider.HeartbeatConsumer()

    assert captured["group.id"] == "commod-nasa-gcn-heartbeat"
    assert captured["auto.offset.reset"] == "latest"
    assert captured["enable.auto.commit"] is False
    assert captured["enable.auto.offset.store"] is False
    assert captured["allow.auto.create.topics"] is False
    assert captured["security.protocol"] == "SASL_SSL"
    assert Path(captured["ssl.ca.location"]).exists()


def test_oauth_callback_returns_token_and_expiration_for_client_refresh(storage, monkeypatch):
    requests = []

    def token_response(request, **kwargs):
        requests.append(request)
        return BytesIO(b'{"access_token": "test-token", "expires_in": 3600}')

    monkeypatch.setattr(provider, "urlopen", token_response)
    monkeypatch.setattr(provider.time, "time", lambda: 1000)
    consumer = provider.HeartbeatConsumer(consumer=FakeConsumer(storage.clock))
    consumer._client_id = "test-client"
    consumer._client_secret = "test-secret"

    assert consumer._oauth_token("") == ("test-token", 4600)
    assert requests[0].full_url == "https://auth.gcn.nasa.gov/oauth2/token"
    assert requests[0].data == b"grant_type=client_credentials"
    assert requests[0].get_header("Authorization").startswith("Basic ")
