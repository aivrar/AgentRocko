"""Bounded pipe/lifecycle tests; POSIX is the actual WSL bridge boundary."""
import json
import os
import sys
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from agent_rocko.windows_resource_counter import CounterProcessFailure, START_LIMIT_SECONDS, WindowsCounterProcess


@unittest.skipUnless(os.name == 'posix', 'WSL counter transport uses POSIX pipes')
class WindowsCounterProcessTests(unittest.TestCase):
    def client(self, body, **kwargs):
        value = WindowsCounterProcess([sys.executable, '-u', '-c', body], **kwargs)
        self.addCleanup(value.close)
        return value

    def test_fresh_numbered_results_share_process_and_close_is_terminal(self):
        client = self.client("import sys,json\nfor n,line in enumerate(sys.stdin):\n print(line.strip()+'\\t'+json.dumps({'sample':n}),flush=True)")
        self.assertEqual(json.loads(client.query()), {'sample': 0})
        child = client._process
        self.assertEqual(json.loads(client.query()), {'sample': 1})
        self.assertIs(client._process, child)
        client.close()
        self.assertIsNotNone(child.poll())
        self.assertIsNone(client._process)
        with self.assertRaisesRegex(RuntimeError, 'closed'):
            client.query()

    def test_wrong_identity_is_refused_and_process_is_discarded(self):
        client = self.client("import sys\ninput()\nprint('0\\t{}',flush=True)\ninput()")
        with self.assertRaisesRegex(ValueError, 'identity'):
            client.query()
        self.assertIsNone(client._process)

    def test_duplicate_lines_are_not_saved_as_a_later_sample(self):
        client = self.client("import os\nline=input()\nos.write(1,(line+'\\t{}\\n'+line+'\\t{}\\n').encode())\ninput()")
        with self.assertRaisesRegex(ValueError, 'identity'):
            client.query()
        self.assertIsNone(client._process)

    def test_oversized_unterminated_output_is_bounded_before_parsing(self):
        client = self.client("import os\ninput()\nos.write(1,b'x'*20000)\ninput()")
        with self.assertRaises(CounterProcessFailure) as result:
            client.query()
        self.assertEqual(result.exception.kind, 'output_limit')
        self.assertIsNone(client._process)

    def test_incomplete_response_times_out_without_implicit_retry(self):
        client = self.client("import os,time\nline=input()\nos.write(1,(line+'\\t{}').encode())\ntime.sleep(30)", timeout=.2)
        with self.assertRaises(CounterProcessFailure) as result:
            client.query()
        self.assertEqual(result.exception.kind, 'timeout')
        self.assertEqual(client._sequence, 1)
        self.assertIsNone(client._process)

    def test_eof_refuses_instead_of_returning_an_old_observation(self):
        client = self.client("input()")
        with self.assertRaises(CounterProcessFailure) as result:
            client.query()
        self.assertEqual(result.exception.kind, 'exit')
        self.assertIsNone(client._process)

    def test_response_ready_after_deadline_is_not_accepted(self):
        client = self.client("line=input()\nprint(line+'\\t{}',flush=True)\ninput()")
        clock = iter((0, .1, .2, 5))
        with patch('agent_rocko.windows_resource_counter.time', SimpleNamespace(monotonic=lambda: next(clock))):
            with self.assertRaises(CounterProcessFailure) as result:
                client.query()
        self.assertEqual(result.exception.kind, 'timeout')
        self.assertIsNone(client._process)

    def test_concurrent_query_refuses_and_close_joins_the_owned_query(self):
        client = self.client("import time\nline=input()\ntime.sleep(.3)\nprint(line+'\\t{}',flush=True)\ninput()")
        results = []
        def query():
            try:
                results.append(client.query())
            except Exception as error:
                results.append(error)
        thread = threading.Thread(target=query)
        thread.start()
        deadline = time.monotonic() + 3
        while client._process is None and time.monotonic() < deadline:
            time.sleep(.005)
        self.assertIsNotNone(client._process)
        with self.assertRaisesRegex(RuntimeError, 'already in progress'):
            client.query()
        client.close()
        thread.join(timeout=1)
        self.assertFalse(thread.is_alive())
        self.assertEqual(results, [b'{}'])
        self.assertIsNone(client._process)

    @unittest.skipUnless(hasattr(os, 'fork'), 'Owner isolation requires fork')
    def test_fork_cannot_use_or_stop_its_parents_counter(self):
        client = self.client("import sys\nfor line in sys.stdin:\n print(line.strip()+'\\t{}',flush=True)")
        self.assertEqual(client.query(), b'{}')
        child = os.fork()
        if child == 0:
            try:
                try:
                    client.query()
                except RuntimeError:
                    client.close()
                    os._exit(0)
                os._exit(2)
            except BaseException:
                os._exit(3)
        _, status = os.waitpid(child, 0)
        self.assertEqual(os.waitstatus_to_exitcode(status), 0)
        self.assertEqual(client.query(), b'{}')


    def test_readiness_prepares_without_sampling_and_warm_queries_remain_fresh(self):
        client = self.client("import sys,json\nprint('READY',flush=True)\nfor n,line in enumerate(sys.stdin):\n print(line.strip()+'\\t'+json.dumps({'sample':n}),flush=True)",ready_line=b'READY')
        client.ensure_ready()
        child=client._process
        assert client._sequence == 0
        client.ensure_ready()
        assert client._process is child and client._sequence == 0
        assert json.loads(client.query()) == {'sample':0}
        assert json.loads(client.query()) == {'sample':1}
        assert client._process is child

    def test_invalid_readiness_discards_child_before_any_sample_request(self):
        client = self.client("print('WRONG',flush=True)\ninput()",ready_line=b'READY')
        with self.assertRaisesRegex(ValueError,'readiness identity'):
            client.ensure_ready()
        assert client._process is None and client._sequence == 0

    def test_a_slow_start_keeps_its_process_and_takes_no_sample(self):
        client = self.client("import sys,time\ntime.sleep(.5)\nprint('READY',flush=True)\nfor line in sys.stdin:\n print(line.strip()+'\\t{}',flush=True)",ready_line=b'READY',timeout=.05)
        with self.assertRaises(CounterProcessFailure) as failure:
            client.ensure_ready()
        assert failure.exception.kind == 'timeout'
        child = client._process
        assert child is not None and child.poll() is None and client._sequence == 0
        deadline = time.monotonic() + 15
        while True:
            try:
                client.ensure_ready()
                break
            except CounterProcessFailure:
                assert time.monotonic() < deadline
                time.sleep(.05)
        assert client._process is child and client._sequence == 0
        assert client.query() == b'{}' and client._process is child

    def test_a_start_past_its_limit_is_discarded(self):
        client = self.client("import time\ntime.sleep(30)",ready_line=b'READY',timeout=.05)
        with self.assertRaises(CounterProcessFailure):
            client.ensure_ready()
        client._started_at -= START_LIMIT_SECONDS
        with self.assertRaises(CounterProcessFailure):
            client.ensure_ready()
        assert client._process is None and client._sequence == 0

    def test_idle_session_is_recycled_before_its_fixed_120_second_exit(self):
        client = self.client("import sys\nprint('READY',flush=True)\nfor line in sys.stdin:\n print(line.strip()+'\\t{}',flush=True)",ready_line=b'READY')
        assert client.query() == b'{}'
        previous = client._process
        client._last_response = time.monotonic()-115
        client.ensure_ready()
        assert previous.poll() is not None and client._process is not previous
        assert client._sequence == 1
        assert client.query() == b'{}' and client._sequence == 2


if __name__ == '__main__':
    unittest.main()
