"""Run the production PostgreSQL queue, Worker pool, Agent and Gateway adapter against a local test stack."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Event
import time

from repo_agent.backend.repositories.database_task_store import DatabaseTaskStore
from repo_agent.backend.repositories.task_projects import TaskProjects
from repo_agent.backend.services.task_service import TaskService
from repo_agent.backend.services.worker_pool import WorkerPool


CASES = {'repair': 'repair', 'parallel-a': 'parallel-a', 'parallel-b': 'parallel-b',
         'shared-a': 'shared-worker', 'shared-b': 'shared-worker', 'empty-budget': 'empty-budget',
         'missing-usage-worker': 'missing-usage-worker'}


def fixture(root):
    repository = root / 'repo'
    repository.mkdir()
    (repository / 'calc.py').write_text('def add(a, b):\n    return a - b\n', encoding='utf-8')
    (repository / 'tests').mkdir()
    (repository / 'tests/test_calc.py').write_text(
        'from calc import add\n\ndef test_add():\n    assert add(2, 3) == 5\n', encoding='utf-8')
    git = ['git', '-C', str(repository), '-c', 'user.name=Phase 4 Fixture', '-c', 'user.email=phase4@example.invalid']
    for args in (['init', '-q'], ['add', '.'], ['commit', '-qm', 'Frozen synthetic defect and regression']):
        subprocess.run(git + args, check=True, capture_output=True)
    head = subprocess.check_output(git + ['rev-parse', 'HEAD'], text=True).strip()
    config = root / 'projects.json'
    config.write_text(json.dumps({'projects': [{'projectId': 'sample', 'name': 'Phase 4 fixture', 'repo': 'repo'}]}),
                      encoding='utf-8')
    return config, head


def enqueue(service):
    ids = {}
    for case in CASES:
        repair = case == 'repair'
        record = service.create({
            'projectId': 'sample', 'revision': 'HEAD', 'kind': 'fix_bug' if repair else 'read_code',
            'current': f'PHASE4_{case} Synthetic add fixture',
            'expected': 'add returns the sum of the inputs' if repair else 'Report a read-only observation',
            'allowedPaths': ['calc.py'] if repair else [], 'allowTests': repair,
            'checkTargets': ['tests/test_calc.py'] if repair else [], 'maxSteps': 10,
        })
        task_id = record['taskId']
        assert service.prepare(task_id, {})['status'] == 'prepared'
        status, _ = service.execution.start(task_id, {})
        assert status == 202
        ids[case] = task_id
    return ids


def run_pool(service, ids):
    service.execution.queue.store.root.mkdir(parents=True, exist_ok=True)
    pool = WorkerPool(service.execution.queue, service.execution.execution, workers=3, poll_seconds=0.05)
    stop = Event()
    with ThreadPoolExecutor(1) as controller:
        worker = controller.submit(pool.run, stop)
        try:
            deadline = time.monotonic() + 120
            while time.monotonic() < deadline:
                if worker.done():
                    worker.result()
                    raise AssertionError('Worker ended before draining the queue')
                states = service.execution.queue.get_many(list(ids.values()))
                if len(states) == len(ids) and all(state['status'] in ('terminated', 'unknown') for state in states.values()):
                    return states
                time.sleep(0.1)
            raise AssertionError('Worker did not complete the integration queue')
        finally:
            stop.set()
            worker.result(timeout=25)


def trace_for(service, task_id):
    directory = service.execution.execution._directory(task_id)
    trace, = (directory / 'trace').glob('*.jsonl')
    return [json.loads(line) for line in trace.read_text(encoding='utf-8').splitlines()]


def run(output):
    modes = {'CODING_AGENT_GATEWAY_MODE': 'on', 'CODING_AGENT_GATEWAY_URL': 'http://127.0.0.1:13812/v1',
             'LLM_PROVIDER': 'openai_compatible', 'LLM_PROFILE': 'gpt', 'GPT_MODEL': 'gpt-4o-mini',
             'CODING_AGENT_CONTEXT_TOKENS': '128000', 'CODING_AGENT_OUTPUT_TOKENS': '1024',
             'CODING_AGENT_TOTAL_TOKENS': '200000', 'CODING_AGENT_TOKENIZER': 'tiktoken:o200k_base'}
    os.environ.update(modes)
    with tempfile.TemporaryDirectory(prefix='p4-', dir=output.parent) as temporary:
        root = Path(temporary)
        config, head = fixture(root)
        store = DatabaseTaskStore(root / 'tasks', root / 'runs', root / 'work', os.environ['PHASE4_WORKER_DSN'])
        try:
            service = TaskService(store, TaskProjects(config), workspace_root=root / 'work', project_root=root)
            ids = enqueue(service)
            os.environ['CODING_AGENT_GATEWAY_TASKS'] = json.dumps({task_id: CASES[case] for case, task_id in ids.items()})
            states = run_pool(service, ids)
            report = {'python': sys.version.split()[0], 'fixtureCommit': head, 'workerSlots': 3, 'cases': {}}
            for case, task_id in ids.items():
                state = states[task_id]
                assert state['status'] == 'terminated', state
                result = service.execution.result(task_id)
                trace = trace_for(service, task_id)
                relevant = [row for row in trace if row['type'] in ('gateway_request', 'gateway_response', 'model_usage',
                                                                   'evaluation_budget_settlement', 'decision')]
                entry = {'localTaskId': task_id, 'gatewayTaskId': CASES[case], 'queue': state,
                         'stopReason': result['stopReason'], 'events': relevant,
                         'tokenAccounting': result['tokenAccounting'], 'checks': {
                             'status': result['finalChecks']['status'], 'counts': result['finalChecks']['counts']},
                         'changedPaths': result['review']['changedPaths']}
                if case == 'repair':
                    assert result['stopReason'] == 'agent_reported_finished', result['stopReason']
                    assert result['review']['changedPaths'] == ['calc.py']
                    assert result['finalChecks']['status'] == 'passed'
                    assert [row['action'] for row in relevant if row['type'] == 'decision'] == [
                        'run_tests', 'read_file', 'replace_lines', 'run_tests', 'finish']
                    observed = [row['result']['data']['passed'] for row in trace
                                if row['type'] == 'observation' and row['action'] == 'run_tests' and row['result']['ok']]
                    assert observed == [False, True], observed
                    entry['inLoopTestsPassed'] = observed
                    directory = service.execution.execution._directory(task_id)
                    patch = (directory / 'candidate.patch').read_bytes()
                    assert b'return a + b' in patch
                    entry['patchSha256'] = sha256(patch).hexdigest()
                    (output.parent / 'repair.patch').write_bytes(patch)
                elif case == 'empty-budget':
                    assert result['stopReason'] == 'agent_budget_exhausted', result['stopReason']
                    assert [event.get('errorCode') for event in relevant if event['type'] == 'gateway_response'] == [
                        'agent_budget_exhausted']
                else:
                    assert result['stopReason'] == 'agent_reported_finished', result['stopReason']
                if case == 'missing-usage-worker':
                    assert result['tokenAccounting']['providerUsageSettledTokens'] == 0
                    assert result['tokenAccounting']['conservativeEstimatedTokens'] > 0
                    usage, = [event for event in relevant if event['type'] == 'model_usage']
                    assert (usage['usageSource'], usage['available'], usage['usage']) == ('estimated', False, {})
                report['cases'][case] = entry
        finally:
            store.close()
    encoded = json.dumps(report, ensure_ascii=False, indent=2) + '\n'
    assert os.environ['CODING_AGENT_GATEWAY_API_KEY'] not in encoded
    output.write_text(encoded, encoding='utf-8')
    print('Production Worker pool and Agent loop integration passed.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    run(parser.parse_args().output.resolve())
