import asyncio, json, unittest
from unittest.mock import patch
from app.services.voice_service import _freelancer_command_queries, stream_local_voice_reply, validate_local_voice_request, VoiceServiceError
from app.services.lead_engine_service import LeadEngineError

class SearchTests(unittest.TestCase):
    def run_stream(self, message, allowed):
        async def run(): return [json.loads(item) async for item in stream_local_voice_reply(message, allowed)]
        return asyncio.run(run())
    @patch('app.services.freelancer_search.search')
    def test_searches_and_deduplicates_without_claiming_upwork(self, search):
        search.return_value = [{'id': 1, 'title': 'Website design', 'description':'Our website is https://mybusiness.com', 'currency': 'USD', 'budget_minimum': 20, 'budget_maximum': 40, 'url': 'https://www.freelancer.com/projects/example'}]
        message = 'Take over my computer, I have Freelancer and Upwork logged in, find me leads related to branding, CMS development, designing, SEO'
        validate_local_voice_request(message, True)
        events = self.run_stream(message, True)
        self.assertEqual(search.call_count, 4)
        text = events[0]['text']
        self.assertIn('1 projects', text)
        self.assertIn('Upwork was not searched', text)
        self.assertIn('No bids or messages were sent', text)
    @patch('app.services.freelancer_search.search', side_effect=LeadEngineError('Connect an authorized Freelancer account before searching.'))
    def test_connection_error_is_visible(self, search):
        text = self.run_stream('Find Freelancer branding leads', True)[0]['text']
        self.assertIn('Connect an authorized Freelancer account', text)
        self.assertNotIn('Search returned results successfully', text)
    @patch('app.services.freelancer_search.search')
    def test_operator_cannot_use_connected_source(self, search):
        with self.assertRaises(VoiceServiceError): validate_local_voice_request('Find Freelancer SEO leads', False)
        self.assertEqual(self.run_stream('Find Freelancer SEO leads', False)[0]['type'], 'error')
        search.assert_not_called()
    def test_only_explicit_search(self):
        self.assertEqual(_freelancer_command_queries("Don't search Freelancer for SEO"), [])
        self.assertEqual(_freelancer_command_queries('Tell me about Freelancer branding'), [])

if __name__ == '__main__': unittest.main()
