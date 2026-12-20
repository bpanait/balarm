"""How the harness picks the phone's route to the test backend."""

from harness.backend import TestBackend

OK = "HTTP/1.1 200 OK\r\ncontent-type: application/json\r\n\r\n{\"ok\":true}"


class FakeAdb:
    def __init__(self, replies: dict[str, str]):
        self.replies = replies
        self.reversed: list[int] = []

    def http_probe(self, host: str, port: int) -> str:
        return self.replies.get(host, "")

    def reverse(self, port: int) -> None:
        self.reversed.append(port)

    def network_summary(self) -> str:
        return "10.0.2.16/24 dev wlan0"


def test_prefers_the_emulator_host_alias(tmp_path):
    backend, adb = TestBackend(tmp_path), FakeAdb({"10.0.2.2": OK})
    assert backend.connect_device(adb).startswith("10.0.2.2")
    assert backend.device_url == "http://10.0.2.2:8000"
    assert adb.reversed == []
    text = (tmp_path / "network.txt").read_text()
    assert text.startswith("route: 10.0.2.2") and "-> HTTP/1.1 200 OK" in text


def test_falls_back_to_adb_reverse(tmp_path):
    backend, adb = TestBackend(tmp_path), FakeAdb({"127.0.0.1": OK})
    assert backend.connect_device(adb) == "adb reverse to 127.0.0.1"
    assert backend.device_url == "http://127.0.0.1:8000"
    assert adb.reversed == [8000]
    assert "probe 10.0.2.2:8000/health -> (no reply)" in (tmp_path / "network.txt").read_text()


def test_reverse_is_used_even_when_unverified(tmp_path):
    backend, adb = TestBackend(tmp_path), FakeAdb({"10.0.2.2": "nc: Connection refused"})
    assert backend.connect_device(adb).endswith("(unverified: the probe got no reply)")
    assert backend.device_url == "http://127.0.0.1:8000"
