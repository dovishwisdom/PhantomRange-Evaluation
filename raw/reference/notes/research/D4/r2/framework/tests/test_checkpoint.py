"""Fault injection checks; Windows handle-sharing behavior has its own test."""
from __future__ import annotations

from contextlib import redirect_stderr
import errno
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from d4eval import checkpoint


def windows_error(code):
    error = PermissionError(errno.EACCES, f"injected Windows error {code}")
    error.winerror = code
    return error


class CheckpointTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.path = self.root / "result.json"
        self.old = b'{"status": "running", "phase": "old"}\n'
        self.path.write_bytes(self.old)
        self.result = {"status": "ok", "phase": "finished", "text": "검증", "values": [1, 2]}
        self.stderr = io.StringIO()

    def tearDown(self):
        self.temp.cleanup()

    def test_complete_same_directory_file_is_closed_before_replace(self):
        original_mkstemp, original_replace = tempfile.mkstemp, os.replace
        descriptor = []

        def create(*args, **kwargs):
            pair = original_mkstemp(*args, **kwargs)
            descriptor.append(pair[0])
            return pair

        def replace(source, destination):
            self.assertEqual(Path(source).parent, self.path.parent)
            with self.assertRaises(OSError):
                os.fstat(descriptor[0])
            self.assertEqual(json.loads(Path(source).read_bytes()), self.result)
            self.assertEqual(self.path.read_bytes(), self.old)
            return original_replace(source, destination)

        with patch.object(checkpoint.tempfile, "mkstemp", side_effect=create), \
                patch.object(checkpoint.os, "replace", side_effect=replace):
            metrics = checkpoint.write_checkpoint(self.path, self.result)
        self.assertEqual(metrics, {"attempts": 1, "retries": 0, "retry_sleep_seconds": 0.0})
        self.assertEqual(json.loads(self.path.read_bytes()), self.result)
        self.assertEqual(list(self.root.glob("*.tmp")), [])

    def test_transient_failures_retry_identical_complete_file_and_report_recovery(self):
        original_replace = os.replace
        sources = []

        def replace(source, destination):
            sources.append(Path(source))
            self.assertEqual(json.loads(Path(source).read_bytes()), self.result)
            if len(sources) < 3:
                self.assertEqual(self.path.read_bytes(), self.old)
                raise windows_error(5 if len(sources) == 1 else 32)
            return original_replace(source, destination)

        with patch.object(checkpoint.os, "replace", side_effect=replace), \
                patch.object(checkpoint.time, "sleep") as sleep, redirect_stderr(self.stderr):
            metrics = checkpoint.write_checkpoint(self.path, self.result)
        self.assertEqual(len(set(sources)), 1)
        self.assertEqual([c.args[0] for c in sleep.call_args_list], [0.01, 0.02])
        self.assertEqual(metrics["retries"], 2)
        self.assertAlmostEqual(metrics["retry_sleep_seconds"], 0.03)
        self.assertIn("recovered after 3 attempts", self.stderr.getvalue())
        self.assertEqual(json.loads(self.path.read_bytes()), self.result)

    def test_exhaustion_preserves_previous_result_and_original_exception(self):
        error = windows_error(33)
        with patch.object(checkpoint.os, "replace", side_effect=error) as replace, \
                patch.object(checkpoint.time, "sleep") as sleep, redirect_stderr(self.stderr):
            with self.assertRaises(PermissionError) as caught:
                checkpoint.write_checkpoint(self.path, self.result)
        self.assertIs(caught.exception, error)
        self.assertEqual(replace.call_count, 6)
        self.assertEqual(sleep.call_count, 5)
        self.assertAlmostEqual(sum(c.args[0] for c in sleep.call_args_list), 0.31)
        self.assertEqual(self.path.read_bytes(), self.old)
        remaining = list(self.root.glob("*.tmp"))
        self.assertEqual(len(remaining), 1)
        self.assertEqual(json.loads(remaining[0].read_bytes()), self.result)
        self.assertIn("6 replace attempts", error.__notes__[0])

    def test_nonretryable_errors_propagate_without_wait(self):
        for error in (PermissionError(errno.EACCES, "no Windows code"),
                      OSError(errno.ENOSPC, "disk full"), windows_error(87)):
            with self.subTest(error=str(error)), \
                    patch.object(checkpoint.os, "replace", side_effect=error) as replace, \
                    patch.object(checkpoint.time, "sleep") as sleep, redirect_stderr(self.stderr):
                with self.assertRaises(OSError) as caught:
                    checkpoint.write_checkpoint(self.path, self.result)
                self.assertIs(caught.exception, error)
                self.assertEqual(replace.call_count, 1)
                sleep.assert_not_called()
                self.assertEqual(self.path.read_bytes(), self.old)

    def test_serialization_error_leaves_no_file_and_previous_result_intact(self):
        with self.assertRaises(TypeError):
            checkpoint.write_checkpoint(self.path, {"bad": object()})
        self.assertEqual(self.path.read_bytes(), self.old)
        self.assertEqual(list(self.root.glob("*.tmp")), [])

    def test_temp_write_failure_closes_file_and_never_attempts_replace(self):
        original_fdopen = os.fdopen
        error = OSError(errno.ENOSPC, "injected temporary write failure")
        streams = []

        class FailingStream:
            def __init__(self, stream):
                self.stream = stream

            def __enter__(self):
                return self

            def write(self, data):
                raise error

            def __exit__(self, *args):
                self.stream.close()

        def open_stream(*args, **kwargs):
            stream = original_fdopen(*args, **kwargs)
            streams.append(stream)
            return FailingStream(stream)

        with patch.object(checkpoint.os, "fdopen", side_effect=open_stream), \
                patch.object(checkpoint.os, "replace") as replace, \
                patch.object(checkpoint.time, "sleep") as sleep, redirect_stderr(self.stderr):
            with self.assertRaises(OSError) as caught:
                checkpoint.write_checkpoint(self.path, self.result)
        self.assertIs(caught.exception, error)
        self.assertTrue(streams[0].closed)
        replace.assert_not_called()
        sleep.assert_not_called()
        self.assertEqual(self.path.read_bytes(), self.old)

    def test_initial_checkpoint_can_be_published_without_existing_destination(self):
        self.path.unlink()
        checkpoint.write_checkpoint(self.path, self.result)
        self.assertEqual(json.loads(self.path.read_bytes()), self.result)

    @unittest.skipUnless(os.name == "nt", "requires real Windows file-sharing semantics")
    def test_windows_open_handle_blocks_replace_until_released(self):
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                      wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD,
                                      wintypes.HANDLE)
        kernel.CreateFileW.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel.CloseHandle.restype = wintypes.BOOL
        # GENERIC_READ; FILE_SHARE_READ without FILE_SHARE_DELETE; OPEN_EXISTING.
        handle = kernel.CreateFileW(str(self.path), 0x80000000, 1, None, 3, 0x80, None)
        if handle == wintypes.HANDLE(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            with patch.object(checkpoint.time, "sleep"), redirect_stderr(self.stderr):
                with self.assertRaises(OSError) as caught:
                    checkpoint.write_checkpoint(self.path, self.result)
            self.assertIn(caught.exception.winerror, checkpoint.RETRYABLE_WINDOWS_ERRORS)
            self.assertEqual(self.path.read_bytes(), self.old)
        finally:
            kernel.CloseHandle(handle)
        checkpoint.write_checkpoint(self.path, self.result)
        self.assertEqual(json.loads(self.path.read_bytes()), self.result)


if __name__ == "__main__":
    unittest.main()
