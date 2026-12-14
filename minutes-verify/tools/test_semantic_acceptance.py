"""Offline checks of fixture contracts, layer isolation and manual acceptance gates."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import subprocess
import sys
import unittest

from minutes_worker import reference
from minutes_worker.store import encode
from semantic_acceptance import REPO, Script, run_suite, score
from semantic_corpus import DIMENSIONS, LAYERS, checks_for, events, load_suite, validate_case


class GoldEcho:
    """Deliberately simple protocol fixture, NOT a semantic evaluator or a model baseline."""
    def __init__(self, case, layer, empty_extraction=False):
        self.case, self.layer, self.empty = case, layer, empty_extraction

    def complete(self, messages):
        if self.layer == 'extraction':
            assert messages[0].content == reference.SYSTEM
            return encode(dict(evidences=[] if self.empty else self.case['gold_evidences']))
        data = json.loads(messages[1].content)
        if self.layer == 'minutes':
            statement = data['VISIBLE_TAIL'] + ''.join(e['statement'] for e in data['NEW_UPDATES'])
            ids = list(dict.fromkeys(e['evidence_id'] for e in data['TAIL_SUPPORT'] + data['NEW_UPDATES']))
            return encode(dict(tail_blocks=[dict(markdown=statement, evidence_ids=ids)]))
        return encode(dict(matters=[dict(subject=self.case['title'], remaining=[], summary=dict(
            text=''.join(e['statement'] for e in data['basis']), refs=[e['ref'] for e in data['basis']]))]))


class CorpusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.suite = load_suite()

    def test_ten_public_cases_cover_three_layers_and_all_dimensions(self):
        self.assertEqual(len(self.suite['cases']), 10)
        dimensions = set()
        for case in self.suite['cases']:
            for layer in LAYERS:
                checks = checks_for(case, layer)
                self.assertGreater(len(checks), 4)
                dimensions.update(c['dimension'] for c in checks)
        self.assertEqual(dimensions, set(DIMENSIONS))

    def test_long_noise_expands_to_ordinary_events_and_expected_fifteen_references(self):
        case = self.suite['cases'][-1]
        sources, focus = events(case)
        self.assertEqual(len(sources), 259)
        self.assertEqual(focus[0]['seq'], 259)
        self.assertEqual(len(case['reference_event_ids']), 15)
        self.assertEqual(sources[6]['reference_readers'], ['B'])
        self.assertEqual([e['seq'] for e in sources], list(range(1, 260)))

    def test_gold_unknown_or_history_only_sources_are_rejected(self):
        for ids in (['invented'], ['h1']):
            case = deepcopy(self.suite['cases'][4])
            case['gold_evidences'][0]['source_event_ids'] = ids
            with self.assertRaises(ValueError):
                validate_case(case)

    def test_reference_contract_is_machine_checked_not_keyword_scored(self):
        case = deepcopy(self.suite['cases'][5])
        case['reference_event_ids'].append('h2')
        with self.assertRaisesRegex(ValueError, 'Reference contract'):
            validate_case(case)

    def test_invalid_or_duplicate_criteria_are_rejected(self):
        for field, value in (('layers', ['typo']), ('source_event_ids', ['unknown']),
                             ('severity', 'optional'), ('dimension', 'format')):
            case = deepcopy(self.suite['cases'][0])
            case['checks'][0][field] = value
            with self.assertRaises(ValueError):
                validate_case(case)
        case = deepcopy(self.suite['cases'][0])
        case['checks'].append(deepcopy(case['checks'][0]))
        with self.assertRaises(ValueError):
            validate_case(case)

    def test_source_validation_includes_trusted_readers_and_visibility_run(self):
        for change in (dict(reference_readers=['A', 'A']), dict(lane='other'), dict(repeat=0)):
            case = deepcopy(self.suite['cases'][0])
            case['focus'][1].update(change)
            with self.assertRaises(ValueError):
                validate_case(case)


class AcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.full = load_suite()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'run'
        self.suite = dict(self.full, cases=self.full['cases'][:1])

    def run_probe(self, suite=None, factory=None):
        return run_suite(suite or self.suite, self.root,
                         factory or (lambda case, layer: GoldEcho(case, layer)), 'scripted', 'tool-test-only')

    def review(self, passed=False):
        value = json.loads((self.root / 'review.json').read_text())
        if passed:
            value['reviewer'] = 'offline-tool-test (not a semantic baseline)'
            for result in value['results']:
                for check in result['checks'].values():
                    check.update(verdict='pass', note='仅验证评分工具接受显式判断，不代表模型质量结论。')
        return value

    def artifact(self, case, layer):
        return json.loads((self.root / case / layer / 'artifact.json').read_text())

    def test_full_suite_thirty_probes_complete_but_remain_semantically_pending(self):
        manifest = self.run_probe(self.full)
        self.assertEqual(len(manifest['results']), 30)
        self.assertEqual(manifest['execution_status'], 'complete')
        result = score(self.full, self.root, self.review())
        self.assertEqual(result['execution_status'], 'complete')
        self.assertEqual(result['semantic_status'], 'pending')
        self.assertEqual(result['acceptance_status'], 'pending')
        self.assertEqual(result['execution'], 'scripted')
        self.assertEqual(self.artifact('SA08', 'minutes')['calls'], 0)
        self.assertEqual(self.artifact('SA08', 'brief')['calls'], 0)
        self.assertEqual(self.artifact('SA08', 'brief')['result']['matters'], [])

    def test_failed_empty_extraction_cannot_contaminate_gold_downstream_inputs(self):
        self.run_probe(factory=lambda case, layer: GoldEcho(case, layer, empty_extraction=True))
        self.assertEqual(self.artifact('SA01', 'extraction')['result']['evidences'], [])
        minutes = self.artifact('SA01', 'minutes')
        self.assertIn('上月合同', minutes['result']['fixed_markdown'])
        self.assertEqual(minutes['result']['evidence_count'], 3)
        for layer in ('minutes', 'brief'):
            data = json.loads((self.root / 'SA01' / layer / 'input.json').read_text())
            self.assertEqual(len(data['gold_evidences']), 3)
            self.assertEqual(self.artifact('SA01', layer)['input_basis'], 'gold-evidence')
        # Completion of valid empty extraction is deliberately not a semantic pass.
        self.assertEqual(score(self.suite, self.root, self.review())['semantic_status'], 'pending')

    def test_protocol_failure_does_not_get_hidden_by_complete_manual_ratings(self):
        factory = lambda case, layer: Script(['bad'] * 3) if layer == 'minutes' else GoldEcho(case, layer)
        manifest = self.run_probe(factory=factory)
        self.assertEqual(manifest['execution_status'], 'failed')
        self.assertEqual(self.artifact('SA01', 'minutes')['runtime_status'], 'retry_wait')
        self.assertEqual(self.artifact('SA01', 'minutes')['calls'], 3)
        result = score(self.suite, self.root, self.review(passed=True))
        self.assertEqual(result['semantic_status'], 'passed')
        self.assertEqual(result['acceptance_status'], 'failed')

    def test_one_critical_failure_blocks_regardless_of_other_passes(self):
        self.run_probe()
        review = self.review(passed=True)
        check = review['results'][2]['checks']['common.attribution']
        check.update(verdict='fail', note='工具反例：将Bot答复错误归到人类。')
        result = score(self.suite, self.root, review)
        self.assertEqual(result['acceptance_status'], 'failed')
        self.assertEqual(result['layers']['brief']['critical_failures'], 1)
        self.assertEqual(result['layers']['minutes']['semantic_passed'], 1)

    def test_one_unreviewed_criterion_keeps_acceptance_pending(self):
        self.run_probe()
        review = self.review(passed=True)
        review['results'][0]['checks']['capabilities'].update(verdict='pending', note='')
        self.assertEqual(score(self.suite, self.root, review)['acceptance_status'], 'pending')

    def test_judgment_requires_reviewer_and_rationale(self):
        self.run_probe()
        for field in ('reviewer', 'note'):
            review = self.review(passed=True)
            if field == 'reviewer':
                review['reviewer'] = ''
            else:
                review['results'][0]['checks']['capabilities']['note'] = ''
            with self.assertRaisesRegex(ValueError, 'reviewer and rationale'):
                score(self.suite, self.root, review)

    def test_missing_case_or_criterion_is_not_implicitly_passed(self):
        self.run_probe()
        review = self.review(passed=True)
        review['results'].pop()
        with self.assertRaisesRegex(ValueError, 'coverage'):
            score(self.suite, self.root, review)
        review = self.review(passed=True)
        del review['results'][0]['checks']['capabilities']
        with self.assertRaisesRegex(ValueError, 'checks'):
            score(self.suite, self.root, review)

    def test_invalid_verdict_is_rejected(self):
        self.run_probe()
        review = self.review(passed=True)
        review['results'][0]['checks']['capabilities']['verdict'] = 'not_applicable'
        with self.assertRaisesRegex(ValueError, 'verdict'):
            score(self.suite, self.root, review)

    def test_modified_artifact_or_different_suite_cannot_reuse_review(self):
        self.run_probe()
        review = self.review(passed=True)
        changed = deepcopy(self.suite)
        changed['cases'][0]['title'] = 'different fixture'
        with self.assertRaisesRegex(ValueError, 'fingerprint'):
            score(changed, self.root, review)
        artifact = self.root / 'SA01' / 'extraction' / 'artifact.json'
        artifact.write_text(artifact.read_text() + '\n')
        with self.assertRaisesRegex(ValueError, 'Artifact changed'):
            score(self.suite, self.root, review)

    def test_complete_explicit_ratings_pass_only_for_labeled_scripted_run(self):
        self.run_probe()
        result = score(self.suite, self.root, self.review(passed=True))
        self.assertEqual(result['acceptance_status'], 'passed')
        self.assertEqual(result['execution'], 'scripted')

    def test_offline_cli_run_and_score_keep_unreviewed_results_pending(self):
        self.run_probe()
        fixture = Path(self.temp.name) / 'fixture'
        fixture.mkdir()
        (fixture / 'case.json').write_text(encode(self.suite['cases'][0]))
        (fixture / 'suite.json').write_text(encode(dict(schema=self.suite['schema'],
            rubric_version=self.suite['rubric_version'], cases=['case.json'])))
        replies = {}
        for layer in LAYERS:
            calls = sorted((self.root / 'SA01' / layer).glob('call-*.json'))
            replies['SA01/' + layer] = [json.loads(p.read_text())['response'] for p in calls]
        responses = Path(self.temp.name) / 'responses.json'
        responses.write_text(encode(replies))
        output = Path(self.temp.name) / 'cli-run'
        command = [sys.executable, str(Path(__file__).with_name('semantic_acceptance.py')),
                   '--suite', str(fixture / 'suite.json')]
        run = subprocess.run(command + ['run', '--responses', str(responses), '--output', str(output)],
                             cwd=REPO, capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(json.loads(run.stdout)['semantic_status'], 'pending')
        judged = subprocess.run(command + ['score', '--run', str(output)],
                                cwd=REPO, capture_output=True, text=True, timeout=30)
        self.assertEqual(judged.returncode, 1, judged.stderr)
        self.assertEqual(json.loads(judged.stdout)['acceptance_status'], 'pending')
        self.assertTrue((output / 'score.json').is_file())

    def test_existing_output_and_repository_output_are_rejected(self):
        self.run_probe()
        with self.assertRaises(FileExistsError):
            self.run_probe()
        with self.assertRaisesRegex(ValueError, 'outside'):
            run_suite(self.suite, REPO / 'acceptance-test-output', lambda c, l: None, 'scripted', 'none')


if __name__ == '__main__':
    unittest.main()
