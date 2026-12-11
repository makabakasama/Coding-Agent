from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import secrets
from threading import Thread
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from repo_agent.core.gateway import GatewayError
from repo_agent.core.provider import OpenAICompatibleProvider, ProviderError


TEST_KEY = 'agent_' + secrets.token_hex(21)


@contextmanager
def gateway_server(handler):
    class Server(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers['Content-Length']))
            status, fields, value = handler(self.path, self.headers)
            body = json.dumps(value).encode()
            self.send_response(status)
            for name, data in fields.items():
                self.send_header(name, data)
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(('127.0.0.1', 0), Server) as server:
        thread = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.01})
        thread.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}/v1'
        finally:
            server.shutdown()
            thread.join()


def response(headers, *, source='provider'):
    return 200, {
        'X-Agent-Request-ID': headers['X-Agent-Request-ID'], 'X-Agent-Attempt-ID': 'a' * 64,
        'X-Agent-Budget-Status': 'unknown' if source != 'provider' else 'settled',
        'X-Agent-Usage-Source': source, 'X-Agent-Provider-Tokens': '10',
    }, {'choices': [{'message': {'role': 'assistant', 'content': 'ok'}}],
        'usage': {'prompt_tokens': 9800, 'completion_tokens': 200, 'total_tokens': 10000}}


def provider(url):
    env = {'CODING_AGENT_GATEWAY_MODE': 'on', 'CODING_AGENT_GATEWAY_URL': url,
           'CODING_AGENT_GATEWAY_API_KEY': TEST_KEY,
           'CODING_AGENT_GATEWAY_TASKS': '{"first":"server-1","second":"server-2"}'}
    with patch('repo_agent.core.provider.os', SimpleNamespace(environ=env)), patch(
        'repo_agent.core.provider.read_dotenv', return_value={}
    ):
        return OpenAICompatibleProvider(model='test', max_retries=2)


class GatewayProviderTest(unittest.TestCase):
    def test_provider_usage_ignores_body_and_unknown_usage_is_unavailable(self):
        events = []
        with gateway_server(lambda _, headers: response(headers, source=(
            'provider' if headers['X-Agent-Task-ID'] == 'server-1' else 'estimated'))) as url:
            adapter = provider(url)
            adapter.set_event_sink(events.append)
            for task in ('first', 'second'):
                with adapter.gateway.bind_task(task):
                    adapter.respond([{'role': 'user', 'content': 'ping'}])
        usage = [event for event in events if event['type'] == 'model_usage']
        self.assertEqual({'total_tokens': 10}, usage[0]['usage'])
        self.assertEqual(('estimated', False, {}), (usage[1]['usageSource'], usage[1]['available'], usage[1]['usage']))
        self.assertNotIn(TEST_KEY, repr(events))

    def test_context_isolation_and_explicit_replay_reuses_uuid(self):
        received = []
        with gateway_server(lambda _, headers: (
            received.append((headers['X-Agent-Task-ID'], headers['X-Agent-Request-ID'])) or response(headers)
        )) as url:
            adapter = provider(url)
            with self.assertRaisesRegex(ProviderError, 'gateway_task_unbound'):
                adapter.respond([])
            def call(task):
                with adapter.gateway.bind_task(task):
                    transport = adapter.gateway
                    prepared = transport.prepare(b'{}')
                    for _ in range(2):
                        transport.send(prepared, 2, lambda event: None)
            with ThreadPoolExecutor(2) as pool:
                list(pool.map(call, ('first', 'second')))
        self.assertEqual(4, len(received))
        self.assertEqual(2, len(set(received)))
        self.assertEqual({'server-1', 'server-2'}, {task for task, _ in received})
        self.assertEqual(2, len({request for _, request in received}))

    def test_redirect_and_budget_denial_are_terminal_without_retry(self):
        requests = []
        def handler(path, headers):
            requests.append(path)
            if headers['X-Agent-Task-ID'] == 'server-1':
                return 307, {'Location': url + '/other'}, {}
            return 429, {}, {'error': {'code': 'agent_budget_exhausted'}}
        with gateway_server(handler) as url:
            adapter = provider(url)
            self.assertEqual(0, adapter.max_retries)
            with adapter.gateway.bind_task('first'):
                with self.assertRaisesRegex(ProviderError, 'gateway_stream_unsupported'):
                    adapter.respond_stream([])
                with self.assertRaisesRegex(ProviderError, 'gateway_redirect_rejected'):
                    adapter.respond([])
            with adapter.gateway.bind_task('second') as binding:
                with self.assertRaisesRegex(ProviderError, 'agent_budget_exhausted'):
                    adapter.respond([])
                self.assertTrue(binding.exhausted)
                with self.assertRaisesRegex(GatewayError, 'agent_budget_exhausted'):
                    adapter.gateway.prepare(b'{}')
        self.assertEqual(['/v1/chat/completions'] * 2, requests)

    def test_client_timeout_sends_one_request_and_records_unknown_usage(self):
        events, requests = [], []
        def handler(_, headers):
            requests.append(headers['X-Agent-Request-ID'])
            time.sleep(0.4)
            return response(headers)
        with gateway_server(handler) as url:
            adapter = provider(url)
            adapter.timeout = 0.15
            adapter.set_event_sink(events.append)
            with adapter.gateway.bind_task('first'), self.assertRaisesRegex(ProviderError, 'gateway_timeout'):
                adapter.respond([])
        result, = [row for row in events if row['type'] == 'gateway_response']
        self.assertEqual([result['gatewayRequestId']], requests)
        self.assertEqual(('gateway_timeout', 'unknown', None),
                         (result['errorCode'], result['usageSource'], result['attemptId']))

    def test_dedicated_credential_is_rejected_on_the_ordinary_path(self):
        with patch('repo_agent.core.provider.os', SimpleNamespace(environ={})), patch(
            'repo_agent.core.provider.read_dotenv', return_value={}
        ), self.assertRaisesRegex(ProviderError, 'gateway_dedicated_credential_requires_mode'):
            OpenAICompatibleProvider(model='ordinary', base_url='https://ordinary.example/v1',
                                     api_key='sk-' + TEST_KEY)
