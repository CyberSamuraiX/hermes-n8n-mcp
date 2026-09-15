"""Read-only confirmation preflight. Sending is intentionally unavailable."""
import json
import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class Refusal(ValueError):
    """Stable, non-sensitive error code; never includes raw API data."""


def aware_timestamp(value):
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError()
        return parsed
    except (ValueError, TypeError, AttributeError):
        raise Refusal('invalid_timestamp') from None


def prepare(appointment, doctor, service, timezone_name, now):
    if appointment.get('status') != 'confirmed':
        raise Refusal('not_confirmed')
    start = aware_timestamp(appointment.get('start_at'))
    if now.tzinfo is None:
        raise Refusal('invalid_timestamp')
    if start <= now:
        raise Refusal('past_appointment')
    end = aware_timestamp(appointment.get('end_at'))
    if end <= start:
        raise Refusal('invalid_interval')
    phone = appointment.get('patient_phone')
    # Deliberately reject rather than silently repairing a malformed source.
    if not isinstance(phone, str) or not re.fullmatch(r'9665[0-9]{8}', phone):
        raise Refusal('invalid_patient_phone')
    if not appointment.get('doctor_id') or appointment['doctor_id'] != doctor.get('doctor_id'):
        raise Refusal('doctor_mismatch')
    if not appointment.get('service_id') or appointment['service_id'] != service.get('service_id'):
        raise Refusal('service_mismatch')
    if doctor.get('active') is not True:
        raise Refusal('inactive_doctor')
    if service.get('active') is not True:
        raise Refusal('inactive_service')
    for label in (doctor.get('name'), service.get('name_ar')):
        if not isinstance(label, str) or not label.strip():
            raise Refusal('missing_label')
    try:
        service_ids = json.loads(doctor.get('service_ids_json', ''))
    except (TypeError, ValueError):
        raise Refusal('doctor_service_mismatch') from None
    if not isinstance(service_ids, list) or appointment['service_id'] not in service_ids:
        raise Refusal('doctor_service_mismatch')
    try:
        local = start.astimezone(ZoneInfo(timezone_name))
    except (ZoneInfoNotFoundError, TypeError, ValueError):
        raise Refusal('invalid_timezone') from None
    preview = ('*تأكيد موعد*\n\n'
               f"الخدمة: {service['name_ar']}\n"
               f"الطبيب: {doctor['name']}\n"
               f"التاريخ: {local:%Y-%m-%d}\n"
               f"الوقت: {local:%H:%M} ({timezone_name})")
    return {'dry_run': True, 'sent': False,
            'appointment_id': appointment['appointment_id'], 'preview': preview}


WORKFLOW_ID = 'J0IqH7ts6z3r244c'
SEND_URL = 'http://wa-booking-evolution:8080/message/sendText/clinic-n8n-test'
EXPECTED_BODY = "={{ { number: String($json.phone).replace(/\\D/g, ''), text: $json.reply } }}"
SCHEMAS = {
    'clinic_appointments': {'appointment_id', 'patient_phone', 'status', 'start_at', 'end_at', 'doctor_id', 'service_id'},
    'clinic_doctors': {'doctor_id', 'name', 'active', 'service_ids_json'},
    'clinic_services': {'service_id', 'name_ar', 'active'},
    'clinic_settings': {'timezone', 'active'},
}


def get(api, path, **kwargs):
    # This module has no general request method: all network operations are GET.
    try:
        response = api('GET', path, **kwargs)
    except Exception:
        raise Refusal('api_read_failed') from None
    if not response.get('ok') or not isinstance(response.get('data'), dict):
        raise Refusal('api_read_failed')
    return response['data']


def read_pages(api, path, params=None):
    params = dict(params or {}, limit=100)
    rows, seen = [], set()
    for _ in range(1000):
        data = get(api, path, params=params.copy())
        batch = data.get('data')
        if not isinstance(batch, list) or not all(isinstance(row, dict) for row in batch):
            raise Refusal('invalid_api_shape')
        rows.extend(batch)
        cursor = data.get('nextCursor')
        if not cursor:
            return rows
        if not isinstance(cursor, str) or cursor in seen:
            raise Refusal('invalid_pagination')
        seen.add(cursor)
        params['cursor'] = cursor
    raise Refusal('pagination_limit')


def exact(rows, key, value):
    matches = [r for r in rows if r.get(key) == value]
    if len(matches) != 1:
        raise Refusal('ambiguous_or_missing_record')
    return matches[0]


def inspect_workflow(api):
    w = get(api, '/api/v1/workflows/' + WORKFLOW_ID)
    nodes = w.get('nodes', [])
    triggers = [n for n in nodes if n.get('type') == 'n8n-nodes-base.executeWorkflowTrigger']
    sends = [n for n in nodes if n.get('type') == 'n8n-nodes-base.httpRequest']
    if w.get('active') is not True or len(nodes) != 2 or len(triggers) != 1 or len(sends) != 1:
        raise Refusal('workflow_contract_mismatch')
    trigger, sender = triggers[0], sends[0]
    expected = dict(method='POST', url=SEND_URL, authentication='genericCredentialType',
                    genericAuthType='httpHeaderAuth', sendBody=True, contentType='json',
                    specifyBody='json', jsonBody=EXPECTED_BODY)
    if any(sender.get('parameters', {}).get(k) != v for k, v in expected.items()):
        raise Refusal('workflow_contract_mismatch')
    if trigger.get('parameters', {}).get('inputSource') != 'passthrough':
        raise Refusal('workflow_contract_mismatch')
    connection = w.get('connections', {}).get(trigger['name'], {}).get('main')
    if connection != [[dict(node=sender['name'], type='main', index=0)]]:
        raise Refusal('workflow_contract_mismatch')
    if any(n.get('disabled') is True for n in nodes):
        raise Refusal('workflow_contract_mismatch')
    credentials = sender.get('credentials')
    if credentials == '[REDACTED]':
        binding = 'redacted_unverified'
    elif isinstance(credentials, dict) and credentials.get('httpHeaderAuth', {}).get('id'):
        binding = 'reference_present_not_provider_tested'
    else:
        raise Refusal('credential_binding_missing')
    return dict(id=WORKFLOW_ID, active=True, config_contract_matches=True,
                instance='clinic-n8n-test', input_fields=['phone', 'reply'],
                provider_body_fields=['number', 'text'], credential_binding=binding,
                provider_tested=False, published_version_tested=False)


def preflight(api, appointment_id, send=False):
    if send:
        raise Refusal('send_unavailable_secure_transport_not_verified')
    if not isinstance(appointment_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', appointment_id):
        raise Refusal('invalid_appointment_id')
    workflow = inspect_workflow(api)
    metadata = read_pages(api, '/api/v1/data-tables')
    tables = {}
    for name, columns in SCHEMAS.items():
        table = exact(metadata, 'name', name)
        if not columns.issubset({c.get('name') for c in table.get('columns', [])}):
            raise Refusal('table_schema_mismatch')
        tables[name] = table['id']

    def lookup(table_name, key, value):
        query = {'filter': json.dumps({'type': 'and', 'filters': [
            {'columnName': key, 'condition': 'eq', 'value': value}]}, separators=(',', ':'))}
        rows = read_pages(api, '/api/v1/data-tables/' + tables[table_name] + '/rows', query)
        return exact(rows, key, value)

    appointment = lookup('clinic_appointments', 'appointment_id', appointment_id)
    # Reject stale/nonconfirmed records before reading any further personal data.
    if appointment.get('status') != 'confirmed':
        raise Refusal('not_confirmed')
    if aware_timestamp(appointment.get('start_at')) <= datetime.now(timezone.utc):
        raise Refusal('past_appointment')
    doctor = lookup('clinic_doctors', 'doctor_id', appointment.get('doctor_id'))
    service = lookup('clinic_services', 'service_id', appointment.get('service_id'))
    settings = lookup('clinic_settings', 'active', True)
    result = prepare(appointment, doctor, service, settings.get('timezone'), datetime.now(timezone.utc))
    result.update(ok=True, send_available=False, workflow=workflow,
                  recipient_validated=True, recipient='[REDACTED]',
                  start_at=appointment['start_at'], end_at=appointment['end_at'],
                  checked_at=datetime.now(timezone.utc).isoformat(),
                  blocker='secure_execution_transport_and_provider_result_not_verified')
    return result


def main(argv=None):
    import argparse
    import sys
    parser = argparse.ArgumentParser(description='فحص تأكيد موعد للقراءة فقط؛ الإرسال غير متاح.')
    parser.add_argument('appointment_id')
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--dry-run', action='store_true', help='الوضع الافتراضي؛ لا إرسال')
    modes.add_argument('--send', action='store_true', help='محجوب حتى التحقق من نقل آمن وتفويض جديد')
    args = parser.parse_args(argv)
    try:
        # Block --send even before importing the configured n8n API client.
        if args.send:
            raise Refusal('send_unavailable_secure_transport_not_verified')
        from server import _request as api
        result = preflight(api, args.appointment_id)
        code = 0
    except Refusal as exc:
        result = dict(ok=False, dry_run=not args.send, sent=False, error=str(exc))
        code = 2
    except Exception:
        # Do not emit tracebacks or response bodies that might contain PII/secrets.
        result = dict(ok=False, sent=False, error='preflight_failed')
        code = 3
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return code


if __name__ == '__main__':
    raise SystemExit(main())
