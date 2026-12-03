"""Traffic shaping's tc commands (services/traffic_service.py) and TrafficConfig's limits."""

import unittest

from pydantic import ValidationError

from models.traffic import TrafficConfig
from services.traffic_service import TrafficService


class TcCommands(unittest.TestCase):
    def build(self, **config):
        return TrafficService()._build_tc_commands("eth0", TrafficConfig(**config))

    def test_netem_for_latency_jitter_and_loss(self):
        self.assertEqual(
            self.build(latency_ms=100, jitter_ms=20, packet_loss_percent=5),
            ["tc qdisc add dev eth0 root netem delay 100.0ms 20.0ms loss 5.0% 25%"])

    def test_netem_carries_the_rate_with_other_shaping(self):
        self.assertEqual(self.build(latency_ms=10, bandwidth_mbps=50),
                         ["tc qdisc add dev eth0 root netem delay 10.0ms rate 50.0mbit"])

    def test_tbf_for_bandwidth_alone(self):
        self.assertEqual(self.build(bandwidth_mbps=100),
                         ["tc qdisc add dev eth0 root tbf rate 100.0mbit burst 1250kb latency 50ms"])

    def test_nothing_without_shaping(self):
        self.assertEqual(self.build(), [])
        self.assertEqual(self.build(latency_ms=0, packet_loss_percent=0), [])


class Limits(unittest.TestCase):
    def test_upper_bounds(self):
        for field, value in [("latency_ms", 10001), ("jitter_ms", 5001), ("bandwidth_mbps", 10001),
                             ("packet_loss_percent", 101), ("correlation_percent", 101)]:
            with self.subTest(field=field), self.assertRaises(ValidationError):
                TrafficConfig(**{field: value})

    def test_lower_bounds(self):
        for field, value in [("latency_ms", -1), ("jitter_ms", -1), ("bandwidth_mbps", 0.05),
                             ("packet_loss_percent", -1), ("correlation_percent", -1)]:
            with self.subTest(field=field), self.assertRaises(ValidationError):
                TrafficConfig(**{field: value})


if __name__ == "__main__":
    unittest.main()
