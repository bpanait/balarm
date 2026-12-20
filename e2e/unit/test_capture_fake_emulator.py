"""Exercise AudioCapture against a fake emulator gRPC server that behaves like the real one:
packets every 30 ms while audio plays, with capture timestamps, and nothing at all during silence."""

from __future__ import annotations

import threading
import time
from concurrent import futures

import grpc
import numpy as np
import pytest

from harness import ALARM_WAV, emulator_grpc
from harness.audio import AudioCapture, CaptureError
from harness.signal import RATE, load_wav

PACKET = round(0.03 * RATE)


class FakeEmulator:
    def __init__(self, port: int):
        self.pb2, pb2_grpc = emulator_grpc.load()
        self.plan: list[tuple[float, np.ndarray | None]] = []  # (seconds, audio or None for silence)
        self.started = threading.Event()
        self.marks: dict[str, float] = {}
        self.fail = False
        outer = self

        class Servicer(pb2_grpc.EmulatorControllerServicer):
            def streamAudio(self, request, context):
                assert request.samplingRate == RATE
                outer.started.set()
                for label, (seconds, audio) in enumerate(outer.plan):
                    outer.marks[f"segment{label}"] = time.time()
                    if audio is None:
                        time.sleep(seconds)
                        continue
                    for i in range(0, len(audio), PACKET):
                        if outer.fail:
                            context.abort(grpc.StatusCode.UNAVAILABLE, "emulator went away")
                        chunk = audio[i : i + PACKET]
                        yield outer.pb2.AudioPacket(
                            timestamp=int(time.time() * 1e6),
                            audio=(chunk * 32767).astype("<i2").tobytes(),
                        )
                        time.sleep(len(chunk) / RATE)
                outer.marks["end"] = time.time()
                while context.is_active():
                    time.sleep(0.05)  # silence: the real emulator just stops sending

        self.server = grpc.server(futures.ThreadPoolExecutor(max_workers=4))
        pb2_grpc.add_EmulatorControllerServicer_to_server(Servicer(), self.server)
        self.port = self.server.add_insecure_port(f"127.0.0.1:{port}")
        self.server.start()

    def stop(self):
        self.server.stop(0)


@pytest.fixture
def alarm():
    return load_wav(ALARM_WAV)


@pytest.fixture
def fake():
    f = FakeEmulator(0)
    yield f
    f.stop()


def test_onset_presence_and_stop_are_measured(fake, alarm):
    fake.plan = [(0.6, None), (3.0, alarm[: 3 * RATE]), (0.0, None)]
    cap = AudioCapture(f"127.0.0.1:{fake.port}").start()
    try:
        t_start = time.time()
        onset = cap.wait_for_alarm(after=t_start, timeout=5)
        assert abs(onset.epoch - fake.marks["segment1"]) < 0.15
        # Heard once the first period's falling sweep has begun (0.8 s into the period); on a live
        # stream that can be as soon as its first few milliseconds have arrived.
        assert fake.marks["segment1"] + 0.8 - 0.05 <= onset.confirmed <= fake.marks["segment1"] + 1.1 + 0.15
        assert cap.assert_present(onset.epoch, onset.epoch + 3.0)["windows_heard"] == "1/1"
        stop = cap.wait_for_stop(after=onset.epoch, timeout=5)
        # The diagnostic waveform score needs whole periods: score a window around the alarm.
        assert cap.pattern_score(onset.epoch - 0.3, stop + 0.6) > 0.9
        # 3 s of audio = two periods; the last sound (down-chirp) ends 1.1 s into the second.
        assert abs(stop - (fake.marks["segment1"] + 1.5 + 1.1)) < 0.15
    finally:
        cap.stop()


def test_no_alarm_during_silence(fake, alarm):
    fake.plan = [(5.0, None)]
    cap = AudioCapture(f"127.0.0.1:{fake.port}").start()
    try:
        assert cap.assert_no_alarm(1.0)["pattern_score"] == 0.0
        with pytest.raises(AssertionError, match="not heard"):
            cap.wait_for_alarm(after=time.time(), timeout=0.5)
    finally:
        cap.stop()


def test_broken_stream_is_an_infrastructure_error(fake, alarm):
    fake.plan = [(2.0, alarm[: 2 * RATE])]
    cap = AudioCapture(f"127.0.0.1:{fake.port}").start()
    try:
        time.sleep(0.3)
        fake.fail = True
        time.sleep(0.5)
        with pytest.raises(CaptureError):
            cap.wait_for_alarm(after=time.time(), timeout=1)
    finally:
        cap.stop()


def test_unreachable_endpoint_is_an_infrastructure_error():
    with pytest.raises(CaptureError):
        AudioCapture("127.0.0.1:1").start(connect_timeout=0.5)
