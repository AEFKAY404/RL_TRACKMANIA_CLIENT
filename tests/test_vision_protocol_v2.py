import math
import socket
import struct
import unittest

import vision_protocol as p
from vision_client import neutralize_and_close, perform_reset_handshake


class ProtocolV2Tests(unittest.TestCase):
    def test_explicit_sizes(self):
        self.assertEqual(p.FRAME_HEADER_V1.size, 34)
        self.assertEqual(p.FRAME_HEADER_V2.size, 42)
        self.assertEqual(p.COMMAND_HEADER_SIZE, 8)
        self.assertEqual(p.ACTION_COMMAND_SIZE, 28)
        self.assertEqual(p.RESET_COMMAND_SIZE, 8)
        self.assertEqual(p.STATUS_SIZE, 16)

    def test_action_command_round_trip_and_clamp(self):
        packet = p.encode_action_command(7, 3, -2, 2, -1)
        command = p.decode_command(packet)
        self.assertEqual(command.message_type, p.COMMAND_ACTION)
        self.assertEqual(command.action, (-1, 1, 0))
        self.assertEqual((command.episode_id, command.episode_step), (7, 3))

    def test_reset_command_round_trip(self):
        command = p.decode_command(p.encode_reset_command())
        self.assertEqual(command.message_type, p.COMMAND_RESET_EPISODE)
        self.assertIsNone(command.action)

    def test_malformed_unknown_and_nonfinite_rejected(self):
        with self.assertRaises(ValueError): p.decode_command(b"bad")
        with self.assertRaisesRegex(ValueError, "unknown"):
            p.decode_command(p.COMMAND_HEADER.pack(p.COMMAND_MAGIC, 2, 99, 0))
        with self.assertRaises(ValueError):
            p.decode_command(p.COMMAND_HEADER.pack(p.COMMAND_MAGIC, 2, 1, 0))
        with self.assertRaises(ValueError): p.encode_action_command(0, 0, math.nan, 0, 0)
        payload = struct.pack("!II3f", 0, 0, math.inf, 0, 0)
        bad = p.COMMAND_HEADER.pack(p.COMMAND_MAGIC, 2, 1, len(payload)) + payload
        with self.assertRaises(ValueError): p.decode_command(bad)

    def test_v2_frame_carries_episode_metadata(self):
        payload = bytes(160 * 90)
        packet = p.encode_frame_message(
            9, 10, 160, 90, 1, p.ENCODING_RAW, payload,
            protocol_version=2, episode_id=7, episode_step=0,
        )
        header = p.decode_frame_header(packet[:p.FRAME_HEADER_V2_SIZE])
        self.assertEqual((header.episode_id, header.episode_step), (7, 0))

    def test_status_round_trip(self):
        packet = p.encode_status(p.STATUS_RACE_READY, 8, 0)
        self.assertEqual(p.decode_status(packet), (p.STATUS_RACE_READY, 8, 0))

    def test_v3_preserves_v2_layout_and_adds_environment_statuses(self):
        payload = bytes(160 * 90)
        packet = p.encode_frame_message(1, 2, 160, 90, 1, p.ENCODING_RAW, payload,
                                        protocol_version=3, episode_id=9, episode_step=0)
        self.assertEqual(len(packet[:p.FRAME_HEADER_V2_SIZE]), 42)
        header = p.decode_frame_header(packet[:p.FRAME_HEADER_V2_SIZE])
        self.assertEqual((header.version, header.episode_id, header.episode_step), (3, 9, 0))
        for status in (p.STATUS_ENV_PAUSED, p.STATUS_ENV_RECOVERING, p.STATUS_RACE_READY):
            encoded = p.encode_status(status, 9, 0, p.VERSION_3)
            self.assertEqual(len(encoded), 16)
            self.assertEqual(p.decode_status(encoded), (status, 9, 0))
        self.assertEqual(len(p.encode_action_command(9, 0, 0, 0, 0, p.VERSION_3)), 28)
        self.assertEqual(len(p.encode_reset_command(p.VERSION_3)), 8)

    def test_fragmented_v3_command_read(self):
        left, right = socket.socketpair()
        packet = p.encode_action_command(5, 6, -0.5, 0.25, 0, p.VERSION_3)
        try:
            for byte in packet:
                left.sendall(bytes([byte]))
            command = p.recv_command(right)
            self.assertEqual((command.episode_id, command.episode_step), (5, 6))
        finally:
            left.close(); right.close()

    def test_fragmented_command_read(self):
        left, right = socket.socketpair()
        packet = p.encode_action_command(2, 4, 0.25, 1, 0)
        try:
            for byte in packet: left.sendall(bytes([byte]))
            command = p.recv_command(right)
            self.assertEqual(command.action, (0.25, 1, 0))
        finally:
            left.close(); right.close()

    def test_disconnect_path_neutralizes_and_closes(self):
        class Controller:
            reset_called = False
            def reset(self): self.reset_called = True
        class Socket:
            closed = False
            def shutdown(self, _): raise OSError("already disconnected")
            def close(self): self.closed = True
        controller, sock = Controller(), Socket()
        neutralize_and_close(controller, sock)
        self.assertTrue(controller.reset_called)
        self.assertTrue(sock.closed)

    def test_successful_reset_emits_ready_but_failure_does_not(self):
        class Controller:
            def __init__(self): self.resets = 0
            def reset(self): self.resets += 1
        class Socket:
            def __init__(self): self.packets = []
            def sendall(self, packet): self.packets.append(packet)
        class Episode:
            def __init__(self, fail=False): self.episode_id, self.fail = 0, fail
            def reset_and_start_episode(self):
                if self.fail: raise RuntimeError("focus failed")
                self.episode_id += 1

        controller, sock = Controller(), Socket()
        perform_reset_handshake(sock, controller, Episode())
        self.assertEqual([p.decode_status(packet)[0] for packet in sock.packets],
                         [p.STATUS_RESET_ACCEPTED, p.STATUS_RACE_READY])

        controller, sock = Controller(), Socket()
        with self.assertRaisesRegex(RuntimeError, "focus failed"):
            perform_reset_handshake(sock, controller, Episode(fail=True))
        self.assertEqual(len(sock.packets), 1)
        self.assertEqual(p.decode_status(sock.packets[0])[0], p.STATUS_RESET_ACCEPTED)
        self.assertGreater(controller.resets, 0)


if __name__ == "__main__":
    unittest.main()
