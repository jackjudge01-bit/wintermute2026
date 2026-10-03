"""Synthetic checks for the user to run. No services or real corpus accessed."""
import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from app import Engine, LocalHTTP


class ExtractionChecks(unittest.TestCase):
    def test_remote_endpoints_rejected(self):
        for url in ('https://example.com', 'http://192.168.1.2:11434', 'http://user:pass@localhost'):
            with self.assertRaises(ValueError):
                LocalHTTP(url)

    def test_no_source_text_is_lost_when_splitting(self):
        engine = object.__new__(Engine)
        engine.config = {'window_chars': 2000, 'overlap_chars': 200}
        text = ''.join(chr(97 + n % 26) for n in range(7101))
        windows = list(engine.windows({'posts': [{'id': 'p1', 'text': text, 'links': []}]}))
        covered = set()
        for window in windows:
            for fragment in window:
                start = fragment['text_start']
                self.assertEqual(fragment['text'], text[start:start + len(fragment['text'])])
                covered.update(range(start, start + len(fragment['text'])))
        self.assertEqual(covered, set(range(len(text))))

    def test_fabricated_evidence_rejected(self):
        result = {'findings': [{'summary': 'Example', 'facts': {}, 'assessment': 'supported',
                               'evidence': [{'post_id': 'p1', 'quote': 'invented'}]}]}
        with self.assertRaises(ValueError):
            Engine.validate(result, [{'id': 'p1', 'text': 'actual source', 'links': []}])

    def test_password_requires_evidence_and_metadata_is_not_model_controlled(self):
        result = {'findings': [{'summary': 'Archive', 'facts': {'password': 'fictional-key'},
            'assessment': 'uncertain', 'job_id': 'model-injected',
            'evidence': [{'post_id': 'p1', 'quote': 'Password: fictional-key'}]}]}
        findings = Engine.validate(result, [{'id': 'p1', 'text': 'Password: fictional-key', 'links': []}])
        self.assertNotIn('job_id', findings[0])
        result['findings'][0]['facts']['password'] = 'invented-key'
        with self.assertRaises(ValueError):
            Engine.validate(result, [{'id': 'p1', 'text': 'Password: fictional-key', 'links': []}])


if __name__ == '__main__':
    unittest.main()
