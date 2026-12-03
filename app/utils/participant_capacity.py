"""One participant-capacity vocabulary for proposal persistence and rendering."""
import re

_CAPACITY_FIELDS = {
    'expected_participants', 'participants', 'max_capacity', 'capacity', 'max_participants',
    '참가팀', '참여팀', '참여인원', '참가인원', '모집인원', '인원',
    '이용인원', '최대수용', '인원수', '정원', '수용인원', '최대인원', '최대인원수',
    '예상참여인원', '참여인원수', '참가인원수', '최대인원수(이벤트)',
    'maximumparticipants(event)',
}

_CAPACITY_FIELDS = {re.sub(r'[\s_-]+', '', value.lower()) for value in _CAPACITY_FIELDS}
_VALUE_KEYS = ('adjusted', 'proposed_value', 'value', 'proposed', 'new_value')
_BASELINE_NOTE = re.compile(r'(?:공간 기본 (?:정원|수용 인원)|기존 (?:정원|참가 인원|참여 인원)|원래 제안 인원)\s*[:：]?\s*[1-9][\d,]*\s*명')
_REQUIRED_LIMIT = re.compile(r'(?<![\d,.\-])([1-9][\d,]*\s*명)\s*(?:이내|이하|까지)(?:로)?\s*(?:조정|제한|축소|감축)')

def normalize_capacity_field(value):
    compact = re.sub(r'[\s_-]+', '', str(value or '').strip().lower())
    return 'expected_participants' if compact in _CAPACITY_FIELDS else None


def parse_capacity(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, float):
        if not value.is_integer():
            return None
        value = int(value)
    text = str(value).strip()
    if len(text) > 32:
        return None
    if not re.fullmatch(r'(?:[1-9]\d*|[1-9]\d{0,2}(?:,\d{3})+)\s*(?:명|people|persons?|participants?)?', text, re.IGNORECASE):
        return None
    count = int(re.match(r'[\d,]+', text).group().replace(',', ''))
    return count if count <= 2147483647 else None


class CapacityAdjustmentError(ValueError):
    pass


def _split_capacity_value(value):
    target = parse_capacity(value)
    if target is not None or not isinstance(value, str):
        return target, None
    match = re.fullmatch(r'(?:최대\s*)?([^()]+?)(?:\s*\(([^()]+)\))?', value.strip())
    if not match:
        return None, None
    amount, note = match.groups()
    target = parse_capacity(amount)
    if target is None or not note:
        return target, None
    note = note.strip()
    _check_required_limit(note, target)
    if re.search(r'\d', note) and not _BASELINE_NOTE.fullmatch(note):
        return None, None
    return target, note


def _check_required_limit(note, target):
    if isinstance(note, str) and any(parse_capacity(value) != target for value in _REQUIRED_LIMIT.findall(note)):
        raise CapacityAdjustmentError('CAPACITY_ADJUSTMENT_CONFLICT')


def _option_capacity_adjustments(response, option):
    body = response.get('option_'+str(option or '').lower()) if isinstance(response, dict) else None
    adjustments = body.get('adjustments') if isinstance(body, dict) else None
    parsed = {}
    for index, item in enumerate(adjustments if isinstance(adjustments, list) else []):
        if not isinstance(item, dict):
            continue
        fields = [item[k] for k in ('field', 'field_key') if item.get(k)] or [item.get('key') or item.get('label') or item.get('title')]
        if not any(normalize_capacity_field(x) for x in fields):
            continue
        if not all(normalize_capacity_field(x) for x in fields):
            raise CapacityAdjustmentError('CAPACITY_ADJUSTMENT_CONFLICT')
        values = [_split_capacity_value(item[k]) for k in _VALUE_KEYS if k in item and item[k] is not None and str(item[k]).strip()]
        if not values or any(target is None for target, _ in values):
            raise CapacityAdjustmentError('INVALID_CAPACITY_ADJUSTMENT')
        target = values[0][0]
        if any(other != target for other, _ in values):
            raise CapacityAdjustmentError('CAPACITY_ADJUSTMENT_CONFLICT')
        _check_required_limit(item.get('reason'), target)
        parsed[index] = (target, [note for _, note in values if note])
    targets = {target for target, _ in parsed.values()}
    if len(targets) > 1:
        raise CapacityAdjustmentError('CAPACITY_ADJUSTMENT_CONFLICT')
    return adjustments, parsed


def option_capacity(response, option='A'):
    _, parsed = _option_capacity_adjustments(response, option)
    return next((target for target, _ in parsed.values()), None)


def normalize_option_capacity(response, option='A'):
    """Separate a verified count from its display notes without hiding invalid options."""
    try:
        adjustments, parsed = _option_capacity_adjustments(response, option)
    except CapacityAdjustmentError:
        return response
    if not parsed:
        return response
    adjustments = list(adjustments)
    for index, (target, notes) in parsed.items():
        item = adjustments[index]
        updated = {**item, 'adjusted': target}
        for key in _VALUE_KEYS:
            if key in item and item[key] is not None and str(item[key]).strip():
                updated[key] = target
        if notes:
            reason = item.get('reason')
            updated['reason'] = ' / '.join(dict.fromkeys([str(reason)] + notes if reason else notes))
        adjustments[index] = updated
    key = 'option_' + str(option).lower()
    return {**response, key: {**response[key], 'adjustments': adjustments}}


def capacity_preview(response, option='A'):
    try:
        return option_capacity(response, option), None
    except CapacityAdjustmentError as error:
        return None, str(error)
