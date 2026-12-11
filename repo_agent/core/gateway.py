"""Task-scoped transport for the budgeted Gateway Chat Completions contract."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from http.client import HTTPException
import ipaddress
import json
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import uuid4


ERROR_CODES = frozenset({
    'agent_task_required', 'agent_task_forbidden', 'agent_endpoint_forbidden',
    'invalid_agent_request', 'agent_no_eligible_model', 'agent_request_preparation_failed',
    'agent_budget_exhausted', 'agent_budget_unavailable', 'agent_attempt_conflict',
})
BUDGET_STATUSES = {'settled', 'pending_settlement', 'unknown', 'receipt_unconfirmed'}
USAGE_SOURCES = {'provider', 'estimated', 'unknown'}


class GatewayError(RuntimeError):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


@dataclass
class _TaskBinding:
    task_id: str
    exhausted: bool = False


@dataclass(frozen=True)
class GatewayCall:
    """The body and UUID travel together if an operator explicitly replays a call."""
    task_id: str
    request_id: str
    payload: bytes


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def gateway_endpoint(value):
    try:
        url = urlsplit(value)
        port = url.port
        hostname = url.hostname
    except ValueError:
        raise GatewayError('gateway_invalid_endpoint') from None
    if (not hostname or url.username is not None or url.password is not None
            or url.query or url.fragment or url.path not in ('/v1', '/v1/', '/v1/chat/completions')
            or port == 0 or any(ord(char) <= 32 for char in value)):
        raise GatewayError('gateway_invalid_endpoint')
    if url.scheme != 'https':
        try:
            loopback = ipaddress.ip_address(hostname).is_loopback
        except ValueError:
            loopback = hostname == 'localhost'
        if url.scheme != 'http' or not loopback:
            raise GatewayError('gateway_invalid_endpoint')
    return url._replace(path='/v1/chat/completions').geturl()


class GatewayTransport:
    def __init__(self, base_url, api_key, tasks):
        self.endpoint = gateway_endpoint(base_url)
        if not re.fullmatch(r'(?:sk-)?agent_[0-9a-zA-Z]{32,80}', api_key):
            raise GatewayError('gateway_invalid_credential')
        self.api_key = api_key
        try:
            self.tasks = json.loads(tasks)
        except ValueError:
            raise GatewayError('gateway_invalid_task_mapping') from None
        if (not isinstance(self.tasks, dict) or any(
            not local or not isinstance(remote, str) or not re.fullmatch(r'[!-~]{1,255}', remote)
            for local, remote in self.tasks.items()
        )):
            raise GatewayError('gateway_invalid_task_mapping')
        self._binding = ContextVar('gateway_task', default=None)

    @contextmanager
    def bind_task(self, local_task_id):
        task = self.tasks.get(local_task_id)
        if task is None:
            raise GatewayError('gateway_task_unregistered')
        binding = _TaskBinding(task)
        token = self._binding.set(binding)
        try:
            yield binding
        finally:
            self._binding.reset(token)

    def _bound_task(self):
        binding = self._binding.get()
        if binding is None:
            raise GatewayError('gateway_task_unbound')
        if binding.exhausted:
            raise GatewayError('agent_budget_exhausted')
        return binding

    def prepare(self, payload):
        return GatewayCall(self._bound_task().task_id, str(uuid4()), payload)

    def send(self, call, timeout, event):
        binding = self._bound_task()
        if binding.task_id != call.task_id:
            raise GatewayError('gateway_task_mismatch')
        request = Request(self.endpoint, data=call.payload, method='POST', headers={
            'Authorization': 'Bearer ' + self.api_key,
            'Content-Type': 'application/json',
            'X-Agent-Task-ID': call.task_id,
            'X-Agent-Request-ID': call.request_id,
        })
        correlation = {'gatewayTaskId': call.task_id, 'gatewayRequestId': call.request_id}
        event({'type': 'gateway_request', **correlation})
        fields = {**correlation, 'attemptId': None, 'budgetStatus': None, 'usageSource': 'unknown'}
        status = None
        # No environment proxy, redirect or retry may carry the dedicated credential elsewhere.
        opener = build_opener(ProxyHandler({}), _NoRedirect())
        try:
            with opener.open(request, timeout=timeout) as response:
                status = response.status
                fields.update(self._metadata(response.headers))
                if (not 200 <= status < 300 or response.headers.get('X-Agent-Request-ID') != call.request_id
                        or fields['attemptId'] is None or fields['budgetStatus'] is None
                        or fields['usageSource'] == 'provider' and fields['providerTokens'] is None):
                    raise GatewayError('gateway_invalid_response')
                data = json.load(response)
        except HTTPError as error:
            status = error.code
            with error:
                fields.update(self._metadata(error.headers))
                code = 'gateway_redirect_rejected' if 300 <= status < 400 else 'gateway_http_error'
                if status >= 400:
                    try:
                        supplied = json.loads(error.read(65_536))['error']['code']
                    except (OSError, HTTPException, ValueError, KeyError, TypeError):
                        supplied = None
                    if isinstance(supplied, str) and supplied in ERROR_CODES:
                        code = supplied
            if code == 'agent_budget_exhausted':
                binding.exhausted = True
            event({'type': 'gateway_response', **fields, 'httpStatus': status, 'errorCode': code})
            raise GatewayError(code) from None
        except GatewayError as error:
            event({'type': 'gateway_response', **fields, 'httpStatus': status, 'errorCode': error.code})
            raise
        except (URLError, OSError, HTTPException, ValueError) as error:
            cause = error.reason if isinstance(error, URLError) else error
            code = 'gateway_timeout' if isinstance(cause, TimeoutError) else 'gateway_transport_error'
            event({'type': 'gateway_response', **fields, 'httpStatus': status, 'errorCode': code})
            raise GatewayError(code) from None
        event({'type': 'gateway_response', **fields, 'httpStatus': status, 'errorCode': None})
        return data, fields

    @staticmethod
    def _metadata(headers):
        attempt = headers.get('X-Agent-Attempt-ID', '')
        status = headers.get('X-Agent-Budget-Status')
        usage = headers.get('X-Agent-Usage-Source')
        tokens = headers.get('X-Agent-Provider-Tokens', '')
        return {
            'attemptId': attempt if re.fullmatch(r'[0-9a-f]{64}', attempt) else None,
            'budgetStatus': status if status in BUDGET_STATUSES else None,
            'usageSource': usage if usage in USAGE_SOURCES else 'unknown',
            'providerTokens': int(tokens) if usage == 'provider' and re.fullmatch(r'[0-9]{1,19}', tokens) else None,
        }
