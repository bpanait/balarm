"""How the harness connects the phone to the test backend."""

from harness.backend import TestBackend


class FakeAdb:
    def __init__(self):
        self.reversed: list[int] = []

    def reverse(self, port: int) -> None:
        self.reversed.append(port)

    def network_summary(self) -> str:
        return "10.0.2.16/24 dev wlan0"


def test_connects_over_adb_reverse_and_records_the_route(tmp_path):
    backend, adb = TestBackend(tmp_path), FakeAdb()
    assert backend.connect_device(adb).startswith("adb reverse")
    assert adb.reversed == [8000]
    assert backend.device_url == "http://127.0.0.1:8000"
    text = (tmp_path / "network.txt").read_text()
    assert text.startswith("route: adb reverse") and "wlan0" in text
