import io
import json
import unittest
import urllib.error
from unittest.mock import patch
from app.services import freelancer_search as fs
from app.services.lead_engine_service import LeadEngineError


class FreelancerSearchTests(unittest.TestCase):
    @patch('app.services.freelancer_search.urllib.request.build_opener')
    def test_excludes_only_inr_budgets(self, opener):
        projects = [
            {'id': 1, 'title': 'INR job', 'currency': {'code': 'INR'}},
            {'id': 2, 'title': 'Case variant', 'currency': {'code': ' inr '}},
            {'id': 3, 'title': 'Dollar job', 'currency': {'code': 'USD'}},
            {'id': 4, 'title': 'Unknown currency'},
            {'id': 5, 'title': 'Euro job', 'currency': {'code': 'EUR'}},
        ]
        opener.return_value.open.return_value.__enter__.return_value.read.return_value = json.dumps({'result': {'projects': projects}}).encode()
        results = fs._request('test-token', 'website')
        self.assertEqual([p['id'] for p in results], [3, 4, 5])

    @patch('app.services.freelancer_search.urllib.request.build_opener')
    def test_search_is_get_only_and_preserves_listing_evidence(self, opener):
        data = {'result': {'projects': [{'id': 42, 'title': 'Website design', 'seo_url': 'website-design/example', 'description': 'Need a website', 'budget': {'minimum': 50, 'maximum': 100}, 'currency': {'code': 'USD'}}]}}
        opener.return_value.open.return_value.__enter__.return_value.read.return_value = json.dumps(data).encode()
        results = fs._request('secret-test-token', 'website')
        self.assertEqual(results[0]['url'], 'https://www.freelancer.com/projects/website-design/example')
        self.assertEqual(results[0]['budget_minimum'], 50)
        req = opener.return_value.open.call_args.args[0]
        self.assertEqual(req.method, 'GET')
        self.assertNotIn('secret-test-token', req.full_url)
        self.assertEqual(req.get_header('Freelancer-oauth-v1'), 'secret-test-token')

    @patch('app.services.freelancer_search.keyring.set_password')
    @patch('app.services.freelancer_search._request')
    def test_connection_checks_access_before_saving(self, request, save):
        request.side_effect = LeadEngineError('not authorized')
        with self.assertRaises(LeadEngineError): fs.connect('token')
        save.assert_not_called()
        request.side_effect = None
        fs.connect('token')
        save.assert_called_once_with(fs.SERVICE, fs.ACCOUNT, 'token')

    @patch('app.services.freelancer_search.urllib.request.build_opener')
    def test_unauthorized_and_bad_response_do_not_return_leads(self, opener):
        opener.return_value.open.side_effect = urllib.error.HTTPError('https://example.test', 403, '', {}, io.BytesIO())
        with self.assertRaisesRegex(LeadEngineError, 'authorize'): fs._request('token', 'website')
        opener.return_value.open.side_effect = None
        opener.return_value.open.return_value.__enter__.return_value.read.return_value = b'{"result":{}}'
        with self.assertRaisesRegex(LeadEngineError, 'unexpected'): fs._request('token', 'website')

    def test_search_requires_authorization(self):
        with patch('app.services.freelancer_search.keyring.get_password', return_value=None):
            with self.assertRaisesRegex(LeadEngineError, 'Connect'): fs.search('website')
