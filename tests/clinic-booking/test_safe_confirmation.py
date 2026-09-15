"""Offline safety tests. All fixture data are synthetic; no provider calls."""
import importlib.util
import unittest
from datetime import datetime, timezone
from pathlib import Path

PATH = Path(__file__).resolve().parents[2] / 'tools' / 'safe_confirmation.py'

def load():
    spec = importlib.util.spec_from_file_location('safe_confirmation', PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

class ConfirmationTests(unittest.TestCase):
    def test_future_confirmation_uses_table_labels_and_timezone(self):
        self.assertTrue(PATH.exists(), 'safe preflight implementation is missing')
        m = load()
        a = dict(appointment_id='test-appointment', patient_phone='966500000001',
                 status='confirmed', start_at='2030-01-02T06:30:00Z',
                 end_at='2030-01-02T07:15:00Z', doctor_id='doc', service_id='svc')
        d = dict(doctor_id='doc', name='طبيب من الجدول', active=True,
                 service_ids_json='["svc"]')
        s = dict(service_id='svc', name_ar='خدمة من الجدول', active=True)
        result = m.prepare(a, d, s, 'Asia/Riyadh', datetime(2030, 1, 1, tzinfo=timezone.utc))
        self.assertTrue(result['dry_run'])
        self.assertFalse(result['sent'])
        self.assertIn('09:30', result['preview'])
        self.assertIn(d['name'], result['preview'])
        self.assertIn(s['name_ar'], result['preview'])
        self.assertNotIn(a['patient_phone'], str(result))

    def test_unsafe_records_are_rejected(self):
        m = load()
        now = datetime(2030, 1, 1, tzinfo=timezone.utc)
        a = dict(appointment_id='test', patient_phone='966500000001', status='confirmed',
                 start_at='2030-01-02T06:30:00Z', end_at='2030-01-02T07:15:00Z',
                 doctor_id='doc', service_id='svc')
        d = dict(doctor_id='doc', name='طبيب', active=True, service_ids_json='["svc"]')
        s = dict(service_id='svc', name_ar='خدمة', active=True)
        cases = [({'status': 'pending'}, 'not_confirmed'),
                 ({'status': 'cancelled'}, 'not_confirmed'),
                 ({'start_at': '2029-01-02T06:30:00Z'}, 'past_appointment'),
                 ({'start_at': now.isoformat()}, 'past_appointment'),
                 ({'patient_phone': None}, 'invalid_patient_phone'),
                 ({'patient_phone': '+966500000001'}, 'invalid_patient_phone'),
                 ({'patient_phone': '0500000001'}, 'invalid_patient_phone'),
                 ({'patient_phone': '9665letters'}, 'invalid_patient_phone'),
                 ({'start_at': '2030-01-02T06:30:00'}, 'invalid_timestamp'),
                 ({'start_at': 'tomorrow'}, 'invalid_timestamp'),
                 ({'end_at': '2030-01-02T06:30:00Z'}, 'invalid_interval'),
                 ({'doctor_id': 'other'}, 'doctor_mismatch'),
                 ({'service_id': 'other'}, 'service_mismatch')]
        for update, code in cases:
            with self.subTest(code=code, fields=list(update)):
                with self.assertRaisesRegex(ValueError, '^' + code + '$'):
                    m.prepare(a | update, d, s, 'Asia/Riyadh', now)
        for dd, ss, zone, code in [
            (d | {'active': False}, s, 'Asia/Riyadh', 'inactive_doctor'),
            (d, s | {'active': False}, 'Asia/Riyadh', 'inactive_service'),
            (d | {'name': ''}, s, 'Asia/Riyadh', 'missing_label'),
            (d, s | {'name_ar': ''}, 'Asia/Riyadh', 'missing_label'),
            (d | {'service_ids_json': '[]'}, s, 'Asia/Riyadh', 'doctor_service_mismatch'),
            (d, s, 'Unknown/Timezone', 'invalid_timezone')]:
            with self.subTest(code=code):
                with self.assertRaisesRegex(ValueError, '^' + code + '$'):
                    m.prepare(a, dd, ss, zone, now)

    def test_live_preflight_is_get_only_and_send_is_blocked(self):
        m = load()
        self.assertTrue(hasattr(m, 'preflight'), 'read-only preflight is missing')
        tables = [dict(id=name, name=name, columns=[{'name': c} for c in cols])
                  for name, cols in m.SCHEMAS.items()]
        appointment = dict(appointment_id='test', patient_phone='966500000001',
                           status='confirmed', start_at='2099-01-02T06:30:00Z',
                           end_at='2099-01-02T07:15:00Z', doctor_id='doc', service_id='svc')
        rows = {
            'clinic_appointments': [appointment],
            'clinic_doctors': [dict(doctor_id='doc', name='طبيب', active=True, service_ids_json='["svc"]')],
            'clinic_services': [dict(service_id='svc', name_ar='خدمة', active=True)],
            'clinic_settings': [dict(active=True, timezone='Asia/Riyadh')]}
        workflow = dict(active=True, nodes=[
            dict(name='trigger', type='n8n-nodes-base.executeWorkflowTrigger', parameters={'inputSource': 'passthrough'}),
            dict(name='send', type='n8n-nodes-base.httpRequest', credentials='[REDACTED]', parameters=dict(
                method='POST', url=m.SEND_URL, authentication='genericCredentialType',
                genericAuthType='httpHeaderAuth', sendBody=True, contentType='json',
                specifyBody='json', jsonBody=m.EXPECTED_BODY))],
            connections={'trigger': {'main': [[dict(node='send', type='main', index=0)]]}})
        calls = []
        def api(method, path, **kwargs):
            calls.append((method, path))
            self.assertEqual(method, 'GET')
            if path.endswith('/' + m.WORKFLOW_ID):
                data = workflow
            elif path == '/api/v1/data-tables':
                data = {'data': tables, 'nextCursor': None}
            else:
                self.assertNotIn(' ', kwargs['params']['filter'], 'n8n rejects plus-encoded JSON spaces')
                data = {'data': rows[path.split('/')[-2]], 'nextCursor': None}
            return dict(ok=True, status_code=200, data=data)
        result = m.preflight(api, 'test')
        self.assertTrue(result['ok'])
        self.assertFalse(result['send_available'])
        self.assertEqual(result['workflow']['credential_binding'], 'redacted_unverified')
        self.assertNotIn(appointment['patient_phone'], str(result))
        self.assertTrue(calls)
        calls.clear()
        with self.assertRaisesRegex(ValueError, '^send_unavailable_secure_transport_not_verified$'):
            m.preflight(api, 'test', send=True)
        self.assertEqual(calls, [])
        workflow['nodes'][1]['parameters']['url'] = m.SEND_URL.replace('clinic-n8n-test', 'clinic')
        with self.assertRaisesRegex(ValueError, '^workflow_contract_mismatch$'):
            m.preflight(api, 'test')
        workflow['nodes'][1]['parameters']['url'] = m.SEND_URL
        workflow['nodes'][1]['parameters']['specifyBody'] = 'keypair'
        with self.assertRaisesRegex(ValueError, '^workflow_contract_mismatch$'):
            m.preflight(api, 'test')

    def test_pagination_and_duplicate_records_fail_closed(self):
        m = load()
        self.assertTrue(hasattr(m, 'read_pages'), 'paginated reads are missing')
        calls = []
        def api(method, path, **kwargs):
            self.assertEqual(method, 'GET')
            calls.append(kwargs['params'])
            second = kwargs['params'].get('cursor') == 'next'
            return dict(ok=True, data=dict(data=[{'id': 2 if second else 1}], nextCursor=None if second else 'next'))
        self.assertEqual(m.read_pages(api, '/api/v1/data-tables'), [{'id': 1}, {'id': 2}])
        self.assertEqual(len(calls), 2)
        with self.assertRaisesRegex(ValueError, '^ambiguous_or_missing_record$'):
            m.exact([{'id': 'x'}, {'id': 'x'}], 'id', 'x')
        with self.assertRaisesRegex(ValueError, '^ambiguous_or_missing_record$'):
            m.exact([], 'id', 'x')
        with self.assertRaisesRegex(ValueError, '^api_read_failed$'):
            m.read_pages(lambda *a, **kw: dict(ok=False, status_code=500), '/api/v1/data-tables')

if __name__ == '__main__':
    unittest.main(verbosity=2)
