import json
import unittest
from unittest.mock import patch

from coach.omlx import chat_json, OmlxError, OmlxTransportError


class JsonFormatRecoveryTests(unittest.TestCase):
    def test_author_can_correct_unescaped_source_quotes(self):
        value={'hypothesis':'MEM["blocked_waypoints"] is a temporary preference'}
        malformed='{"hypothesis":"MEM["blocked_waypoints"] is a temporary preference"}'
        with patch('coach.omlx.chat_text',side_effect=[malformed,json.dumps(value)]) as call:
            self.assertEqual(chat_json('local','model',[],repair_format=True),value)
        correction=call.call_args_list[1]
        self.assertIn(malformed,correction.args[2][1]['content'])
        self.assertIn('syntax only',correction.args[2][0]['content'])

    def test_invalid_correction_is_rejected_without_retry_loop(self):
        with patch('coach.omlx.chat_text',return_value='{"bad": unquoted}') as call:
            with self.assertRaises(OmlxError):chat_json('local','model',[],repair_format=True)
        self.assertEqual(call.call_count,2)

    def test_transport_and_conflicting_decisions_are_not_format_repaired(self):
        for output in (OmlxTransportError('offline'),'{} {"decision":"implement"}'):
            options={'side_effect':output} if isinstance(output,Exception) else {'return_value':output}
            with patch('coach.omlx.chat_text',**options) as call:
                with self.assertRaises(OmlxError):chat_json('local','model',[],repair_format=True)
            self.assertEqual(call.call_count,1)


if __name__=='__main__':unittest.main()
